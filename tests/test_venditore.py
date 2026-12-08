from __future__ import annotations

from datetime import date
from decimal import Decimal
from unittest.mock import MagicMock

import pytest

from src.rivex.config.settings import CredenciaisVenditore
from src.rivex.data_processing.venditore.venditore_cleaning import (
    RegistroVenditore,
    VenditoreCleaning,
)
from src.rivex.database.database_operadora.database_venditore import DatabaseVenditore
from src.rivex.database.database_raw.raw_data import raw_venditore
from src.rivex.domain.exceptions import (
    ErroAutenticacao,
    ErroConfiguracao,
    ErroValidacaoResposta,
)
from src.rivex.environments.operadoras.sip6.sip6_scrap import (
    FiltroRelatorioVenditore,
    ResultadoColetaVenditore,
    autenticar_venditore,
    classificar_resposta_relatorio,
    coletar_relatorio_venditore,
    montar_filtros_relatorio,
    montar_url_venditore,
)
from src.rivex.pipeline.pipeline_operadora.pipeline_pentagono import PipelinePentagono
from src.rivex.pipeline.pipeline_operadora.pipeline_venditore import PipelineVenditore
from src.rivex.utils.infra_utils.parsers import (
    extrair_inteiro_digitos,
    parse_decimal_ptbr,
    parse_duracao_min_seg,
    parse_int_ptbr,
    segundos_para_minutos_decimal,
)


HTML_TABELA_PAGINA_1 = """
<div class="row">
    <table class="table" id="tblMain">
        <thead>
            <tr>
                <th>Linha IP</th>
                <th>Total de Chamadas</th>
                <th>Tempo Total</th>
                <th>Fixo Nac.</th>
                <th>Móvel Nac.</th>
                <th>Total DDI</th>
                <th>Valor Total</th>
            </tr>
        </thead>
        <tbody>
            <tr>
                <td>4269#</td>
                <td>66.501</td>
                <td>36.723 min 30 seg</td>
                <td>080</td>
                <td>66.421</td>
                <td>000</td>
                <td>1.064,62</td>
            </tr>
            <tr>
                <td>6014#</td>
                <td>182</td>
                <td>204 min 54 seg</td>
                <td>003</td>
                <td>179</td>
                <td>000</td>
                <td>5,71</td>
            </tr>
        </tbody>
    </table>
    <div class="widget-footer">
        <ul><li class="page_jump" data-page="2">2</li></ul>
    </div>
</div>
"""

HTML_TABELA_PAGINA_2 = """
<div class="row">
    <table class="table" id="tblMain">
        <tbody>
            <tr>
                <td>4270#</td>
                <td>7.701</td>
                <td>4.371 min 18 seg</td>
                <td>000</td>
                <td>7.701</td>
                <td>000</td>
                <td>170,48</td>
            </tr>
        </tbody>
    </table>
</div>
"""

HTML_SEM_REGISTROS = """
<div class="alert alert-warning">
    <h4 class="alert-heading">Nenhum registro encontrado!</h4>
</div>
"""

HTML_PERMISSAO_NEGADA = """
<div class="alert alert-danger">
    Você não possui permissões para acessar essa opção.
</div>
"""

HTML_PERIODO_EXCEDIDO = """
<div class="alert alert-warning">
    Período máximo de pesquisa: 15 dias!
</div>
"""


def _mock_response(
    status_code: int = 200,
    text: str = "",
    json_data=None,
    content_type: str = "text/html; charset=utf-8",
):
    resp = MagicMock()
    resp.status_code = status_code
    resp.text = text
    resp.content = text.encode("utf-8")
    resp.headers = {"Content-Type": content_type}
    if json_data is not None:
        resp.json.return_value = json_data
    return resp


def test_parsers_auxiliares_ptbr_e_duracao():
    assert parse_int_ptbr("66.501") == 66501
    assert parse_int_ptbr("080") == 80
    assert parse_decimal_ptbr("1.064,62") == Decimal("1064.62")
    assert parse_duracao_min_seg("36.723 min 30 seg") == 36723 * 60 + 30
    assert parse_duracao_min_seg("invalido") is None
    assert segundos_para_minutos_decimal(2203410) == Decimal("36723.50")
    assert extrair_inteiro_digitos("4269#") == 4269
    assert extrair_inteiro_digitos("###") is None


