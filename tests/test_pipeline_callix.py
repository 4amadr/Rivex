from contextlib import contextmanager
from datetime import date
from unittest.mock import MagicMock, patch

import pytest

from src.rivex.data_processing.Callix.limpeza_callix import LimpezaCallix
from src.rivex.database.database_callix.database_callix_clientes import DatabaseClientesCallix
from src.rivex.domain.exceptions import ErroAutenticacao, ErroConfiguracao
from src.rivex.domain.registros import ClienteRegistro, OperadorRegistro
from src.rivex.environments.discadores.Callix.callix import (
    CallixCentralClient,
    CallixClienteCollector,
    GerarUrlCallix,
)
from src.rivex.pipeline.pipeline_discador.pipeline_callix import PipelineCallix


def _sample_dados_brutos():
    return {
        "resumo": {
            "data": [
                {
                    "attributes": {
                        "outgoing_count": 100,
                        "outgoing_completed_count": 60,
                        "outgoing_missed_count": 40,
                        "outgoing_missed_agents_count": 10,
                    }
                }
            ]
        },
        "operadores": {
            "included": [
                {"id": "1", "type": "users", "attributes": {"name": "Maria"}},
                {"id": "2", "type": "users", "attributes": {"name": "Joao"}},
            ],
            "data": [
                {
                    "relationships": {"user": {"data": {"id": "1"}}},
                    "attributes": {"campaign_calls": 12, "answered_count": 15},
                },
                {
                    "relationships": {"user": {"data": {"id": "1"}}},
                    "attributes": {"campaign_calls": 8, "answered_count": 9},
                },
                {
                    "relationships": {"user": {"data": {"id": "2"}}},
                    "attributes": {"campaign_calls": 5, "answered_count": 7},
                },
            ],
        },
    }


class TestGerarUrlCallix:
    def test_normaliza_subdominio_e_url_completa(self):
        urls = GerarUrlCallix()
        assert urls.url_base_cliente("afsilvacontech") == "https://afsilvacontech.callix.com.br"
        assert urls.url_base_cliente("afsilvacontech.callix.com.br") == "https://afsilvacontech.callix.com.br"
        assert urls.url_base_cliente("https://afsilvacontech.callix.com.br/") == "https://afsilvacontech.callix.com.br"
        assert urls.url_sub_accounts("https://contechsystem.callix.com.br/") == "https://contechsystem.callix.com.br/api/v1/sub_accounts"
        assert (
            urls.url_campaign_call_summaries("afsilvacontech")
            == "https://afsilvacontech.callix.com.br/api/v1/campaign_call_summaries"
        )


class TestCallixCentralECliente:
    def test_central_client_sem_token_levanta_erro_configuracao(self):
        cred = MagicMock(url_geral="https://contechsystem.callix.com.br", token="")
        client = CallixCentralClient(credenciais=cred)
        with pytest.raises(ErroConfiguracao, match="TOKEN_CALLIX"):
            client.coletar_contas()

    def test_central_client_pagina_com_lote_menor_que_limit(self):
        cred = MagicMock(url_geral="https://contechsystem.callix.com.br", token="tok")
        client = CallixCentralClient(credenciais=cred, retry_429_max=0)
        with patch.object(client.hr, "req_get") as mock_get:
            mock_get.side_effect = [
                MagicMock(
                    status_code=200,
                    headers={"Content-Type": "application/vnd.api+json; charset=utf-8"},
                    content=b'{"data": [{"id": 1}, {"id": 2}]}',
                    json=lambda: {
                        "data": [{"id": 1}, {"id": 2}],
                        "links": {"next": "/api/v1/sub_accounts?page[offset]=2"},
                    },
                ),
                MagicMock(
                    status_code=200,
                    headers={"Content-Type": "application/vnd.api+json; charset=utf-8"},
                    content=b'{"data": [{"id": 3}]}',
                    json=lambda: {"data": [{"id": 3}], "links": {}},
                ),
            ]
            contas = client.coletar_contas()

        assert len(contas) == 3
        assert mock_get.call_count == 2
        assert mock_get.call_args_list[1].kwargs["payload"]["page[offset]"] == 2

    def test_coletor_cliente_retorna_resumo_e_operadores_sem_chamar_campaigns(self):
        coletor = CallixClienteCollector(data="2026-11-27", retry_429_max=0)
        with patch.object(coletor.hr, "req_get") as mock_get:
            mock_get.side_effect = [
                MagicMock(
                    status_code=200,
                    headers={"Content-Type": "application/vnd.api+json"},
                    content=b'{"data": []}',
                    json=lambda: _sample_dados_brutos()["resumo"],
                ),
                MagicMock(
                    status_code=200,
                    headers={"Content-Type": "application/vnd.api+json"},
                    content=b'{"data": []}',
                    json=lambda: _sample_dados_brutos()["operadores"],
                ),
            ]
            dados = coletor.coletar_cliente("https://afsilvacontech.callix.com.br", "tok-123")

        assert set(dados.keys()) == {"resumo", "operadores"}
        assert mock_get.call_count == 2

    def test_coletor_cliente_levanta_erro_autenticacao_em_401(self):
        coletor = CallixClienteCollector(data="2026-11-27", retry_429_max=0)
        with (
            patch.object(coletor.hr, "req_get", return_value=MagicMock(status_code=401, text="Access denied")),
            pytest.raises(ErroAutenticacao, match="401"),
        ):
            coletor.coletar_cliente("https://arrudascontech.callix.com.br", "tok-invalido")


