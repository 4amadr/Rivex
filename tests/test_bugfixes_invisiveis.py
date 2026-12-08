from __future__ import annotations

import os
from datetime import date
from pathlib import Path
from unittest.mock import MagicMock

import pytest
import requests
from bs4 import BeautifulSoup

from src.rivex.config.settings import carregar_settings
from src.rivex.data_processing.Vonix.limpeza_vonix import LimpezaVonix
from src.rivex.domain.exceptions import ErroAutenticacao, ErroValidacaoResposta
from src.rivex.environments.discadores.vonix.fluxo_coleta import ConfigVonix, GetDadosVonix
from src.rivex.environments.operadoras.sip6.sip6_scrap import ResultadoColetaVenditore
from src.rivex.pipeline.pipeline_discador.pipeline_ipbox import PipelineIpbox
from src.rivex.pipeline.pipeline_discador.pipeline_vonix import PipelineVonix
from src.rivex.pipeline.pipeline_operadora.pipeline_venditore import PipelineVenditore
from src.rivex.utils.beautiful_soup_utils.beautiful_soup_utils import (
    extrair_chamadas_automaticas_html,
    extrair_chamadas_operadores_html,
)
from src.rivex.utils.infra_utils.date_config import DateConfig
from src.rivex.utils.infra_utils.parsers import parse_int_seguro
from src.rivex.utils.logging_config.redaction import REDACTED, redact_text


LOGIN_PAGE_HTML = """
<html>
  <body>
    <form action="/login/signin" method="post">
      <input type="hidden" name="authenticity_token" value="csrf_tok_1" />
      <input type="text" name="username" />
      <input type="password" name="password" />
    </form>
  </body>
</html>
"""


def _html_resp(body: str, url: str = "https://vonix.local/overview/calls") -> MagicMock:
    resp = MagicMock(spec=requests.Response)
    resp.status_code = 200
    resp.headers = {"Content-Type": "text/html; charset=utf-8"}
    resp.text = body
    resp.content = body.encode("utf-8")
    resp.url = url
    return resp


class TestBugR1VonixSilentLoginAndSessionExpiry:
    def test_autenticar_levanta_erro_quando_post_permanece_na_pagina_de_login(self):
        cfg = ConfigVonix("https://vonix.local")
        cfg.http_requisitions.req_get = MagicMock(
            return_value=_html_resp(LOGIN_PAGE_HTML, url="https://vonix.local/login/signin")
        )
        cfg.http_requisitions.req_post = MagicMock(
            return_value=_html_resp(LOGIN_PAGE_HTML, url="https://vonix.local/login/signin")
        )

        with pytest.raises(ErroAutenticacao):
            cfg.autenticar()
        assert cfg._autenticado is False

    def test_get_dados_levanta_erro_autenticacao_quando_sessao_expira_para_login(self):
        gd = GetDadosVonix("https://vonix.local")
        gd.config_vonix._autenticado = True
        gd.config_vonix._authenticity_token = "csrf_ok"

        gd.http_requisitions.req_get = MagicMock(
            return_value=_html_resp(LOGIN_PAGE_HTML, url="https://vonix.local/login/signin")
        )

        with pytest.raises(ErroAutenticacao):
            gd.get_dados("fila_alpha")