def test_montar_url_e_filtros_venditore():
    assert montar_url_venditore("https://painel3.grupovenditore.com.br/", "relatorio_data") == (
        "https://painel3.grupovenditore.com.br/relatorioAgrupadoLinhas/data"
    )
    with pytest.raises(ErroConfiguracao):
        montar_url_venditore("", "validate")

    params = montar_filtros_relatorio(
        FiltroRelatorioVenditore(
            data_inicio=date(2026, 12, 1),
            data_fim=date(2026, 12, 1),
            tipo_chamada="0",
            filtro="4269#",
        ),
        pagina=1,
    )
    assert params == {
        "txtDataI": "01/12/2026",
        "txtDataF": "01/12/2026",
        "txtTipo": "0",
        "PAGE": "1",
        "txtFiltro": "4269#",
    }

    with pytest.raises(ValueError, match="15 dias"):
        montar_filtros_relatorio(
            FiltroRelatorioVenditore(data_inicio=date(2026, 11, 1), data_fim=date(2026, 12, 1))
        )

    with pytest.raises(ValueError, match="inválido"):
        montar_filtros_relatorio(
            FiltroRelatorioVenditore(data_inicio=date(2026, 12, 1), tipo_chamada="xx")
        )


def test_autenticar_venditore_dois_passos_e_falhas():
    creds = CredenciaisVenditore(
        url_base="https://painel3.grupovenditore.com.br",
        usuario="user",
        senha="pwd",
    )
    http = MagicMock()
    http.req_post.side_effect = [
        _mock_response(
            200,
            '{"error":false,"logged":true}',
            {"error": False, "logged": True},
            "text/html; charset=utf-8",
        ),
        _mock_response(200, "<html>Dashboard</html>"),
    ]
    autenticar_venditore(http, creds)
    assert http.req_post.call_count == 2

    http_2fa = MagicMock()
    http_2fa.req_post.return_value = _mock_response(
        200, '{"require_2fa":true}', {"require_2fa": True}, "application/json"
    )
    with pytest.raises(ErroAutenticacao, match="2FA"):
        autenticar_venditore(http_2fa, creds)


def test_classificar_resposta_e_paginacao_com_reauth():
    assert classificar_resposta_relatorio(HTML_TABELA_PAGINA_1)[0] == "ok"
    assert classificar_resposta_relatorio(HTML_SEM_REGISTROS)[0] == "sem_registros"
    assert classificar_resposta_relatorio(HTML_PERMISSAO_NEGADA)[0] == "permissao_negada"
    assert classificar_resposta_relatorio(HTML_PERIODO_EXCEDIDO)[0] == "periodo_excedido"

    creds = CredenciaisVenditore(
        url_base="https://painel3.grupovenditore.com.br",
        usuario="user",
        senha="pwd",
    )
    http = MagicMock()
    http.req_get.side_effect = [
        _mock_response(200, HTML_PERMISSAO_NEGADA),
        _mock_response(200, HTML_TABELA_PAGINA_1),
        _mock_response(200, HTML_TABELA_PAGINA_2),
    ]
    http.req_post.side_effect = [
        _mock_response(200, '{"error":false,"logged":true}', {"error": False, "logged": True}),
        _mock_response(200, "<html>Dashboard</html>"),
    ]

    paginas, sem_reg = coletar_relatorio_venditore(
        http_client=http,
        credenciais=creds,
        filtro_relatorio=FiltroRelatorioVenditore(data_inicio=date(2026, 12, 1)),
        pausa_entre_paginas=0.0,
    )
    assert not sem_reg
    assert len(paginas) == 2
    assert paginas[0]["pagina"] == 1
    assert paginas[1]["pagina"] == 2
    assert http.req_post.call_count == 2


def test_venditore_cleaning():
    cleaner = VenditoreCleaning()
    registros = cleaner.limpar_coleta(
        paginas_html=[
            {"pagina": 1, "html": HTML_TABELA_PAGINA_1, "sem_registros": False},
            {"pagina": 2, "html": HTML_TABELA_PAGINA_2, "sem_registros": False},
        ],
        data_ref=date(2026, 12, 1),
    )
    assert len(registros) == 3

    r0 = registros[0]
    assert r0.tech == 4269
    assert r0.linha_ip == "4269#"
    assert r0.chamadas_tarifadas == 66501
    assert r0.tempo_total_segundos == 36723 * 60 + 30
    assert r0.minutagem == Decimal("36723.50")
    assert r0.custo == Decimal("1064.62")
    assert r0.fixo_nacional == 80
    assert r0.movel_nacional == 66421

    html_tempo_invalido = (
        '<table id="tblMain"><tbody><tr>'
        "<td>4269#</td><td>10</td><td>invalido</td><td>0</td><td>10</td><td>0</td><td>1,00</td>"
        "</tr></tbody></table>"
    )
    with pytest.raises(ErroValidacaoResposta):
        cleaner.limpar_html_pagina(html_tempo_invalido, date(2026, 12, 1))


