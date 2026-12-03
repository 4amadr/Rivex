from __future__ import annotations

from datetime import date
from unittest.mock import MagicMock

import pytest

from src.rivex.data_processing.Vonix.limpeza_vonix import LimpezaVonix
from src.rivex.database.config_database import ConexaoDatabaseRivex
from src.rivex.database.database_vonix.database_vonix import DatabaseVonix
from src.rivex.domain.exceptions import ErroValidacaoResposta
from src.rivex.domain.registros import ClienteRegistro, OperadorRegistro, ResultadoExtracao
from src.rivex.environments.discadores.vonix.fluxo_coleta import GetDadosVonix
from src.rivex.pipeline.pipeline_discador.pipeline_vonix import PipelineVonix


HTML_OVERVIEW_AGENTS = """
<html><body>
<table class="grid">
    <tr>
        <th>Indicador</th>
        <th>Hoje</th>
        <th>01/12 (ter)</th>
        <th>30/11 (seg)</th>
    </tr>
    <tr><th>Média Geral</th></tr>
    <tr><td>Ativo</td><td>18</td><td>255</td><td>250</td></tr>
    <tr><td>Receptivo</td><td>0</td><td>0</td><td>0</td></tr>
    <tr><th>Rosiene Santos</th></tr>
    <tr><td>Ativo</td><td>31</td><td>0</td><td>289</td></tr>
    <tr><td>Receptivo</td><td>0</td><td>0</td><td>0</td></tr>
    <tr><th>Graziele Costa</th></tr>
    <tr><td>Ativo</td><td>35</td><td>308</td><td>273</td></tr>
    <tr><td>Receptivo</td><td>0</td><td>2</td><td>0</td></tr>
    <tr><th>Luana Ribeiro</th></tr>
    <tr><td>Ativo</td><td>15</td><td>236</td><td>277</td></tr>
    <tr><td>Receptivo</td><td>0</td><td>0</td><td>0</td></tr>
</table>
</body></html>
"""


def _fake_db_conn() -> MagicMock:
    conn = MagicMock(spec=ConexaoDatabaseRivex)
    conn.cursor = MagicMock()
    conn.conexao = MagicMock()
    return conn