class TestBugR2VonixDefaultDateAndMissingColumnProtection:
    def test_pipeline_vonix_usa_ontem_por_padrao_e_preenche_data_no_resumo(self, monkeypatch):
        ontem_fixo = date(2026, 12, 1)
        monkeypatch.setattr(DateConfig, "ontem", staticmethod(lambda: ontem_fixo))

        pipeline = PipelineVonix(url_base="https://vonix.local")
        datas_recebidas: list[date] = []

        def _fake_extrair(d: date):
            datas_recebidas.append(d)
            from src.rivex.domain.registros import ResultadoExtracao

            return ResultadoExtracao(
                dados_brutos={"filas_raw": "<html></html>", "lista_filas": [], "resultados": {}},
                falhas_extracao=[],
            )

        class _FakeConnCtx:
            def __enter__(self):
                m = MagicMock()
                m.cursor = MagicMock()
                m.conexao = MagicMock()
                return m

            def __exit__(self, *args):
                return None

        monkeypatch.setattr(pipeline, "extrair", _fake_extrair)
        monkeypatch.setattr(
            "src.rivex.pipeline.pipeline_discador.pipeline_vonix.conexao_rivex",
            lambda _cfg=None: _FakeConnCtx(),
        )
        monkeypatch.setattr(
            "src.rivex.pipeline.pipeline_discador.pipeline_vonix.DatabaseClientesVonix",
            lambda **_kw: MagicMock(carregar_mapa_tech=lambda: {}),
        )
        monkeypatch.setattr(
            "src.rivex.pipeline.pipeline_discador.pipeline_vonix.DatabaseVonix",
            lambda **_kw: MagicMock(),
        )

        resumo = pipeline.executar(data=None, persistir_raw=False)
        assert datas_recebidas == [ontem_fixo]
        assert resumo.data == ontem_fixo

    def test_extrair_chamadas_automaticas_rejeita_data_ausente_no_cabecalho(self):
        soup = BeautifulSoup(
            """
            <table class="grid">
                <tr><th></th><th>Hoje</th><th>01/12 (ter)</th><th>30/11 (seg)</th></tr>
                <tr><td>Parametros de Qualidade - Automáticas</td></tr>
                <tr><td>Total</td><td>100</td><td>952</td><td>800</td></tr>
                <tr><td>Completadas</td><td>60</td><td>500</td><td>410</td></tr>
            </table>
            """,
            "html.parser",
        )
        with pytest.raises(ErroValidacaoResposta, match="20/11"):
            extrair_chamadas_automaticas_html(soup, data_ref=date(2026, 11, 20))

    def test_extrair_chamadas_operadores_rejeita_data_ausente_no_cabecalho(self):
        soup = BeautifulSoup(
            """
            <table class="grid">
                <tr><th>Indicador</th><th>Hoje</th><th>01/12 (ter)</th></tr>
                <tr><th>Graziele Costa</th></tr>
                <tr><td>Ativo</td><td>35</td><td>308</td></tr>
            </table>
            """,
            "html.parser",
        )
        with pytest.raises(ErroValidacaoResposta, match="20/11"):
            extrair_chamadas_operadores_html(soup, data_ref=date(2026, 11, 20))


class TestBugR3ParseIntSeguroMilharPtBr:
    @pytest.mark.parametrize(
        ("entrada", "esperado"),
        [
            ("1.234", 1234),
            ("66.501", 66501),
            ("149.463", 149463),
            ("5.50% 1.234", 1234),
            ("12,50% 14.900", 14900),
            ("1.234.567", 1234567),
            ("-1.250", -1250),
        ],
    )
    def test_parse_int_seguro_nao_trunca_separador_de_milhar_ptbr(self, entrada, esperado):
        assert parse_int_seguro(entrada) == esperado


