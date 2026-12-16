from contextlib import contextmanager
from datetime import date
from unittest.mock import MagicMock, patch

import pytest

from src.rivex.data_processing.Callix.limpeza_callix import (
    LimpezaCallix,
    mapear_encerramento_callix,
)
from src.rivex.database.database_callix.database_callix import DatabaseCallix
from src.rivex.database.database_callix.database_callix_clientes import DatabaseClientesCallix
from src.rivex.domain.exceptions import ErroAutenticacao, ErroConfiguracao
from src.rivex.domain.registros import ClienteRegistro, InfoChamadaRegistro, OperadorRegistro
from src.rivex.environments.discadores.Callix.callix import (
    CallixCentralClient,
    CallixChamadasCollector,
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
                "src.rivex.pipeline.pipeline_discador.pipeline_callix.raw_json_callix",
                return_value=MagicMock(),
            ) as mock_raw_cls,
            patch(
                "src.rivex.pipeline.pipeline_discador.pipeline_callix.CredenciaisCallix",
                return_value=MagicMock(url_geral="https://contechsystem.callix.com.br", token=""),
            ),
            patch(
                "src.rivex.pipeline.pipeline_discador.pipeline_callix.CallixClienteCollector"
            ) as mock_col_cls,
            patch(
                "src.rivex.pipeline.pipeline_discador.pipeline_callix.CallixChamadasCollector"
            ) as mock_chamadas_cls,
        ):
            mock_col_cls.return_value.coletar_cliente.return_value = _sample_dados_brutos()
            mock_chamadas_cls.return_value.coletar_chamadas.return_value = {
                "data": [
                    {
                        "id": "9001",
                        "type": "campaign_completed_calls",
                        "attributes": {
                            "started_at": "2026-11-27T14:00:00.000Z",
                            "duration": 25,
                            "service_duration": 12,
                            "destination_phone": "+55 (11) 98765-4321",
                            "hangup_cause": 1,
                            "has_audio": True,
                            "audio_link": "/api/v1/campaign_completed_calls/9001/audio",
                        },
                        "relationships": {
                            "agent": {"data": {"type": "users", "id": "40"}},
                            "transcriptions": {"data": [{"type": "transcriptions", "id": "t1"}]},
                        },
                    }
                ],
                "included": [
                    {"id": "40", "type": "users", "attributes": {"name": "Carlos"}},
                    {"id": "t1", "type": "transcriptions", "attributes": {"text": "Oi, tudo bem?"}},
                ],
            }
            resumo = pipeline.executar(data=date(2026, 11, 27))

        mock_db_callix.db_callix.assert_called_once()
        mock_raw_cls.return_value.enviar_json_callix.assert_called_once()
        mock_db_callix.salvar_info_chamadas.assert_called_once()
        mock_db_callix.salvar_chamadas_mudas.assert_called_once()
        chamadas_salvas = mock_db_callix.salvar_info_chamadas.call_args.args[0]
        mudas_salvas = mock_db_callix.salvar_chamadas_mudas.call_args.args[0]
        assert len(chamadas_salvas) == 1
        assert len(mudas_salvas) == 0
        assert chamadas_salvas[0].operador == "Carlos"
        assert chamadas_salvas[0].encerramento_descricao == "Cliente desligou"
        assert resumo.total == 1
        assert resumo.persistidos == 1
        assert resumo.falhas == []

    def test_executar_isola_falha_na_coleta_de_chamadas_detalhadas(self):
        pipeline = PipelineCallix()
        mock_db_clientes = MagicMock()
        mock_db_clientes.listar_ativos_sem_token.return_value = []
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
                "src.rivex.pipeline.pipeline_discador.pipeline_callix.raw_json_callix",
                return_value=MagicMock(),
            ) as mock_raw_cls,
            patch(
                "src.rivex.pipeline.pipeline_discador.pipeline_callix.CredenciaisCallix",
                return_value=MagicMock(url_geral="https://contechsystem.callix.com.br", token=""),
            ),
            patch(
                "src.rivex.pipeline.pipeline_discador.pipeline_callix.CallixClienteCollector"
            ) as mock_col_cls,
            patch(
                "src.rivex.pipeline.pipeline_discador.pipeline_callix.CallixChamadasCollector"
            ) as mock_chamadas_cls,
        ):
            mock_col_cls.return_value.coletar_cliente.return_value = _sample_dados_brutos()
            mock_chamadas_cls.return_value.coletar_chamadas.side_effect = RuntimeError("HTTP 429")
            resumo = pipeline.executar(data=date(2026, 11, 27))

        mock_db_callix.db_callix.assert_called_once()
        mock_raw_cls.return_value.enviar_json_callix.assert_not_called()
        mock_db_callix.salvar_info_chamadas.assert_not_called()
        mock_db_callix.salvar_chamadas_mudas.assert_not_called()
        assert resumo.persistidos == 1
        assert resumo.falhas == []


