from __future__ import annotations

import argparse
from datetime import date
from decimal import Decimal
import logging
from pathlib import Path
from unittest.mock import MagicMock, patch

import pytest
from pydantic import ValidationError

from src.rivex.config.settings import (
    CredenciaisCallix,
    CredenciaisPentagono,
    DatabaseSettings,
    Settings,
    carregar_settings,
)
from src.rivex.data_processing.Callix.limpeza_callix import LimpezaCallix
from src.rivex.data_processing.IPBox.limpeza_ipbox import LimpezaIpbox
from src.rivex.data_processing.Vonix.limpeza_vonix import LimpezaVonix
from src.rivex.database.database_administrativo import database_equipe_tech
from src.rivex.database.database_operadora.database_venditore import DatabaseVenditore
from src.rivex.database.database_vonix.database_vonix import DatabaseVonix
from src.rivex.domain.exceptions import ErroAutenticacao, ErroValidacaoResposta
from src.rivex.domain.registros import ClienteRegistro, OperadorRegistro, ResumoExecucao
from src.rivex.environments.administrativo.trello import (
    CredenciaisTrello,
    coletar_cards_board_trello,
)
from src.rivex.environments.discadores.Callix.callix import GerarUrlCallix
from src.rivex.environments.discadores.Callix.token_manager import GerenciadorTokensCallix
from src.rivex.environments.discadores.IPBox.colect_ipbox import IpboxAuthClient
from src.rivex.environments.discadores.vonix.fluxo_coleta import ConfigVonix
from src.rivex.environments.operadoras.sip6.sip6_scrap import (
    FiltroRelatorioSip6,
    coletar_dados_sip6,
    coletar_relatorio_sip6,
)
from src.rivex.pipeline.pipeline_discador.pipeline_callix import PipelineCallix
from src.rivex.pipeline.pipeline_discador.pipeline_vonix import PipelineVonix
from src.rivex.utils.infra_utils.parsers import (
    parse_decimal_ptbr,
    parse_float_seguro,
    parse_int_seguro,
)
from src.rivex.utils.logging_config.logging_config import LoggingConfig, get_service_logger
from src.rivex.utils.logging_config.redaction import REDACTED, redact_text, redact_url
from src.rivex.utils.requests_utils.requests import calcular_backoff_com_jitter


class _FakeResponse:
    def __init__(
        self,
        status_code: int = 200,
        text: str = "",
        json_data=None,
        headers: dict | None = None,
        url: str = "https://exemplo.test",
    ):
        self.status_code = status_code
        self.text = text
        self.content = text.encode("utf-8")
        self._json_data = json_data
        self.headers = headers or {"Content-Type": "text/html; charset=utf-8"}
        self.url = url

    def json(self):
        return self._json_data


class TestParsersBugs:
    def test_parse_float_e_int_nao_multiplicam_decimal_com_zero_inicial(self):
        assert parse_float_seguro("0.125") == pytest.approx(0.125)
        assert parse_float_seguro("0.500") == pytest.approx(0.5)
        assert parse_int_seguro("0.500") == 0

    def test_parse_decimal_ptbr_tolera_vazios_moeda_e_invalidos(self):
        assert parse_decimal_ptbr("-") == Decimal("0.00")
        assert parse_decimal_ptbr("--") == Decimal("0.00")
        assert parse_decimal_ptbr("N/A") == Decimal("0.00")
        assert parse_decimal_ptbr("R$ 10,50") == Decimal("10.50")
        assert parse_decimal_ptbr("invalido", default=Decimal("1.23")) == Decimal("1.23")

    def test_parse_int_seguro_tolera_porcentagem_com_espaco_e_multiplas_virgulas(self):
        assert parse_int_seguro("5.50 % 952") == 952
        assert parse_int_seguro("1,234,567") == 1234567