def test_raw_e_silver_db_e_pipeline(monkeypatch):
    fake_conn = MagicMock()
    fake_cursor = MagicMock()
    fake_conn.cursor = fake_cursor
    fake_conn.conexao = fake_conn

    assert raw_venditore.gerar_entity(date(2026, 12, 1), pagina=1) == "venditore:2026-12-01:p1:t0"
    db_raw = raw_venditore(conexao_compartilhada=fake_conn)
    entity = db_raw.enviar_venditore_raw(HTML_TABELA_PAGINA_1, data_coleta=date(2026, 12, 1), pagina=1)
    assert entity == "venditore:2026-12-01:p1:t0"
    assert fake_conn.commit.called

    db_silver = DatabaseVenditore(conexao_compartilhada=fake_conn)
    reg = RegistroVenditore(
        tech=4269,
        linha_ip="4269#",
        data=date(2026, 12, 1),
        chamadas_tarifadas=66501,
        minutagem=Decimal("36723.50"),
        tempo_total_segundos=2203410,
        custo=Decimal("1064.62"),
        fixo_nacional=80,
        movel_nacional=66421,
        total_ddi=0,
    )
    assert db_silver.salvar_registros([reg]) == 1
    assert fake_cursor.executemany.called

    fake_ctx = MagicMock()
    fake_ctx.__enter__.return_value = fake_conn
    fake_ctx.__exit__.return_value = None
    monkeypatch.setattr(
        "src.rivex.pipeline.pipeline_operadora.pipeline_venditore.conexao_rivex",
        lambda db_settings=None: fake_ctx,
    )
    monkeypatch.setattr(
        "src.rivex.pipeline.pipeline_operadora.pipeline_venditore.coletar_dados_venditore",
        lambda **kwargs: ResultadoColetaVenditore(
            data_referencia=date(2026, 12, 1),
            paginas_html=[{"pagina": 1, "html": HTML_TABELA_PAGINA_1, "sem_registros": False}],
            entities_raw=["venditore:2026-12-01:p1:t0"],
            sem_registros=False,
        ),
    )

    resumo = PipelineVenditore().executar(data=date(2026, 12, 1), persistir_raw=True)
    assert resumo.total == 2
    assert resumo.persistidos == 2
    assert resumo.falhas == []


def test_pipeline_pentagono_usa_sip6_e_diferencia_operadora(monkeypatch):
    fake_conn = MagicMock()
    fake_cursor = MagicMock()
    fake_conn.cursor = fake_cursor
    fake_conn.conexao = fake_conn

    fake_ctx = MagicMock()
    fake_ctx.__enter__.return_value = fake_conn
    fake_ctx.__exit__.return_value = None

    raw_chamadas: list[dict] = []
    monkeypatch.setattr(
        "src.rivex.pipeline.pipeline_operadora.pipeline_pentagono.conexao_rivex",
        lambda db_settings=None: fake_ctx,
    )
    monkeypatch.setattr(
        "src.rivex.pipeline.pipeline_operadora.pipeline_pentagono.coletar_dados_sip6",
        lambda **kwargs: ResultadoColetaVenditore(
            data_referencia=date(2026, 12, 1),
            paginas_html=[{"operadora": "pentagono", "pagina": 1, "html": HTML_TABELA_PAGINA_1, "sem_registros": False}],
            entities_raw=[],
            sem_registros=False,
            operadora="pentagono",
        ),
    )
    monkeypatch.setattr(
        "src.rivex.pipeline.pipeline_operadora.pipeline_pentagono.enviar_sip6_raw",
        lambda **kwargs: raw_chamadas.append(kwargs) or ["pentagono:2026-12-01:p1:t0"],
    )

    resumo = PipelinePentagono().executar(data=date(2026, 12, 1), persistir_raw=True)
    assert resumo.pipeline == "pentagono"
    assert resumo.data == date(2026, 12, 1)
    assert resumo.total == 2
    assert resumo.persistidos == 2
    assert raw_chamadas[0]["operadora"] == "pentagono"
    assert raw_venditore.gerar_entity(date(2026, 12, 1), pagina=1, operadora="pentagono") == "pentagono:2026-12-01:p1:t0"