class TestLimpezaCallix:
    def test_limpar_contas_centrais_normaliza_subdominio_e_espacos(self):
        limpeza = LimpezaCallix()
        contas = limpeza.limpar_contas_centrais(
            [
                {
                    "id": 1,
                    "attributes": {
                        "name": "Contech - Alpha",
                        "subdomain": "alphacontech.callix.com.br",
                        "status": "active",
                        "max_simultaneous_web_access": 12,
                    },
                },
                {
                    "id": 2,
                    "attributes": {
                        "name": "Inativa",
                        "subdomain": "inativacontech",
                        "status": "inactive",
                        "max_simultaneous_web_access": 4,
                    },
                },
            ]
        )
        assert contas == [
            {
                "equipe": "alphacontech",
                "url": "https://alphacontech.callix.com.br",
                "nome_conta": "Contech - Alpha",
                "ativo": True,
                "operadores_contratados": 12,
            },
            {
                "equipe": "inativacontech",
                "url": "https://inativacontech.callix.com.br",
                "nome_conta": "Inativa",
                "ativo": False,
                "operadores_contratados": 4,
            },
        ]

    def test_empacotar_cliente_usa_campaign_calls_e_valida_pydantic(self):
        limpeza = LimpezaCallix()
        cliente_reg, agentes_reg = limpeza.empacotar_cliente(
            cliente_id=100001,
            equipe="afsilvacontech",
            data_ref=date(2026, 11, 27),
            dados_brutos=_sample_dados_brutos(),
            operadores_contratados=10,
        )
        assert isinstance(cliente_reg, ClienteRegistro)
        assert cliente_reg.id == 100001
        assert cliente_reg.cliente == "afsilva"
        assert cliente_reg.chamadas == 100
        assert cliente_reg.aceitas == 60
        assert cliente_reg.recusadas == 30
        assert cliente_reg.abandonadas == 10
        assert cliente_reg.operadores_contratados == 10
        assert len(agentes_reg) == 2
        assert all(isinstance(a, OperadorRegistro) for a in agentes_reg)
        mapa = {a.nome_operador: a.chamada_aceita for a in agentes_reg}
        assert mapa == {"Maria": 20, "Joao": 5}


class TestPipelineCallixExecutar:
    def test_executar_fluxo_completo_mockado(self):
        pipeline = PipelineCallix()
        mock_db_clientes = MagicMock()
        mock_db_clientes.listar_ativos_sem_token.return_value = ["sem_token_cli"]
        mock_db_clientes.consultar_view.return_value = [
            {
                "id": 100001,
                "cliente": "afsilvacontech",
                "url": "https://afsilvacontech.callix.com.br",
                "token": "tok-1",
                "operadores_contratados": 8,
            }
        ]
        mock_db_callix = MagicMock()

        @contextmanager
        def _fake_conn(_settings=None):
            yield MagicMock()

        with (
            patch("src.rivex.pipeline.pipeline_discador.pipeline_callix.conexao_rivex", _fake_conn),
            patch(
                "src.rivex.pipeline.pipeline_discador.pipeline_callix.DatabaseClientesCallix",
                return_value=mock_db_clientes,
            ),
            patch(
                "src.rivex.pipeline.pipeline_discador.pipeline_callix.DatabaseCallix",
                return_value=mock_db_callix,
            ),
            patch(
                "src.rivex.pipeline.pipeline_discador.pipeline_callix.CredenciaisCallix",
                return_value=MagicMock(url_geral="https://contechsystem.callix.com.br", token=""),
            ),
            patch(
                "src.rivex.pipeline.pipeline_discador.pipeline_callix.CallixClienteCollector"
            ) as mock_col_cls,
        ):
            mock_col_cls.return_value.coletar_cliente.return_value = _sample_dados_brutos()
            resumo = pipeline.executar(data=date(2026, 11, 27))

        mock_db_callix.db_callix.assert_called_once()
        assert resumo.total == 1
        assert resumo.persistidos == 1
        assert resumo.falhas == []


class TestDatabaseClientesCallix:
    def test_consultar_view_mapeia_colunas(self):
        with patch(
            "src.rivex.database.database_callix.database_callix_clientes.ConexaoDatabaseRivex"
        ) as mock_conn_cls:
            mock_conn = mock_conn_cls.return_value
            mock_conn.cursor.fetchall.return_value = [
                (100001, "afsilvacontech", "https://afsilvacontech.callix.com.br", "tok-123", 10),
            ]
            db_clientes = DatabaseClientesCallix()
            resultado = db_clientes.consultar_view()

        assert resultado == [
            {
                "id": 100001,
                "cliente": "afsilvacontech",
                "url": "https://afsilvacontech.callix.com.br",
                "token": "tok-123",
                "operadores_contratados": 10,
            }
        ]
