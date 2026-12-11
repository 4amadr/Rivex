from __future__ import annotations

from contextlib import contextmanager
from datetime import date
from inspect import signature
from unittest.mock import MagicMock, patch

import psycopg2
import pytest

from src.rivex.database.config_database import ConexaoDatabaseRivex
from src.rivex.database.database_consumo import DatabaseConsumo, enviar_dados_consumo


def _fake_db_conn() -> MagicMock:
    conn = MagicMock(spec=ConexaoDatabaseRivex)
    conn.cursor = MagicMock()
    conn.conexao = MagicMock()
    return conn


def _sample_pacote() -> dict:
    return {
        "tech": 1063,
        "discador": "IPBox",
        "cliente": "1063#01",
        "data": date(2026, 12, 7),
        "chamadas": 100,
        "aceitas": 45,
        "recusadas": 40,
        "abandonadas": 15,
        "agressividade": 6.0,
        "operadores_contratados": 2,
        "rota_cliente": "SIP/venditore/",
        "agentes": [
            {"operador_id": "10", "nome_operador": "thiago.02", "chamada_aceita": 25},
            {"operador_id": "11", "nome_operador": "thiago.03", "chamada_aceita": 20},
        ],
    }


def test_enviar_dados_consumo_recebe_apenas_argumento_pacote():
    params = list(signature(enviar_dados_consumo).parameters.keys())
    assert params == ["pacote"]


def test_database_consumo_cria_schema_e_tabelas_com_pk_tech_cliente_e_discador():
    conn = _fake_db_conn()
    DatabaseConsumo(conexao_compartilhada=conn)

    executados = [str(call.args[0]) for call in conn.cursor.execute.call_args_list]
    assert any("CREATE SCHEMA IF NOT EXISTS consumo" in q for q in executados)
    assert any(
        "CREATE TABLE IF NOT EXISTS consumo.desempenho_cliente" in q
        and "discador TEXT NOT NULL" in q
        and "PRIMARY KEY (tech, cliente, discador, data)" in q
        for q in executados
    )
    assert any(
        "CREATE TABLE IF NOT EXISTS consumo.desempenho_operador" in q
        and "discador TEXT NOT NULL" in q
        and "PRIMARY KEY (tech, cliente, discador, data, nome_operador)" in q
        for q in executados
    )
    conn.conexao.commit.assert_called_once()


def test_database_consumo_enviar_dados_persiste_cliente_e_operadores():
    conn = _fake_db_conn()
    db = DatabaseConsumo(conexao_compartilhada=conn)
    conn.cursor.reset_mock()
    conn.conexao.reset_mock()

    db.enviar_dados(_sample_pacote())

    conn.cursor.execute.assert_called_once()
    query_cliente, params_cliente = conn.cursor.execute.call_args.args
    assert "INSERT INTO consumo.desempenho_cliente" in query_cliente
    assert params_cliente == {
        "tech": 1063,
        "cliente": "1063#01",
        "discador": "IPBox",
        "data": date(2026, 12, 7),
        "chamadas": 100,
        "aceitas": 45,
        "recusadas": 40,
        "abandonadas": 15,
        "agressividade": 6.0,
        "operadores_contratados": 2,
        "rota_cliente": "SIP/venditore/",
    }

    conn.cursor.executemany.assert_called_once()
    query_op, params_op = conn.cursor.executemany.call_args.args
    assert "INSERT INTO consumo.desempenho_operador" in query_op
    assert params_op == [
        {
            "tech": 1063,
            "cliente": "1063#01",
            "discador": "IPBox",
            "data": date(2026, 12, 7),
            "nome_operador": "thiago.02",
            "operador_id": "10",
            "chamada_aceita": 25,
        },
        {
            "tech": 1063,
            "cliente": "1063#01",
            "discador": "IPBox",
            "data": date(2026, 12, 7),
            "nome_operador": "thiago.03",
            "operador_id": "11",
            "chamada_aceita": 20,
        },
    ]
    conn.conexao.commit.assert_called_once()


def test_enviar_dados_consumo_funcao_usa_conexao_rivex():
    conn = _fake_db_conn()

    @contextmanager
    def _fake_ctx():
        yield conn

    with patch(
        "src.rivex.database.database_consumo.database_consumo.conexao_rivex",
        _fake_ctx,
    ):
        enviar_dados_consumo(_sample_pacote())

    assert conn.cursor.executemany.call_count == 1
    assert conn.conexao.commit.call_count == 2


def test_enviar_dados_faz_rollback_em_erro():
    conn = _fake_db_conn()
    db = DatabaseConsumo(conexao_compartilhada=conn)
    conn.cursor.reset_mock()
    conn.conexao.reset_mock()
    conn.cursor.execute.side_effect = psycopg2.Error("falha insert")

    with pytest.raises(psycopg2.Error):
        db.enviar_dados(_sample_pacote())

    conn.conexao.rollback.assert_called_once()
    conn.conexao.commit.assert_not_called()


def test_enviar_dados_exige_cliente_e_discador():
    conn = _fake_db_conn()
    db = DatabaseConsumo(conexao_compartilhada=conn)

    with pytest.raises(ValueError, match="cliente"):
        db.enviar_dados({"discador": "IPBox"})

    with pytest.raises(ValueError, match="discador"):
        db.enviar_dados({"cliente": "1063#01"})