class TestBugR4VenditoreConexaoAposScrapingHttp:
    def test_pipeline_venditore_abre_conexao_db_somente_apos_coleta_http(self, monkeypatch):
        eventos: list[str] = []
        fake_conn = MagicMock()
        fake_conn.cursor = MagicMock()
        fake_conn.conexao = fake_conn

        class _FakeCtx:
            def __enter__(self):
                eventos.append("db_open")
                return fake_conn

            def __exit__(self, *args):
                eventos.append("db_close")
                return None

        html_ok = (
            '<table id="tblMain"><tbody><tr>'
            "<td>4269#</td><td>10</td><td>1 min 30 seg</td><td>0</td><td>10</td><td>0</td><td>2,50</td>"
            "</tr></tbody></table>"
        )

        def _fake_coleta(**kwargs):
            assert kwargs.get("persistir_raw") is False
            assert kwargs.get("conexao_compartilhada") is None
            eventos.append("http_scrape")
            return ResultadoColetaVenditore(
                data_referencia=date(2026, 12, 1),
                paginas_html=[{"pagina": 1, "html": html_ok, "sem_registros": False}],
                entities_raw=[],
                sem_registros=False,
            )

        monkeypatch.setattr(
            "src.rivex.pipeline.pipeline_operadora.pipeline_venditore.conexao_rivex",
            lambda db_settings=None: _FakeCtx(),
        )
        monkeypatch.setattr(
            "src.rivex.pipeline.pipeline_operadora.pipeline_venditore.coletar_dados_venditore",
            _fake_coleta,
        )
        monkeypatch.setattr(
            "src.rivex.pipeline.pipeline_operadora.pipeline_venditore.enviar_venditore_raw",
            lambda **kwargs: eventos.append("save_raw") or ["venditore:2026-12-01:p1:t0"],
        )
        monkeypatch.setattr(
            "src.rivex.pipeline.pipeline_operadora.pipeline_venditore.DatabaseVenditore.salvar_registros",
            lambda self, regs: eventos.append("save_silver") or len(regs),
        )

        resumo = PipelineVenditore().executar(data=date(2026, 12, 1), persistir_raw=True)
        assert resumo.persistidos == 1
        assert eventos == ["http_scrape", "db_open", "save_raw", "save_silver", "db_close"]


class TestBugR5DotenvInterpolationERedaction:
    def test_carregar_settings_preserva_cifrao_literal_sem_interpolar_variaveis(
        self, tmp_path: Path, monkeypatch
    ):
        env_file = tmp_path / ".env"
        env_file.write_text(
            'HOST_DB=db.local\n'
            'PORT_DB=5432\n'
            'DATABASE_CONTECH=postgres\n'
            'USER_DB=postgres\n'
            'SENHA_DB="prefixo${VAR_NAO_DEFINIDA_XYZ}sufixo"\n',
            encoding="utf-8",
        )
        for k in ("HOST_DB", "PORT_DB", "DATABASE_CONTECH", "USER_DB", "SENHA_DB", "VAR_NAO_DEFINIDA_XYZ"):
            monkeypatch.delenv(k, raising=False)
        monkeypatch.chdir(tmp_path)

        cfg = carregar_settings()
        assert cfg.db is not None
        assert cfg.db.password == "prefixo${VAR_NAO_DEFINIDA_XYZ}sufixo"

    def test_redact_text_nao_corrompe_mensagens_em_portugues_mas_oculta_headers_reais(self):
        assert redact_text("token do vonix não encontrado") == "token do vonix não encontrado"
        assert redact_text("token ausente para o cliente") == "token ausente para o cliente"
        assert redact_text("Bearer eyJhbGciOiJIUzI1NiJ9.payload.sig") == f"Bearer {REDACTED}"
        assert redact_text("Authorization: Token abcdef0123456789xyz") == f"Authorization: Token {REDACTED}"
        assert redact_text("token=segredo_super_secreto") == f"token={REDACTED}"


class TestBugR6IpboxNullSafetyDiasSemMovimento:
    def test_limpeza_ipbox_tolera_data_null_e_blocos_null_em_finais_de_semana(self):
        from src.rivex.data_processing.IPBox.limpeza_ipbox import DadosConfigFila, LimpezaIpbox

        limp = LimpezaIpbox()
        limp.construir_mapa_filas_normalizadas(["2520#01 - Cliente A"])
        cfg = DadosConfigFila(operacao="OP_A", agressividade=1.5, rota=None, operadores=())

        for payload_chamadas in (
            {"data": None},
            {"data": {"resultado": None}},
            {"data": {"resultado": {"total": None, "ATENDIDO": None, "OCUPADO": None}}},
        ):
            cli, ags = limp.transformar(
                {
                    "cliente_id": 100001,
                    "equipe": "2520#01 - Cliente A",
                    "chamadas_json": payload_chamadas,
                    "config_fila": cfg,
                    "agentes_json": {"data": None},
                },
                data_ref=date(2026, 12, 6),
            )
            assert cli.chamadas == 0
            assert cli.aceitas == 0
            assert len(ags) == 1
            assert ags[0].nome_operador == "sem agentes"
            assert ags[0].chamada_aceita == 0