class TestSettingsBugs:
    def test_credenciais_callix_nao_sobrescreve_env_do_processo(self, monkeypatch):
        monkeypatch.setenv("TOKEN_CALLIX", "token-override-processo")
        monkeypatch.setenv("HOST_DB", "db-staging.internal")
        creds = CredenciaisCallix()
        assert creds.token == "token-override-processo"
        assert creds.url_geral
        import os

        assert os.environ["HOST_DB"] == "db-staging.internal"

    def test_carregar_settings_tolera_variaveis_numericas_com_espacos(self, monkeypatch):
        monkeypatch.setenv("PORT_DB", "   ")
        monkeypatch.setenv("MAX_FALHAS_PIPELINE", "   ")
        monkeypatch.setenv("HOST_DB", "localhost")
        monkeypatch.setenv("DATABASE_CONTECH", "rivex")
        monkeypatch.setenv("USER_DB", "postgres")
        monkeypatch.setenv("SENHA_DB", "segredo")
        settings = carregar_settings()
        assert settings.db is not None
        assert settings.db.port == 5432
        assert settings.max_falhas_pipeline == 0


class TestRedactionAndLoggingBugs:
    def test_redact_url_oculta_parametro_key_trello(self):
        url = "https://api.trello.com/1/boards/1/lists?key=MY_TRELLO_KEY&token=MY_TRELLO_TOK"
        sanitized = redact_url(url)
        assert "MY_TRELLO_KEY" not in sanitized
        assert "MY_TRELLO_TOK" not in sanitized

    def test_redact_text_oculta_segredos_com_aspas_e_json(self):
        texto_json = '{"token": "secret123", "password": "pw_value"}'
        texto_kv = "token='secret123' password=\"pw_value\""
        res_json = redact_text(texto_json)
        res_kv = redact_text(texto_kv)
        assert "secret123" not in res_json
        assert "pw_value" not in res_json
        assert "secret123" not in res_kv
        assert "pw_value" not in res_kv

    def test_log_erro_redige_traceback_e_loga_excecao_fora_de_except(self, tmp_path):
        logger = get_service_logger(
            "system",
            "audit_test_redaction",
            base_dir=tmp_path,
            mirror_errors=False,
        )
        wrapper = LoggingConfig.__new__(LoggingConfig)
        wrapper.categoria = "system"
        wrapper.servico = "audit_test_redaction"
        wrapper.log = logger

        erro = RuntimeError("Falha ao conectar em https://user:supersecret@db.host/?token=tok999")
        wrapper.log_erro("Falha de conexao", erro=erro)

        for handler in logger.handlers:
            handler.flush()

        log_files = list(tmp_path.rglob("*.log"))
        assert log_files
        conteudo = log_files[0].read_text(encoding="utf-8")
        assert "supersecret" not in conteudo
        assert "tok999" not in conteudo
        assert "NoneType: None" not in conteudo
        assert REDACTED in conteudo


class TestHttpAndTrelloBugs:
    def test_calcular_backoff_limita_retry_after_infinito_e_excessivo(self):
        espera_inf = calcular_backoff_com_jitter(
            tentativa=0, backoff_base=1.0, backoff_max=60.0, jitter_max=0.0, retry_after="inf"
        )
        espera_dia = calcular_backoff_com_jitter(
            tentativa=0, backoff_base=1.0, backoff_max=60.0, jitter_max=0.0, retry_after="86400"
        )
        assert espera_inf <= 60.0
        assert espera_dia <= 60.0

    def test_trello_aceita_lista_vazia_de_cards(self):
        fake_http = MagicMock()
        fake_http.req_get.return_value = _FakeResponse(
            status_code=200,
            text="[]",
            json_data=[],
            headers={"Content-Type": "application/json"},
        )
        creds = CredenciaisTrello(api_key="k", token="t", board_id="b1")
        cards = coletar_cards_board_trello(fake_http, creds)
        assert cards == []


