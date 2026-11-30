from __future__ import annotations

import re
from datetime import date
from decimal import Decimal
from pathlib import Path

import pytest

from src.rivex.data_processing.Callix.limpeza_callix import LimpezaCallix
from src.rivex.data_processing.IPBox.limpeza_ipbox import LimpezaIpbox
from src.rivex.data_processing.Vonix.limpeza_vonix import LimpezaVonix
from src.rivex.domain import ClienteRegistro, OperadorRegistro, TransformerProtocol
from src.rivex.utils.infra_utils import parse_float_seguro, parse_int_seguro


class TestParsersSeguros:
    @pytest.mark.parametrize(
        ("entrada", "esperado"),
        [
            (None, 0),
            ("", 0),
            ("   ", 0),
            ("-", 0),
            ("--", 0),
            ("N/A", 0),
            (True, 0),
            (False, 0),
            (42, 42),
            (42.9, 42),
            (Decimal("15.7"), 15),
            ("123", 123),
            ("5.50% 952", 952),
            ("12,50% 1080", 1080),
            ("50%", 50),
            ("1.234,56", 1234),
            ("invalido", 0),
            (float("nan"), 0),
            (float("inf"), 0),
        ],
    )
    def test_parse_int_seguro(self, entrada, esperado):
        assert parse_int_seguro(entrada) == esperado

    def test_parse_int_seguro_respeita_default(self):
        assert parse_int_seguro("-", default=-1) == -1
        assert parse_int_seguro(None, default=7) == 7

    @pytest.mark.parametrize(
        ("entrada", "esperado"),
        [
            (None, 0.0),
            ("", 0.0),
            ("-", 0.0),
            ("--", 0.0),
            (True, 0.0),
            (3, 3.0),
            (2.75, 2.75),
            (Decimal("1.25"), 1.25),
            ("2,75", 2.75),
            ("1.234,56", 1234.56),
            ("5.50%", 5.5),
            ("5,50%", 5.5),
            ("5.50% 952", 952.0),
            ("abc", 0.0),
            (float("nan"), 0.0),
        ],
    )
    def test_parse_float_seguro(self, entrada, esperado):
        assert parse_float_seguro(entrada) == pytest.approx(esperado)

    def test_sem_chamadas_diretas_int_ou_float_desprotegidas_no_transform(self):
        raiz = Path(__file__).resolve().parents[1]
        for pasta in ("src/rivex/data_processing", "src/rivex/utils/beautiful_soup_utils"):
            for arquivo in sorted((raiz / pasta).rglob("*.py")):
                conteudo = arquivo.read_text(encoding="utf-8")
                assert not re.search(r"(?<!\w)(int|float)\s*\(", conteudo), (
                    f"Chamada direta a int()/float() encontrada em {arquivo}"
                )


class TestCallixAgregacaoPorUserId:
    def test_agrega_operadores_homonimos_separadamente_por_user_id_e_popula_operador_id(self):
        limpeza = LimpezaCallix()
        dados_brutos = {
            "cliente_id": 100001,
            "equipe": "alphacontech",
            "operadores_contratados": "10",
            "resumo": {
                "data": [
                    {
                        "attributes": {
                            "outgoing_count": "100",
                            "outgoing_completed_count": "60",
                            "outgoing_missed_count": "40",
                            "outgoing_missed_agents_count": "-",
                        }
                    }
                ]
            },
            "operadores": {
                "included": [
                    {"id": "10", "type": "users", "attributes": {"name": "Maria Silva"}},
                    {"id": "20", "type": "users", "attributes": {"name": "Maria Silva"}},
                ],
                "data": [
                    {
                        "relationships": {"user": {"data": {"id": "10"}}},
                        "attributes": {"campaign_calls": 15},
                    },
                    {
                        "relationships": {"user": {"data": {"id": "10"}}},
                        "attributes": {"campaign_calls": 5},
                    },
                    {
                        "relationships": {"user": {"data": {"id": "20"}}},
                        "attributes": {"campaign_calls": "8"},
                    },
                ],
            },
        }

        cliente_reg, agentes_reg = limpeza.transformar(dados_brutos, data_ref=date(2026, 11, 27))

        assert isinstance(cliente_reg, ClienteRegistro)
        assert cliente_reg.chamadas == 100
        assert cliente_reg.abandonadas == 0
        assert len(agentes_reg) == 2
        por_id = {a.operador_id: (a.nome_operador, a.chamada_aceita) for a in agentes_reg}
        assert por_id == {
            "10": ("Maria Silva", 20),
            "20": ("Maria Silva", 8),
        }