class TestBugR7VenditoreCanceladaNaoAbreBanco:
    def test_pipeline_venditore_nao_abre_conexao_db_quando_conta_esta_desativada(self, monkeypatch):
        abriu_db = False

        def _fake_conexao(_cfg=None):
            nonlocal abriu_db
            abriu_db = True
            raise AssertionError("Não deveria abrir conexão com o banco quando a coleta falha")

        monkeypatch.setattr(
            "src.rivex.pipeline.pipeline_operadora.pipeline_venditore.conexao_rivex",
            _fake_conexao,
        )
        monkeypatch.setattr(
            "src.rivex.pipeline.pipeline_operadora.pipeline_venditore.coletar_dados_venditore",
            lambda **kwargs: (_ for _ in ()).throw(
                ErroAutenticacao("Falha ao autenticar na Venditore: Sua conta está desativada!")
            ),
        )

        with pytest.raises(ErroAutenticacao, match="Sua conta está desativada"):
            PipelineVenditore().executar(data=date(2026, 12, 7), persistir_raw=True)

        assert abriu_db is False


class TestBugR8VonixLoginRawDuasFasesEIgnorarNoMain:
    def test_vonix_registra_duas_fases_raw_no_login_e_classifica_motivo(self):
        cfg = ConfigVonix("https://vonix.local")
        html_erro_cred = (
            '<html><body><div class="alert">Usuário ou senha inválidos</div>'
            '<form action="/login/signin" method="post">'
            '<input type="hidden" name="authenticity_token" value="tok_1" />'
            '<input type="password" name="password" /></form></body></html>'
        )
        cfg.http_requisitions.req_get = MagicMock(
            return_value=_html_resp(LOGIN_PAGE_HTML, url="https://vonix.local/login/signin")
        )
        cfg.http_requisitions.req_post = MagicMock(
            return_value=_html_resp(html_erro_cred, url="https://vonix.local/login/signin")
        )

        with pytest.raises(ErroAutenticacao, match="credenciais_invalidas"):
            cfg.autenticar()

        assert [f["fase"] for f in cfg.raw_login_fases] == ["get_login", "post_login"]
        assert cfg.raw_login_fases[0]["token_encontrado"] is True
        assert cfg.raw_login_fases[1]["motivo"] == "credenciais_invalidas"

    def test_raw_vonix_cria_e_persiste_raw_config_e_raw_reqs(self):
        from src.rivex.database.database_raw.raw_data import raw_vonix

        fake_conn = MagicMock()
        fake_conn.cursor = MagicMock()
        fake_conn.conexao = fake_conn

        db_raw = raw_vonix(conexao_compartilhada=fake_conn)
        db_raw.enviar_raw_config(
            fase="get_login",
            raw_conteudo="<html>login</html>",
            status_code=200,
            token_encontrado=True,
            motivo="ok",
            data_coleta=date(2026, 12, 7),
        )
        db_raw.enviar_raw_req(
            cliente="fila_alpha",
            raw_conteudo="<html>ok</html>",
            status_code=200,
            data_coleta=date(2026, 12, 7),
        )

        sqls = " ".join(str(c.args[0]) for c in fake_conn.cursor.execute.call_args_list)
        assert "raw.raw_config" in sqls
        assert "raw.raw_reqs" in sqls