class TestSip6OperadorasBugs:
    def test_coletar_dados_sip6_pentagono_usa_credenciais_pentagono(self, monkeypatch):
        monkeypatch.setenv("URL_VENDITORE", "https://venditore.invalid")
        monkeypatch.setenv("LOGIN_VENDITORE", "u_vend")
        monkeypatch.setenv("SENHA_VENDITORE", "s_vend")
        monkeypatch.setenv("URL_PENTAGONO", "https://pentagono.valid")
        monkeypatch.setenv("LOGIN_PENTAGONO", "u_pent")
        monkeypatch.setenv("SENHA_PENTAGONO", "s_pent")

        cred_recebida = {}

        def fake_auth(http_client, creds, extract_log=None, operadora="venditore"):
            cred_recebida["creds"] = creds

        def fake_relatorio(http_client, credenciais, filtro_relatorio, extract_log=None, operadora="venditore"):
            return [], True

        with patch("src.rivex.environments.operadoras.sip6.sip6_scrap.autenticar_sip6", side_effect=fake_auth), \
             patch("src.rivex.environments.operadoras.sip6.sip6_scrap.coletar_relatorio_sip6", side_effect=fake_relatorio), \
             patch("src.rivex.environments.operadoras.sip6.sip6_scrap.encerrar_sessao_sip6"):
            coletar_dados_sip6(data_ref=date(2026, 3, 1), persistir_raw=False, operadora="pentagono")

        assert isinstance(cred_recebida["creds"], CredenciaisPentagono)
        assert cred_recebida["creds"].url_base == "https://pentagono.valid"

    def test_coletar_dados_sip6_usa_data_do_filtro_quando_data_ref_omitida(self):
        alvo = date(2026, 3, 1)
        filtro = FiltroRelatorioSip6(data_inicio=alvo)
        raw_chamado = {}

        def fake_raw(paginas_html, data_coleta, **kwargs):
            raw_chamado["data_coleta"] = data_coleta
            return ["entity-1"]

        with patch("src.rivex.environments.operadoras.sip6.sip6_scrap.autenticar_sip6"), \
             patch(
                 "src.rivex.environments.operadoras.sip6.sip6_scrap.coletar_relatorio_sip6",
                 return_value=([{"pagina": 1, "html": "<table id='tblMain'></table>"}], False),
             ), \
             patch("src.rivex.environments.operadoras.sip6.sip6_scrap.encerrar_sessao_sip6"), \
             patch("src.rivex.environments.operadoras.sip6.sip6_scrap.enviar_sip6_raw", side_effect=fake_raw):
            res = coletar_dados_sip6(
                filtro_relatorio=filtro,
                persistir_raw=True,
                credenciais=CredenciaisPentagono(url_base="https://p.test", usuario="u", senha="s"),
                operadora="pentagono",
            )

        assert res.data_referencia == alvo
        assert raw_chamado["data_coleta"] == alvo

    def test_coletar_relatorio_sip6_nao_marca_sem_registros_quando_pagina_1_teve_dados(self):
        creds = CredenciaisPentagono(url_base="https://p.test", usuario="u", senha="s")
        filtro = FiltroRelatorioSip6(data_inicio=date(2026, 3, 1))
        respostas = [
            ('<table id="tblMain"><tr><td>ok</td></tr></table><ul><li class="page_jump" data-page="2">2</li></ul>', "ok", ""),
            ("<div>Nenhum registro encontrado</div>", "sem_registros", "vazio"),
        ]
        with patch(
            "src.rivex.environments.operadoras.sip6.sip6_scrap._requisitar_pagina",
            side_effect=respostas,
        ):
            paginas, sem_registros = coletar_relatorio_sip6(
                http_client=MagicMock(),
                credenciais=creds,
                filtro_relatorio=filtro,
                pausa_entre_paginas=0.0,
                operadora="pentagono",
            )
        assert len(paginas) == 2
        assert sem_registros is False

    def test_coletar_dados_sip6_nao_chama_logout_quando_autenticacao_falha(self):
        creds = CredenciaisPentagono(url_base="https://p.test", usuario="u", senha="s")
        with patch(
            "src.rivex.environments.operadoras.sip6.sip6_scrap.autenticar_sip6",
            side_effect=ErroAutenticacao("falha"),
        ), patch("src.rivex.environments.operadoras.sip6.sip6_scrap.encerrar_sessao_sip6") as mock_logout:
            with pytest.raises(ErroAutenticacao):
                coletar_dados_sip6(
                    data_ref=date(2026, 3, 1),
                    persistir_raw=False,
                    credenciais=creds,
                    operadora="pentagono",
                )
        mock_logout.assert_not_called()

    def test_database_venditore_trata_operadora_none_no_dict(self):
        fake_conn = MagicMock()
        fake_conn.cursor = MagicMock()
        fake_conn.conexao = MagicMock()
        db = DatabaseVenditore(conexao_compartilhada=fake_conn, operadora="pentagono")
        db.salvar_registros(
            [
                {
                    "operadora": None,
                    "tech": 1001,
                    "linha_ip": "1001",
                    "data": date(2026, 3, 1),
                    "chamadas_tarifadas": 1,
                    "minutagem": Decimal("1.00"),
                    "tempo_total_segundos": 60,
                    "custo": Decimal("1.00"),
                    "fixo_nacional": 1,
                    "movel_nacional": 0,
                    "total_ddi": 0,
                }
            ]
        )
        payloads = fake_conn.cursor.executemany.call_args[0][1]
        assert payloads[0]["operadora"] == "pentagono"


