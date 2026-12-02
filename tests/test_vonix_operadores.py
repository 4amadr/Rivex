from __future__ import annotations

from datetime import date
from unittest.mock import MagicMock

from src.rivex.data_processing.Vonix.limpeza_vonix import LimpezaVonix
from src.rivex.database.config_database import ConexaoDatabaseRivex
from src.rivex.database.database_vonix.database_vonix import DatabaseVonix
from src.rivex.domain.registros import ClienteRegistro, OperadorRegistro
from src.rivex.environments.discadores.vonix.fluxo_coleta import GetDadosVonix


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
    def test_get_chamadas_agentes_usa_mesma_logica_set_show_queue(self):
        gd = GetDadosVonix("http://vonix.local")
        gd.config_vonix._autenticado = True
        gd.config_vonix._authenticity_token = "tok123"

        resp_mock = MagicMock()
        resp_mock.status_code = 200
        resp_mock.text = "<html><table></table></html>"
        resp_mock.headers = {"Content-Type": "text/html"}
        gd.http_requisitions.req_post = MagicMock(return_value=resp_mock)
        gd.http_requisitions.req_get = MagicMock(return_value=resp_mock)

        dados = gd.get_dados("tcrepresentacao")

        assert "agents_calls" in dados
        post_calls = gd.http_requisitions.req_post.call_args_list
        assert len(post_calls) == 2
        assert post_calls[0].kwargs["payload"] == [
            ("authenticity_token", "tok123"),
            ("return_to", "/overview/calls"),
            ("queue_id[]", "tcrepresentacao"),
        ]
        assert post_calls[1].kwargs["payload"] == [
            ("authenticity_token", "tok123"),
            ("return_to", "/overview/agents"),
            ("queue_id[]", "tcrepresentacao"),
        ]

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