class TestVonixColetaOperadores:
    def test_get_chamadas_usa_endpoint_calls_por_status_e_data_com_timer(self, monkeypatch):
        sleeps: list[float] = []
        monkeypatch.setattr(
            "src.rivex.environments.discadores.vonix.fluxo_coleta.time.sleep",
            lambda s: sleeps.append(s),
        )
        gd = GetDadosVonix(
            "http://vonix.local",
            pausa_requisicoes=0.75,
            pausa_entre_filas=1.5,
        )
        gd.config_vonix._autenticado = True
        gd.config_vonix._authenticity_token = "tok123"

        resp_html = MagicMock()
        resp_html.status_code = 200
        resp_html.text = "<html><script>var call_count = 10;</script></html>"
        resp_html.headers = {"Content-Type": "text/html"}

        resp_csv = MagicMock()
        resp_csv.status_code = 200
        resp_csv.text = (
            "Data;Tipo;Numero;Agente;Fila;Duracao;Espera;Posicao;Oferecimentos;Status\n"
            "25/11/2026 18:00:11;Ativa Automática;(19) 998681637;Graziele Costa (5061);09 TC - Banda Larga;4;1;1;1;Completada (Agente)\n"
        )
        resp_csv.headers = {"Content-Type": "application/vnd.ms-excel; charset=utf-8"}

        def _fake_get(*, url, headers=None, payload=None):
            if isinstance(payload, list) and ("to_csv", "1") in payload:
                return resp_csv
            return resp_html

        gd.http_requisitions.req_post = MagicMock(return_value=resp_html)
        gd.http_requisitions.req_get = MagicMock(side_effect=_fake_get)

        dados = gd.get_dados("tcrepresentacao", data_ref=date(2026, 11, 25))

        assert "agents_calls" in dados
        assert isinstance(dados["calls"], dict)
        assert set(dados["calls"].keys()) == {"totais", "aceitas", "recusadas", "abandonadas"}
        gd.http_requisitions.req_post.assert_not_called()

        # /calls chamado 5 vezes: 4 HTML por status (AUTO) + 1 CSV (completed, IN/OUT/AUTO)
        calls_gets = [
            c for c in gd.http_requisitions.req_get.call_args_list
            if c.kwargs["url"] == "http://vonix.local/calls"
        ]
        assert len(calls_gets) == 5
        html_gets = [c for c in calls_gets if ("to_csv", "0") in c.kwargs["payload"]]
        csv_gets = [c for c in calls_gets if ("to_csv", "1") in c.kwargs["payload"]]
        assert len(html_gets) == 4
        assert len(csv_gets) == 1

        statuses = [dict(c.kwargs["payload"])["status[select]"] for c in html_gets]
        assert statuses == ["", "completed", "discard", "abandon"]
        for c in html_gets:
            params_dict = dict(c.kwargs["payload"])
            assert params_dict["interval[select]"] == "custom"
            assert params_dict["interval[start_date]"] == "25/11/2026"
            assert params_dict["interval[end_date]"] == "25/11/2026"
            assert params_dict["queue[direction]"] == "tcrepresentacao"
            assert params_dict["directions[]"] == "AUTO"

        csv_payload = csv_gets[0].kwargs["payload"]
        assert ("status[select]", "completed") in csv_payload
        assert ("directions[]", "IN") in csv_payload
        assert ("directions[]", "OUT") in csv_payload
        assert ("directions[]", "AUTO") in csv_payload

        # Timer respeitado entre requisições
        assert len(sleeps) == 6
        assert all(s == pytest.approx(0.75) for s in sleeps)

    def test_extrair_chamadas_operadores_csv_normaliza_nomes_e_agrega(self):
        limpeza = LimpezaVonix()
        csv_conteudo = (
            "Data;Tipo;Numero;Agente;Fila;Duracao;Espera;Posicao;Oferecimentos;Status\n"
            "25/11/2026 18:00:11;Ativa Automática;(19) 998681637;Graziele Costa (5061);09 TC;4;1;1;1;Completada (Agente)\n"
            "25/11/2026 17:59:46;Ativa Automática;(15) 998392678;Graziele Costa (5061);09 TC;3;0;1;1;Completada (Agente)\n"
            "25/11/2026 17:59:39;Ativa Automática;(15) 997561630;Rosiene Santos (5099);09 TC;6;0;1;1;Completada (Chamador)\n"
            "25/11/2026 17:59:00;Ativa Automática;(15) 997561631;-;09 TC;0;0;1;1;Completada\n"
        )
        registros = limpeza.gerar_silver_chamadas_operadores(
            equipe="tcrepresentacao",
            agents_calls_conteudo=csv_conteudo,
            cliente_id=100001,
            tech=140401,
            data_ref=date(2026, 11, 25),
        )
        assert sorted(
            [(r.nome_operador, r.chamada_aceita, r.tech, r.data) for r in registros]
        ) == [
            ("Graziele Costa", 2, 140401, date(2026, 11, 25)),
            ("Rosiene Santos", 1, 140401, date(2026, 11, 25)),
        ]

    def test_extrair_chamadas_automaticas_formato_endpoint_calls(self):
        limpeza = LimpezaVonix()
        calls_dict = {
            "totais": "<script>var call_count = 18826;</script>",
            "aceitas": "<div>Exibindo de 1 até 100 em um total de: 476</div>",
            "recusadas": "<script>var call_count = 18346;</script>",
            "abandonadas": "<span>Chamadas Encontradas (4)</span>",
        }
        res = limpeza.extrair_chamadas_automaticas(calls_dict, data_ref=date(2026, 11, 25))
        assert res == {
            "totais": 18826,
            "aceitas": 476,
            "recusadas": 18346,
            "abandonadas": 4,
        }

        with pytest.raises(ErroValidacaoResposta, match="/calls"):
            limpeza.extrair_chamadas_automaticas(
                {"totais": "<html>sem marcador</html>"},
                data_ref=date(2026, 11, 25),
            )

    def test_extrair_e_gerar_silver_chamadas_operadores_por_data(self):
        limpeza = LimpezaVonix()
        registros = limpeza.gerar_silver_chamadas_operadores(
            equipe="tcrepresentacao",
            agents_calls_conteudo=HTML_OVERVIEW_AGENTS,
            cliente_id=100001,
            tech=140401,
            data_ref=date(2026, 12, 1),
        )

        assert len(registros) == 2
        assert all(isinstance(r, OperadorRegistro) for r in registros)
        assert [
            (r.tech, r.cliente, r.data, r.nome_operador, r.chamada_aceita, r.id)
            for r in registros
        ] == [
            (140401, "tcrepresentacao", date(2026, 12, 1), "Graziele Costa", 310, 100001),
            (140401, "tcrepresentacao", date(2026, 12, 1), "Luana Ribeiro", 236, 100001),
        ]

    def test_database_vonix_persiste_chamadas_agente_vonix_com_campos_esperados(self):
        conn = _fake_db_conn()
        db = DatabaseVonix(conexao_compartilhada=conn)
        conn.cursor.reset_mock()
        conn.conexao.reset_mock()

        cliente = ClienteRegistro(
            id=100001,
            discador="Vonix",
            cliente="tcrepresentacao",
            data=date(2026, 12, 1),
            chamadas=1000,
            aceitas=765,
            recusadas=200,
            abandonadas=35,
            agressividade=2.0,
        )
        chamadas_agentes = [
            OperadorRegistro(
                id=100001,
                discador="Vonix",
                tech=140401,
                cliente="tcrepresentacao",
                data=date(2026, 12, 1),
                nome_operador="Graziele Costa",
                chamada_aceita=308,
            )
        ]

        db.db_vonix(cliente, [], chamadas_agentes=chamadas_agentes)

        conn.cursor.execute.assert_called_once()
        conn.cursor.executemany.assert_called_once()
        query_exec, batch = conn.cursor.executemany.call_args.args
        assert "dados_discador.chamadas_agente_vonix" in query_exec
        assert batch == [
            {
                "tech": 140401,
                "equipe": "tcrepresentacao",
                "data": date(2026, 12, 1),
                "nome_agente": "Graziele Costa",
                "chamadas_agente": 308,
                "id": 100001,
            }
        ]
        conn.conexao.commit.assert_called_once()

    def test_rejeita_data_fora_da_janela_vonix_sem_sobrescrever_raw_ou_silver(self, monkeypatch):
        limpeza = LimpezaVonix()
        html_calls_sem_25_11 = """
        <table class="grid">
            <tr><th></th><th>Hoje</th><th>01/12 (ter)</th><th>26/11 (qui)</th></tr>
            <tr><td>Parametros de Qualidade - Automáticas</td></tr>
            <tr><td>Total</td><td>100</td><td>952</td><td>800</td></tr>
            <tr><td>Completadas</td><td>60</td><td>500</td><td>410</td></tr>
        </table>
        """

        with pytest.raises(ErroValidacaoResposta, match="25/11"):
            limpeza.extrair_chamadas_automaticas(html_calls_sem_25_11, data_ref=date(2026, 11, 25))

        with pytest.raises(ErroValidacaoResposta, match="25/11"):
            limpeza.extrair_chamadas_operadores(HTML_OVERVIEW_AGENTS, data_ref=date(2026, 11, 25))

        pipeline = PipelineVonix(url_base="https://vonix.local")
        monkeypatch.setattr(
            pipeline,
            "extrair",
            lambda _d: ResultadoExtracao(
                dados_brutos={
                    "filas_raw": "<html></html>",
                    "lista_filas": ["tcrepresentacao"],
                    "resultados": {
                        "tcrepresentacao": {
                            "queue_edit": '<input id="queue_name" value="tcrepresentacao" />',
                            "calls": html_calls_sem_25_11,
                            "agents": "<html></html>",
                            "agents_calls": HTML_OVERVIEW_AGENTS,
                        }
                    },
                },
                falhas_extracao=[],
            ),
        )

        class _FakeConnCtx:
            def __enter__(self):
                return _fake_db_conn()

            def __exit__(self, *args):
                return None

        mock_raw = MagicMock()
        mock_db = MagicMock()
        monkeypatch.setattr(
            "src.rivex.pipeline.pipeline_discador.pipeline_vonix.conexao_rivex",
            lambda _cfg=None: _FakeConnCtx(),
        )
        monkeypatch.setattr(
            "src.rivex.pipeline.pipeline_discador.pipeline_vonix.DatabaseClientesVonix",
            lambda **_kw: MagicMock(
                garantir_id_cliente=lambda *_a, **_k: 100001,
                carregar_mapa_tech=lambda: {"tcrepresentacao": 140401},
            ),
        )
        monkeypatch.setattr(
            "src.rivex.pipeline.pipeline_discador.pipeline_vonix.raw_vonix",
            lambda **_kw: mock_raw,
        )
        monkeypatch.setattr(
            "src.rivex.pipeline.pipeline_discador.pipeline_vonix.DatabaseVonix",
            lambda **_kw: mock_db,
        )

        resumo = pipeline.executar(data=date(2026, 11, 25), persistir_raw=True)

        assert resumo.data == date(2026, 11, 25)
        assert resumo.persistidos == 0
        assert len(resumo.falhas) == 1
        assert "25/11" in resumo.falhas[0]
        mock_raw.enviar_cliente_raw.assert_not_called()
        mock_raw.enviar_operador_raw.assert_not_called()
        mock_db.db_vonix.assert_not_called()