class TestVonixBugs:
    def test_limpeza_vonix_nao_vaza_operadores_quando_nome_fila_vazio(self):
        agents_html = """
        <table class="grid">
          <tr><td>1</td><td>Alice</td><td>M1</td><td>Logado</td><td>Fila B</td></tr>
          <tr><td>2</td><td>Bob</td><td>M2</td><td>Logado</td><td>Fila C</td></tr>
        </table>
        """
        limpeza = LimpezaVonix()
        cliente, ops = limpeza.gerar_silver_cliente(
            equipe="fila_a",
            queue_edit_conteudo="<html><body></body></html>",
            calls_conteudo={},
            agents_conteudo=agents_html,
            cliente_id=100001,
            data_ref=date(2026, 3, 1),
        )
        assert ops == []
        assert cliente.operadores_contratados == 0

    def test_limpeza_vonix_detecta_csv_com_agente_na_primeira_coluna_ou_aspas(self):
        limpeza = LimpezaVonix()
        csv_primeira_col = "Agente;Data;Status\nMaria (1);01/03/2026;Completada\n"
        csv_aspas = 'Data;"Agente";Status\n01/03/2026;Joao (2);Completada\n'
        assert limpeza.extrair_chamadas_operadores(csv_primeira_col) == [
            {"nome_agente": "Maria", "chamadas_agente": 1}
        ]
        assert limpeza.extrair_chamadas_operadores(csv_aspas) == [
            {"nome_agente": "Joao", "chamadas_agente": 1}
        ]

    def test_limpeza_vonix_ignora_operador_ativo_com_nome_vazio(self):
        queue_html = '<input id="queue_name" value="Fila Alpha" />'
        agents_html = """
        <table class="grid">
          <tr><td>1</td><td>   </td><td>MAT-01</td><td>Logado</td><td>Fila Alpha</td></tr>
          <tr><td>2</td><td>Maria</td><td>MAT-02</td><td>Logado</td><td>Fila Alpha</td></tr>
        </table>
        """
        limpeza = LimpezaVonix()
        _, ops = limpeza.gerar_silver_cliente(
            equipe="fila_a",
            queue_edit_conteudo=queue_html,
            calls_conteudo={},
            agents_conteudo=agents_html,
            cliente_id=100001,
            data_ref=date(2026, 3, 1),
        )
        assert [o.nome_operador for o in ops] == ["Maria"]

    def test_database_vonix_nao_colide_matricula_quando_operador_id_ausente(self):
        fake_conn = MagicMock()
        fake_conn.cursor = MagicMock()
        fake_conn.conexao = MagicMock()
        db = DatabaseVonix(conexao_compartilhada=fake_conn)
        cliente = ClienteRegistro(
            id=100001,
            discador="Vonix",
            cliente="fila_a",
            data=date(2026, 3, 1),
            chamadas=10,
            aceitas=5,
            recusadas=3,
            abandonadas=2,
            agressividade=1.0,
        )
        op1 = OperadorRegistro(
            id=100001,
            discador="Vonix",
            cliente="Fila A",
            data=date(2026, 3, 1),
            nome_operador="Alice",
            chamada_aceita=0,
            operador_id=None,
        )
        op2 = OperadorRegistro(
            id=100001,
            discador="Vonix",
            cliente="Fila A",
            data=date(2026, 3, 1),
            nome_operador="Bob",
            chamada_aceita=0,
            operador_id=None,
        )
        db.db_vonix(cliente, [op1, op2])
        agentes_enviados = fake_conn.cursor.executemany.call_args[0][1]
        matriculas = [a["matricula"] for a in agentes_enviados]
        assert len(set(matriculas)) == 2

    def test_fluxo_coleta_vonix_reseta_autenticado_em_sessao_expirada(self):
        cfg = ConfigVonix("https://vonix.test")
        cfg._autenticado = True
        cfg.http_requisitions = MagicMock()
        cfg.http_requisitions.req_get.return_value = _FakeResponse(
            status_code=200,
            text='<form action="/login/signin"><input name="password" type="password"></form>',
            url="https://vonix.test/login/signin",
        )
        with pytest.raises(ErroAutenticacao):
            cfg.fluxo_fila()
        assert cfg._autenticado is False

    def test_pipeline_vonix_carregar_raw_repassa_db_settings(self):
        db_cfg = DatabaseSettings(host="h", port=5432, database="d", user="u", password="p")
        pipe = PipelineVonix(url_base="https://vonix.test", settings=Settings(db=db_cfg))
        with patch("src.rivex.pipeline.pipeline_discador.pipeline_vonix.raw_vonix") as mock_raw:
            mock_raw.return_value.__enter__.return_value = MagicMock()
            pipe.carregar_raw("eq1", {"queue_edit": "h", "calls": "c", "agents": "a"})
        mock_raw.assert_called_once_with(db_settings=db_cfg)