class TestIpboxMultiTimesEMapaO1:
    def test_extrair_agentes_json_itera_todos_os_times_com_mapa_normalizado(self):
        limpeza = LimpezaIpbox()
        limpeza.filtrar_filas_ativas(
            [
                {"id_fila": "1", "nome_fila": "Equipe Alpha - 01"},
                {"id_fila": "2", "nome_fila": "Equipe Beta - 02"},
                {"id_fila": "3", "nome_fila": "Fila Teste"},
            ]
        )
        assert "equipe alpha" in limpeza.filas_ativas_normalizadas
        assert "equipe beta" in limpeza.filas_ativas_normalizadas
        assert "fila teste" not in limpeza.filas_ativas_normalizadas

        cliente_beta = ClienteRegistro(
            id=100002,
            discador="IPBox",
            cliente="Equipe Beta - 02",
            data=date(2026, 11, 27),
            chamadas=50,
            aceitas=30,
            recusadas=15,
            abandonadas=5,
            agressividade=2.0,
        )
        agentes_json = {
            "data": [
                {
                    "id": "ag-1",
                    "agente": "Joao",
                    "times": ["Equipe Alpha - 01", "Équipe Bêta - 02"],
                    "atendimentos": "14",
                },
                {
                    "id": "ag-2",
                    "agente": "Ana",
                    "times": ["Equipe Inativa", "Equipe Beta - 02"],
                    "atendimentos": "-",
                },
                {
                    "agente": "TOTAIS",
                    "times": ["Equipe Beta - 02"],
                    "atendimentos": 99,
                },
            ]
        }

        agentes = limpeza.extrair_agentes_json(
            agentes_json=agentes_json,
            cliente_reg=cliente_beta,
            data_ref=date(2026, 11, 27),
        )

        assert len(agentes) == 2
        assert [(a.nome_operador, a.chamada_aceita, a.operador_id) for a in agentes] == [
            ("Joao", 14, "ag-1"),
            ("Ana", 0, "ag-2"),
        ]


class TestVonixRetornoCanonicoETransformerProtocol:
    def test_todos_os_higienizadores_implementam_transformer_protocol(self):
        assert isinstance(LimpezaCallix(), TransformerProtocol)
        assert isinstance(LimpezaIpbox(), TransformerProtocol)
        assert isinstance(LimpezaVonix(), TransformerProtocol)

    def test_limpeza_vonix_retorna_tupla_canonica_diretamente(self):
        limpeza = LimpezaVonix()
        queue_edit_html = """
        <html><body>
            <input id="queue_name" value="Fila Alpha" />
            <input id="dialer_dial_speed" value="2,5" />
            <select id="queue_lcr_profile_id"><option selected>ROTA_VONIX</option></select>
        </body></html>
        """
        calls_html = """
        <html><body>
            <table class="grid">
                <tr><th></th><th>Hoje</th><th>27/11</th></tr>
                <tr><td>Parametros de Qualidade - Automáticas</td></tr>
                <tr><td>Total</td><td>100</td><td>5.50% 952</td></tr>
                <tr><td>Completadas</td><td>60</td><td>60.00% 500</td></tr>
                <tr><td>Descartadas</td><td>30</td><td>30.00% 300</td></tr>
                <tr><td>Abandonadas</td><td>10</td><td>10.00% 152</td></tr>
            </table>
        </body></html>
        """
        agents_html = """
        <html><body>
            <table class="grid">
                <tr><td>1</td><td>Carlos</td><td>MAT-01</td><td>Logado</td><td>Fila Alpha, Outra</td></tr>
                <tr><td>2</td><td>Pedro</td><td>MAT-02</td><td>Deslogado</td><td>Fila Alpha</td></tr>
            </table>
        </body></html>
        """

        cliente_reg, operadores_reg = limpeza.transformar(
            {
                "equipe": "fila_alpha",
                "cliente_id": 100010,
                "queue_edit": queue_edit_html,
                "calls": calls_html,
                "agents": agents_html,
            },
            data_ref=date(2026, 11, 27),
        )

        assert isinstance(cliente_reg, ClienteRegistro)
        assert cliente_reg.id == 100010
        assert cliente_reg.discador == "Vonix"
        assert cliente_reg.cliente == "fila_alpha"
        assert cliente_reg.chamadas == 952
        assert cliente_reg.aceitas == 500
        assert cliente_reg.recusadas == 300
        assert cliente_reg.abandonadas == 152
        assert cliente_reg.agressividade == 2.5
        assert cliente_reg.rota_cliente == "ROTA_VONIX"
        assert cliente_reg.operadores_contratados == 1

        assert len(operadores_reg) == 1
        assert isinstance(operadores_reg[0], OperadorRegistro)
        assert operadores_reg[0].operador_id == "MAT-01"
        assert operadores_reg[0].nome_operador == "Carlos"
        assert operadores_reg[0].cliente == "Fila Alpha"
