from __future__ import annotations

from contextlib import contextmanager
from datetime import date
from decimal import Decimal
from unittest.mock import MagicMock, patch

import psycopg2
import pytest

from src.rivex.config.settings import DatabaseSettings, Settings
from src.rivex.database.catalogo_clientes import RepositorioCatalogoClientes
from src.rivex.database.config_database import ConexaoDatabaseRivex, DatabaseBase
from src.rivex.database.database_callix.database_callix import DatabaseCallix
from src.rivex.database.database_callix.database_callix_clientes import DatabaseClientesCallix
from src.rivex.database.database_ipbox.database_ipbox import DatabaseIpbox
from src.rivex.database.database_ipbox.database_ipbox_clientes import DatabaseClientesIpbox
from src.rivex.database.database_raw.raw_data import raw_ipbox, raw_vonix
from src.rivex.database.database_vonix.database_vonix import DatabaseVonix
from src.rivex.database.database_vonix.database_vonix_clientes import DatabaseClientesVonix
from src.rivex.domain.registros import ClienteRegistro, OperadorRegistro
from src.rivex.pipeline.pipeline_discador.pipeline_vonix import PipelineVonix


def _fake_db_conn() -> MagicMock:
    conn = MagicMock(spec=ConexaoDatabaseRivex)
    conn.cursor = MagicMock()
    conn.conexao = MagicMock()
    return conn


def _sample_cliente(discador: str = "Callix", cliente: str = "alpha") -> ClienteRegistro:
    return ClienteRegistro(
        id=100001,
        discador=discador,
        cliente=cliente,
        data=date(2026, 11, 27),
        chamadas=100,
        aceitas=60,
        recusadas=30,
        abandonadas=10,
        agressividade=1.5,
        operadores_contratados=5,
        lucro_empresa=Decimal("10.50"),
        rota_cliente="ROTA_1",
    )


def _sample_operador(discador: str = "Callix", nome: str = "Maria") -> OperadorRegistro:
    return OperadorRegistro(
        id=100001,
        discador=discador,
        cliente="alpha",
        data=date(2026, 11, 27),
        nome_operador=nome,
        chamada_aceita=12,
    )


class TestDatabaseBaseLoad:
    def test_criar_tabelas_cria_schema_dados_discador_antes_das_tabelas(self):
        conn = _fake_db_conn()
        db = DatabaseBase("INSERT 1", "INSERT 2", servico="callix", conexao_compartilhada=conn)
        db.criar_tabelas("CREATE TABLE t1 ();", "CREATE TABLE t2 ();", migracoes=["ALTER TABLE t1;"])

        executados = [str(c.args[0]) for c in conn.cursor.execute.call_args_list]
        assert any("CREATE SCHEMA IF NOT EXISTS" in q and "dados_discador" in q for q in executados)
        assert "CREATE TABLE t1 ();" in executados
        assert "CREATE TABLE t2 ();" in executados
        assert "ALTER TABLE t1;" in executados
        conn.conexao.commit.assert_called_once()

    def test_criar_tabelas_faz_rollback_em_erro_psycopg2(self):
        conn = _fake_db_conn()
        conn.cursor.execute.side_effect = psycopg2.Error("falha DDL")
        db = DatabaseBase("INSERT 1", "INSERT 2", servico="callix", conexao_compartilhada=conn)

        with pytest.raises(psycopg2.Error):
            db.criar_tabelas("CREATE TABLE t1 ();", "CREATE TABLE t2 ();")

        conn.conexao.rollback.assert_called_once()
        conn.conexao.commit.assert_not_called()

    def test_enviar_dados_sem_agentes_nao_chama_executemany_e_faz_commit(self):
        conn = _fake_db_conn()
        db = DatabaseBase("INSERT C", "INSERT O", servico="ipbox", conexao_compartilhada=conn)

        db.enviar_dados(_sample_cliente("IPBox"), [])

        conn.cursor.execute.assert_called_once()
        conn.cursor.executemany.assert_not_called()
        conn.conexao.commit.assert_called_once()

    def test_enviar_dados_faz_rollback_em_erro(self):
        conn = _fake_db_conn()
        conn.cursor.execute.side_effect = RuntimeError("erro insert")
        db = DatabaseBase("INSERT C", "INSERT O", servico="ipbox", conexao_compartilhada=conn)

        with pytest.raises(RuntimeError, match="erro insert"):
            db.enviar_dados(_sample_cliente("IPBox"), [_sample_operador("IPBox")])

        conn.conexao.rollback.assert_called_once()
        conn.conexao.commit.assert_not_called()