class TestIpboxAndCallixBugs:
    def test_ipbox_autenticar_rejeita_http_500_e_req_html_reseta_autenticado(self):
        client = IpboxAuthClient("https://ipbox.test", "u", "s", "tok")
        client.http = MagicMock()
        client.http.req_post.return_value = _FakeResponse(
            status_code=500, text="Internal Server Error", url="https://ipbox.test/contech/autenticacao.php"
        )
        with pytest.raises((ErroAutenticacao, ErroValidacaoResposta)):
            client.autenticar()
        assert client._autenticado is False

        client._autenticado = True
        client.http.req_get.return_value = _FakeResponse(
            status_code=200, text="<html>login</html>", url="https://ipbox.test/contech/autenticacao.php"
        )
        with pytest.raises(ErroAutenticacao):
            client.req_html("https://ipbox.test/contech/listFila.php")
        assert client._autenticado is False

    def test_limpeza_ipbox_filtra_disponivel_com_acento(self):
        limpeza = LimpezaIpbox()
        assert limpeza.filtrar_filas_ativas([{"id_fila": "1", "nome_fila": "Disponível"}]) == []

    def test_limpeza_callix_preserva_user_id_zero_e_strip_antes_removesuffix(self):
        limpeza = LimpezaCallix()
        ops = limpeza.limpar_operadores(
            {
                "data": [{"relationships": {"user": {"data": {"id": 0}}}, "attributes": {"campaign_calls": 5}}],
                "included": [{"id": 0, "type": "users", "attributes": {"name": "Admin"}}],
            }
        )
        assert ops == [{"operador_id": "0", "nome_operador": "Admin", "chamada_aceita": 5}]

        cli, _ = limpeza.empacotar_cliente(
            cliente_id=10001,
            equipe="alphacontech ",
            data_ref=date(2026, 3, 1),
            dados_brutos={"resumo": {}, "operadores": {}},
        )
        assert cli.cliente == "alpha"

    def test_callix_url_base_cliente_aceita_esquema_maiusculo(self):
        assert GerarUrlCallix.url_base_cliente("HTTPS://foo.callix.com.br") == "https://foo.callix.com.br"

    def test_token_manager_respeita_retorno_false_do_validador(self):
        fake_catalogo = MagicMock()
        fake_catalogo.obter_cliente_por_equipe.return_value = {"cliente": "eq1", "url": "https://eq1.callix.com.br"}
        fake_catalogo.consultar_view.return_value = [
            {"cliente": "eq1", "url": "https://eq1.callix.com.br", "token": "tok"}
        ]
        mgr = GerenciadorTokensCallix(validador_token=lambda u, t: False)

        with patch("src.rivex.environments.discadores.Callix.token_manager.conexao_rivex") as mock_conn, \
             patch(
                 "src.rivex.environments.discadores.Callix.token_manager.DatabaseClientesCallix",
                 return_value=fake_catalogo,
             ):
            mock_conn.return_value.__enter__.return_value = MagicMock()
            with pytest.raises(ErroAutenticacao):
                mgr.cadastrar_token("eq1", "tok", validar=True)
            fake_catalogo.atualizar_token_cliente.assert_not_called()

            auditoria = mgr.auditar_tokens_ativos()
            assert len(auditoria["validos"]) == 0
            assert len(auditoria["invalidos"]) == 1

    def test_pipeline_callix_nao_reutiliza_data_anterior_em_execucao_sem_data(self):
        pipe = PipelineCallix(settings=Settings())
        datas_chamadas = []

        def fake_extrair(data):
            pipe.data_selecionada = data
            datas_chamadas.append(data)
            return MagicMock(dados_brutos={"clientes_ativos": [], "resultados": []}, falhas_extracao=[])

        with patch.object(pipe, "extrair", side_effect=fake_extrair), \
             patch("src.rivex.pipeline.pipeline_discador.pipeline_callix.conexao_rivex") as mock_conn, \
             patch("src.rivex.pipeline.pipeline_discador.pipeline_callix.DatabaseCallix"):
            mock_conn.return_value.__enter__.return_value = MagicMock()
            pipe.executar(data=date(2026, 1, 10))
            pipe.executar()

        assert datas_chamadas[0] == date(2026, 1, 10)
        assert datas_chamadas[1] != date(2026, 1, 10)