class TestCallixChamadasInfo:
    def test_coletor_chamadas_pagina_com_links_next(self):
        coletor = CallixChamadasCollector(data="2026-12-16", retry_429_max=0)
        with patch.object(coletor.hr, "req_get") as mock_get:
            mock_get.side_effect = [
                MagicMock(
                    status_code=200,
                    headers={"Content-Type": "application/vnd.api+json"},
                    content=b'{"data": [{"id": "1"}]}',
                    json=lambda: {
                        "data": [{"id": "1"}],
                        "included": [{"id": "10", "type": "users", "attributes": {"name": "Ana"}}],
                        "links": {"next": "/api/v1/campaign_completed_calls?page[offset]=1"},
                    },
                ),
                MagicMock(
                    status_code=200,
                    headers={"Content-Type": "application/vnd.api+json"},
                    content=b'{"data": [{"id": "2"}]}',
                    json=lambda: {"data": [{"id": "2"}], "included": [], "links": {}},
                ),
            ]
            resultado = coletor.coletar_chamadas("afsilvacontech", "tok-123")

        assert len(resultado["data"]) == 2
        assert len(resultado["included"]) == 1
        assert mock_get.call_count == 2
        assert mock_get.call_args_list[0].kwargs["payload"]["include"] == "agent,qualification"
        assert mock_get.call_args_list[1].kwargs["payload"]["page[offset]"] == 1

    def test_mapear_encerramento_callix_cobre_codigos_e_strings(self):
        assert mapear_encerramento_callix(1) == (1, "Cliente desligou")
        assert mapear_encerramento_callix(2) == (2, "Operador desligou")
        assert mapear_encerramento_callix("8") == (8, "Transferência para WhatsApp")
        assert mapear_encerramento_callix("caller_hangup") == (1, "Cliente desligou")
        assert mapear_encerramento_callix(None) == (None, "Desconhecido")

    def test_limpar_info_chamadas_filtra_menor_30s_e_separa_mudas(self):
        limpeza = LimpezaCallix()
        payload = {
            "data": [
                {
                    "id": "5658185",
                    "type": "campaign_completed_calls",
                    "attributes": {
                        "started_at": "2026-12-16T18:47:54.991000Z",
                        "duration": 33,
                        "service_duration": 14,
                        "destination_phone": "+55 (21) 96424-7523",
                        "hangup_cause": 2,
                        "has_audio": True,
                        "audio_link": "/api/v1/campaign_completed_calls/5658185/audio",
                    },
                    "relationships": {
                        "agent": {"data": {"type": "users", "id": "40"}},
                    },
                },
                {
                    "id": "5658186",
                    "type": "campaign_completed_calls",
                    "attributes": {
                        "started_at": "2026-12-16T18:49:00.000000Z",
                        "duration": 10,
                        "service_duration": 3,
                        "destination_phone": "11999990000",
                        "hangup_cause": 1,
                        "has_audio": False,
                    },
                    "relationships": {"agent": {"data": None}},
                },
                {
                    "id": "5658187",
                    "type": "campaign_completed_calls",
                    "attributes": {
                        "started_at": "2026-12-16T18:50:00.000000Z",
                        "duration": 50,
                        "service_duration": 30,
                        "destination_phone": "11988887777",
                        "hangup_cause": 1,
                        "has_audio": True,
                    },
                    "relationships": {"agent": {"data": None}},
                },
            ],
            "included": [
                {"id": "40", "type": "users", "attributes": {"name": "Maria Silva"}},
            ],
        }

        com_audio, mudas = limpeza.limpar_info_chamadas(
            chamadas_json=payload,
            equipe="afsilvacontech",
            data_ref=date(2026, 12, 16),
            tech=42,
        )

        # Chamada 5658187 (duracao_atendimento=30) deve ser descartada (< 30s)
        assert len(com_audio) == 1
        assert len(mudas) == 1
        assert all(isinstance(r, InfoChamadaRegistro) for r in com_audio + mudas)

        r0 = com_audio[0]
        assert r0.chamada_id == "5658185"
        assert r0.discador == "callix"
        assert r0.tech == 42
        assert r0.equipe == "afsilva"
        assert r0.operador == "Maria Silva"
        assert r0.numero == "+5521964247523"
        assert r0.duracao_total == 33
        assert r0.duracao_atendimento == 14
        assert r0.encerramento_codigo == 2
        assert r0.encerramento_descricao == "Operador desligou"
        assert r0.audio_link == "/api/v1/campaign_completed_calls/5658185/audio"

        m0 = mudas[0]
        assert m0.chamada_id == "5658186"
        assert m0.operador == "Desconhecido"
        assert m0.encerramento_descricao == "Cliente desligou"
        assert m0.duracao_atendimento == 3

    def test_database_callix_salvar_info_chamadas_e_mudas_cria_estrutura(self):
        mock_conn = MagicMock()
        mock_conn.cursor = MagicMock()
        mock_conn.conexao = MagicMock()
        with patch("src.rivex.database.database_callix.database_callix.DatabaseBase") as mock_db_cls:
            mock_db = mock_db_cls.return_value
            mock_db.cursor = mock_conn.cursor
            mock_db.conexao = mock_conn.conexao
            mock_db.resolver_tech_trello.return_value = 777

            db = DatabaseCallix(conexao_compartilhada=mock_conn)
            sqls_executadas = " ".join(
                str(call.args[0]) for call in mock_conn.cursor.execute.call_args_list if call.args
            )
            assert "core.info_chamadas" in sqls_executadas
            assert "core.chamadas_mudas" in sqls_executadas
            assert "resumo.vw_info_chamadas_trusted" in sqls_executadas
            assert "ic.duracao_atendimento > 4" in sqls_executadas

            chamada = InfoChamadaRegistro(
                discador="callix",
                tech=0,
                equipe="afsilva",
                chamada_id="5658185",
                data=date(2026, 12, 16),
                operador="Maria",
                numero="+5521964247523",
                duracao_total=30,
                duracao_atendimento=15,
                encerramento_codigo=1,
                encerramento_descricao="Cliente desligou",
                audio_link="/api/v1/campaign_completed_calls/5658185/audio",
            )
            muda = InfoChamadaRegistro(
                discador="callix",
                tech=0,
                equipe="afsilva",
                chamada_id="5658186",
                data=date(2026, 12, 16),
                operador="Maria",
                numero="+5521964247524",
                duracao_total=10,
                duracao_atendimento=3,
                encerramento_codigo=1,
                encerramento_descricao="Cliente desligou",
                audio_link=None,
            )
            qtd_audio = db.salvar_info_chamadas([chamada])
            qtd_mudas = db.salvar_chamadas_mudas([muda])

        assert qtd_audio == 1
        assert qtd_mudas == 1
        assert mock_db.resolver_tech_trello.call_count == 2
        assert mock_conn.cursor.executemany.call_count == 2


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