class TestDatabaseDiscadoresLoad:
    def test_construtores_nao_executam_alter_table_drop_ou_delete_id_null(self):
        for cls in (DatabaseCallix, DatabaseIpbox, DatabaseVonix):
            conn = _fake_db_conn()
            cls(conexao_compartilhada=conn)
            sqls = [str(c.args[0]).upper() for c in conn.cursor.execute.call_args_list]
            assert not any("ALTER TABLE" in s for s in sqls), f"ALTER TABLE encontrado em {cls.__name__}"
            assert not any("DROP COLUMN" in s for s in sqls), f"DROP COLUMN encontrado em {cls.__name__}"
            assert not any("DELETE FROM" in s and "ID IS NULL" in s for s in sqls), (
                f"DELETE WHERE id IS NULL encontrado em {cls.__name__}"
            )

    def test_falha_nos_operadores_faz_rollback_atomico_desfazendo_chamadas(self):
        conn_ipbox = _fake_db_conn()
        db_ipbox = DatabaseIpbox(conexao_compartilhada=conn_ipbox)
        conn_ipbox.cursor.reset_mock()
        conn_ipbox.conexao.reset_mock()
        conn_ipbox.cursor.executemany.side_effect = RuntimeError("falha operadores ipbox")

        with pytest.raises(RuntimeError, match="falha operadores ipbox"):
            db_ipbox.db_ipbox(_sample_cliente("IPBox"), [_sample_operador("IPBox")])
        conn_ipbox.cursor.execute.assert_called_once()
        conn_ipbox.conexao.rollback.assert_called_once()
        conn_ipbox.conexao.commit.assert_not_called()

        conn_vonix = _fake_db_conn()
        db_vonix = DatabaseVonix(conexao_compartilhada=conn_vonix)
        conn_vonix.cursor.reset_mock()
        conn_vonix.conexao.reset_mock()
        conn_vonix.cursor.executemany.side_effect = RuntimeError("falha operadores vonix")

        with pytest.raises(RuntimeError, match="falha operadores vonix"):
            db_vonix.db_vonix(_sample_cliente("Vonix"), [_sample_operador("Vonix")])
        conn_vonix.cursor.execute.assert_called_once()
        conn_vonix.conexao.rollback.assert_called_once()
        conn_vonix.conexao.commit.assert_not_called()

    def test_database_callix_remove_sem_agente_quando_ha_operadores_reais(self):
        conn = _fake_db_conn()
        db = DatabaseCallix(conexao_compartilhada=conn)
        conn.cursor.reset_mock()
        conn.conexao.reset_mock()

        db.db_callix(_sample_cliente("Callix"), [_sample_operador("Callix", "Maria")])

        sqls = [str(c.args[0]) for c in conn.cursor.execute.call_args_list]
        assert any("DELETE FROM dados_discador.chamadas_agente_callix" in s for s in sqls)
        conn.cursor.executemany.assert_called_once()
        conn.conexao.commit.assert_called_once()

    def test_database_callix_preserva_sem_agente_quando_unico_registro(self):
        conn = _fake_db_conn()
        db = DatabaseCallix(conexao_compartilhada=conn)
        conn.cursor.reset_mock()
        conn.conexao.reset_mock()

        db.db_callix(_sample_cliente("Callix"), [_sample_operador("Callix", "sem agente")])

        sqls = [str(c.args[0]) for c in conn.cursor.execute.call_args_list]
        assert not any("DELETE FROM dados_discador.chamadas_agente_callix" in s for s in sqls)
        conn.cursor.executemany.assert_called_once()
        conn.conexao.commit.assert_called_once()

    def test_database_ipbox_persiste_cliente_e_operadores(self):
        conn = _fake_db_conn()
        db = DatabaseIpbox(conexao_compartilhada=conn)
        conn.cursor.reset_mock()
        conn.conexao.reset_mock()

        db.db_ipbox(_sample_cliente("IPBox"), [_sample_operador("IPBox", "Joao")])

        conn.cursor.execute.assert_called_once()
        conn.cursor.executemany.assert_called_once()
        conn.conexao.commit.assert_called_once()

    def test_database_vonix_aceita_dicts_e_operador_registro(self):
        conn = _fake_db_conn()
        db = DatabaseVonix(conexao_compartilhada=conn)
        conn.cursor.reset_mock()
        conn.conexao.reset_mock()

        db.db_vonix(
            _sample_cliente("Vonix"),
            [
                {
                    "matricula": "101",
                    "id": 100001,
                    "nome_operador": "Carlos",
                    "fila": "alpha",
                    "data": date(2026, 11, 27),
                },
                _sample_operador("Vonix", "Ana"),
            ],
        )

        conn.cursor.execute.assert_called_once()
        conn.cursor.executemany.assert_called_once()
        batch = conn.cursor.executemany.call_args.args[1]
        assert len(batch) == 2
        assert batch[0]["matricula"] == "101"
        assert batch[1]["nome_operador"] == "Ana"
        conn.conexao.commit.assert_called_once()


