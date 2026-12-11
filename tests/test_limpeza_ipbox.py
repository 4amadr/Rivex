from __future__ import annotations

from datetime import date

from src.rivex.data_processing.IPBox.limpeza_ipbox import (
    LimpezaIpbox,
    limpar_nome_cliente,
    normalizar_nome_comparacao,
)

HTML_EDIT_FILA = """
<html>
  <body>
    <select name="obj_fila_cc_operacao_id">
      <option value="1" selected>1063#01 - Thiago_236</option>
    </select>
    <select id="obj_fila_valor_overdial" name="obj_fila_valor_overdial">
      <option value="6" selected>6</option>
    </select>
    <select id="obj_fila_canal_dialer" name="obj_fila_canal_dialer">
      <option value="SIP/venditore/" selected>SIP/venditore/</option>
    </select>
    <div id="gridUsuarios">
      <table class="grid">
        <tr class="linha1"><td>thiago.02</td><td>Agente</td></tr>
        <tr class="linha2"><td>thiago.03</td><td>Agente</td></tr>
      </table>
    </div>
  </body>
</html>
"""


def test_limpeza_ipbox_extrai_config_chamadas_agentes_e_empacota():
    limpeza = LimpezaIpbox()
    limpeza.construir_mapa_filas_normalizadas(["1063#01 - Thiago_236 1"])

    config = limpeza.extrair_config_fila(HTML_EDIT_FILA, fallback_operacao="1063#01 - Thiago_236")
    assert config.operacao == "1063#01 - Thiago_236"
    assert config.agressividade == 6.0
    assert config.rota == "SIP/venditore/"
    assert config.operadores == ("thiago.02", "thiago.03")

    payload_chamadas = {
        "data": {
            "resultado": {
                "total": {"qtd": 100},
                "ATENDIDO": {"qtd": 45},
                "OCUPADO": {"qtd": 20},
                "SEM_RESPOSTA": {"qtd": 15},
                "DESCONHECIDO": {"qtd": 5},
                "CONGESTIONADO": {"qtd": 15},
            }
        }
    }
    chamadas = limpeza.extrair_chamadas_json(payload_chamadas)
    assert chamadas == {"totais": 100, "aceitas": 45, "recusadas": 40, "abandonadas": 15}

    cliente_reg = limpeza.empacotar_cliente(
        cliente_id=100001,
        equipe="1063#01 - Thiago_236",
        data_ref=date(2026, 12, 1),
        chamadas_json=payload_chamadas,
        config_fila=config,
    )
    assert cliente_reg.cliente == "1063#01 - Thiago_236"
    assert cliente_reg.chamadas == 100

    payload_agentes = {
        "data": [
            {"id": "10", "agente": "thiago.02", "times": ["1063#01 - Thiago_236 1"], "atendimentos": "25"},
            {"codigo": "11", "agente": "thiago.03", "times": ["1063#01 - Thiago_236"], "atendimentos": "-"},
            {"id": "12", "agente": "outro.agente", "times": ["9999#01 - Outro"], "atendimentos": "10"},
            {"agente": "TOTAIS", "times": "", "atendimentos": "35"},
        ]
    }
    operadores_reg = limpeza.extrair_agentes_json(payload_agentes, cliente_reg, date(2026, 12, 1))
    assert [(o.nome_operador, o.chamada_aceita) for o in operadores_reg] == [
        ("thiago.02", 25),
        ("thiago.03", 0),
    ]


def test_limpeza_ipbox_helpers_de_nome():
    assert limpar_nome_cliente("1063#01 - Thiago_236 1") == "1063#01"
    assert normalizar_nome_comparacao("1063#01 - Thiago_236") == "1063#01 - thiago_236"