class TestMainDomainAndScriptsBugs:
    def test_main_considera_erro_fatal_como_falha_e_retorna_exit_1(self, monkeypatch):
        import main as rivex_main

        class FakePipeline:
            nome = "callix"

            def __init__(self, settings=None):
                pass

            def executar(self, data=None):
                return ResumoExecucao(pipeline="callix", data=data, total=0, persistidos=0, erro_fatal="boom")

        monkeypatch.setattr(rivex_main, "PIPELINES", {"callix": FakePipeline})
        monkeypatch.setattr(rivex_main, "carregar_settings", lambda _: Settings())
        monkeypatch.setattr("sys.argv", ["main.py", "--pipeline", "callix", "--data", "2026-03-01"])
        assert rivex_main.main() == 1

    def test_cliente_registro_lucro_invalido_levanta_validation_error(self):
        with pytest.raises(ValidationError):
            ClienteRegistro(
                id=10001,
                discador="Callix",
                cliente="eq1",
                data=date(2026, 3, 1),
                chamadas=1,
                aceitas=1,
                recusadas=0,
                abandonadas=0,
                agressividade=1.0,
                lucro_empresa="123,45",
            )

    def test_manage_callix_tokens_flag_token_vazio_nao_cai_no_prompt(self):
        import scripts.manage_callix_tokens as mct

        args = argparse.Namespace(token="", stdin=False, equipe="eq1")
        with patch("getpass.getpass", side_effect=AssertionError("Nao deveria chamar getpass")):
            assert mct._ler_token(args) == ""

    def test_sql_views_diferenciam_operadora_e_filtram_sem_agente_singular(self):
        sql_script = Path("scripts/vincular_equipe_tech.sql").read_text(encoding="utf-8")
        assert "'Venditore'::text AS nome_operadora" not in sql_script
        assert "'sem agente'" in sql_script
        assert "o.operadora" in sql_script
        assert "vw_resumo_agentes" in database_equipe_tech.QUERY_VIEW_RESUMO_AGENTES if hasattr(database_equipe_tech, "QUERY_VIEW_RESUMO_AGENTES") else False
        assert "nome_operadora" in database_equipe_tech.QUERY_VIEW_RESUMO_OPERADORA
        assert "custo_pa" in database_equipe_tech.QUERY_VIEW_RESUMO_OPERADORA