class TestRawDataEClientesLoad:
    def test_raw_ipbox_serializa_string_vazia_como_none_para_evitar_erro_jsonb(self):
        assert raw_ipbox._serializar_json("") is None
        assert raw_ipbox._serializar_json("   ") is None
        assert raw_ipbox._serializar_json(None) is None
        assert raw_ipbox._serializar_json({"a": 1}) == '{"a": 1}'

    def test_raw_vonix_e_raw_ipbox_usam_db_settings_quando_fornecido(self):
        db_cfg = DatabaseSettings(host="h", port=5432, database="d", user="u", password="p")
        with patch("src.rivex.database.database_raw.raw_data.psycopg2.connect") as mock_connect:
            mock_connect.return_value = MagicMock()
            with raw_vonix(db_settings=db_cfg) as rv:
                assert rv is not None
            with raw_ipbox(db_settings=db_cfg) as ri:
                assert ri is not None

        assert mock_connect.call_count == 2
        for c in mock_connect.call_args_list:
            assert c.kwargs["host"] == "h"
            assert c.kwargs["database"] == "d"

    def test_garantir_id_cliente_valida_equipe_vazia_e_faz_rollback_em_erro(self):
        conn = _fake_db_conn()
        db_ipbox_cli = DatabaseClientesIpbox(conexao_compartilhada=conn)
        with pytest.raises(ValueError, match="equipe"):
            db_ipbox_cli.garantir_id_cliente("   ")

        conn.cursor.execute.side_effect = RuntimeError("falha sql")
        db_vonix_cli = DatabaseClientesVonix(conexao_compartilhada=_fake_db_conn())
        db_vonix_cli.cursor.execute.side_effect = RuntimeError("falha sql")
        with pytest.raises(RuntimeError, match="falha sql"):
            db_vonix_cli.garantir_id_cliente("equipe_x")
        db_vonix_cli.conexao.rollback.assert_called_once()


    def test_repositorio_catalogo_unificado_e_verificacao_defensiva_coluna_id(self):
        conn = _fake_db_conn()
        assert issubclass(DatabaseClientesCallix, RepositorioCatalogoClientes)
        assert issubclass(DatabaseClientesIpbox, RepositorioCatalogoClientes)
        assert issubclass(DatabaseClientesVonix, RepositorioCatalogoClientes)

        # Quando a coluna id não existe, falha defensivamente antes de recriar a view
        conn_sem_id = _fake_db_conn()
        conn_sem_id.cursor.fetchone.return_value = None
        with pytest.raises(RuntimeError, match="Coluna 'id' ausente em clientes.clientes_vonix"):
            DatabaseClientesVonix(conexao_compartilhada=conn_sem_id)
        conn_sem_id.conexao.rollback.assert_called_once()
        conn_sem_id.conexao.commit.assert_not_called()

        # Quando a coluna id existe, cria view e garante ID determinístico
        conn.cursor.fetchone.side_effect = [(1,), (100042,)]
        repo = RepositorioCatalogoClientes(
            discador="vonix",
            tabela_alvo="clientes_vonix",
            conexao_compartilhada=conn,
        )
        assert repo.garantir_id_cliente("equipe_a", "Fila A") == 100042


class TestPipelineVonixLoadIsolation:
    def test_pipeline_vonix_compartilha_conexao_rivex_e_isola_falha_no_load(self):
        db_cfg = DatabaseSettings(host="db.local", port=5432, database="rivex", user="u", password="p")
        settings = Settings(db=db_cfg)

        with patch("src.rivex.pipeline.pipeline_discador.pipeline_vonix.GetDadosVonix"):
            pipeline = PipelineVonix(url_base="https://vonix.local", settings=settings)

        shared_conn = _fake_db_conn()

        @contextmanager
        def _fake_conexao_rivex(cfg=None):
            assert cfg is db_cfg
            yield shared_conn

        mock_raw = MagicMock()
        mock_db_clientes = MagicMock()
        mock_db_clientes.garantir_id_cliente.side_effect = [100001, 100002]

        mock_db_vonix = MagicMock()
        mock_db_vonix.db_vonix.side_effect = [RuntimeError("erro load fila 1"), None]

        silver_fake = {
            "fila_1": (
                _sample_cliente("Vonix", "fila_1"),
                [],
            ),
            "fila_2": (
                _sample_cliente("Vonix", "fila_2"),
                [
                    OperadorRegistro(
                        id=100002,
                        discador="Vonix",
                        cliente="Fila 2",
                        data=date(2026, 11, 27),
                        nome_operador="Op",
                        chamada_aceita=0,
                        operador_id="99",
                    )
                ],
            ),
        }

        with (
            patch.object(pipeline, "get_filas_raw", return_value="<html></html>"),
            patch.object(pipeline.limpeza, "filtrar_filas_disponiveis", return_value=["fila_1", "fila_2"]),
            patch.object(pipeline, "coletar", return_value={"queue_edit": "", "calls": "", "agents": ""}),
            patch.object(pipeline, "gerar_silver", return_value=silver_fake),
            patch(
                "src.rivex.pipeline.pipeline_discador.pipeline_vonix.conexao_rivex",
                _fake_conexao_rivex,
            ),
            patch(
                "src.rivex.pipeline.pipeline_discador.pipeline_vonix.raw_vonix",
                return_value=mock_raw,
            ) as cls_raw,
            patch(
                "src.rivex.pipeline.pipeline_discador.pipeline_vonix.DatabaseClientesVonix",
                return_value=mock_db_clientes,
            ) as cls_clientes,
            patch(
                "src.rivex.pipeline.pipeline_discador.pipeline_vonix.DatabaseVonix",
                return_value=mock_db_vonix,
            ) as cls_vonix,
        ):
            resumo = pipeline.executar(data=date(2026, 11, 27), persistir_raw=True)

        # Mesma conexão física injetada em raw_vonix, catálogo e repositório operacional
        cls_raw.assert_called_once_with(conexao_compartilhada=shared_conn)
        cls_clientes.assert_called_once_with(conexao_compartilhada=shared_conn)
        cls_vonix.assert_called_once_with(conexao_compartilhada=shared_conn)
        assert resumo.total == 2
        assert resumo.persistidos == 1
        assert len(resumo.falhas) == 1
        assert "fila_1" in resumo.falhas[0]
