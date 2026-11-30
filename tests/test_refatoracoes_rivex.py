from __future__ import annotations

from contextlib import contextmanager
from dataclasses import FrozenInstanceError
from datetime import date
from pathlib import Path
from unittest.mock import MagicMock, patch

import pytest
import requests

from src.rivex.data_processing.IPBox.limpeza_ipbox import DadosConfigFila, LimpezaIpbox
from src.rivex.domain import (
    ErroAutenticacao,
    ErroValidacaoResposta,
    ExtractorProtocol,
    ResultadoExtracao,
)
from src.rivex.environments.discadores.Callix.callix import CallixClienteCollector
from src.rivex.environments.discadores.vonix import payloads_vonix
from src.rivex.pipeline.pipeline_discador.pipeline_callix import PipelineCallix
from src.rivex.pipeline.pipeline_discador.pipeline_ipbox import PipelineIpbox
from src.rivex.pipeline.pipeline_discador.pipeline_vonix import PipelineVonix
from src.rivex.utils.beautiful_soup_utils import beautiful_soup_utils
from src.rivex.utils.requests_utils.requests import (
    HttpRequisitions,
    calcular_backoff_com_jitter,
    validar_e_extrair_html,
    validar_e_extrair_json,
    validar_resposta_http,
)


def _mock_response(
    status_code: int = 200,
    content_type: str | None = "application/json; charset=utf-8",
    body: str = '{"ok": true}',
    json_data=None,
    headers_extra: dict[str, str] | None = None,
) -> MagicMock:
    headers: dict[str, str] = {}
    if content_type is not None:
        headers["Content-Type"] = content_type
    if headers_extra:
        headers.update(headers_extra)

    resp = MagicMock(spec=requests.Response)
    resp.status_code = status_code
    resp.headers = headers
    resp.text = body
    resp.content = body.encode("utf-8")
    resp.url = "https://exemplo.local/endpoint"
    if isinstance(json_data, Exception):
        resp.json.side_effect = json_data
    elif json_data is not None:
        resp.json.return_value = json_data
    else:
        resp.json.return_value = {"ok": True}
    return resp


SAMPLE_EDIT_FILA_HTML = """
<html>
  <body>
    <select name="obj_fila_cc_operacao_id">
      <option value="1">Operacao A</option>
      <option value="2" selected>Operacao Alpha</option>
    </select>
    <select id="obj_fila_valor_overdial">
      <option value="1,5">1,5</option>
      <option value="2,75" selected>2,75</option>
    </select>
    <select id="obj_fila_canal_dialer">
      <option value="r1" selected>ROTA_SIP_01</option>
    </select>
    <div id="gridUsuarios">
      <table class="grid">
        <tr class="linha1"><td>Ana</td><td>Agente</td></tr>
        <tr class="linha2"><td>Bruno</td><td>Supervisor</td></tr>
        <tr class="linha1"><td>Carlos</td><td>Agente</td></tr>
        <tr class="linha2"><td>Ana</td><td>Agente</td></tr>
      </table>
    </div>
  </body>
</html>
"""


class TestDomainExtractorProtocol:
    def test_resultado_extracao_encapsula_dados_e_falhas(self):
        resultado = ResultadoExtracao(
            dados_brutos={"cliente_a": {"chamadas": 10}},
            falhas_extracao=["cliente_b: HTTP 401"],
        )
        assert resultado.dados_brutos == {"cliente_a": {"chamadas": 10}}
        assert resultado.falhas_extracao == ["cliente_b: HTTP 401"]
        assert resultado.teve_falha is True

        sem_falhas = ResultadoExtracao()
        assert sem_falhas.dados_brutos == {}
        assert sem_falhas.falhas_extracao == []
        assert sem_falhas.teve_falha is False

    def test_pipelines_implementam_extractor_protocol_em_runtime(self):
        assert isinstance(PipelineCallix(), ExtractorProtocol)
        assert isinstance(PipelineIpbox(), ExtractorProtocol)
        assert isinstance(PipelineVonix(url_base="https://vonix.local"), ExtractorProtocol)


class TestCamadaAntiCorrupcao:
    def test_rejeita_status_diferente_de_200(self):
        resp_500 = _mock_response(status_code=500)
        with pytest.raises(ErroValidacaoResposta, match="esperado 200"):
            validar_resposta_http(resp_500, tipo_esperado="json")

        resp_204 = _mock_response(status_code=204, body="")
        with pytest.raises(ErroValidacaoResposta, match="esperado 200"):
            validar_resposta_http(resp_204, tipo_esperado="json")

    def test_levanta_erro_autenticacao_em_401_e_403(self):
        with pytest.raises(ErroAutenticacao, match="401"):
            validar_resposta_http(_mock_response(status_code=401), tipo_esperado="json")
        with pytest.raises(ErroAutenticacao, match="403"):
            validar_resposta_http(_mock_response(status_code=403), tipo_esperado="json")

    def test_rejeita_content_type_incompativel_ou_ausente(self):
        resp_html = _mock_response(status_code=200, content_type="text/html; charset=utf-8", body="<html>erro</html>")
        with pytest.raises(ErroValidacaoResposta, match="Content-Type inválido"):
            validar_e_extrair_json(resp_html)

        resp_sem_ct = _mock_response(status_code=200, content_type=None)
        with pytest.raises(ErroValidacaoResposta, match="Content-Type inválido"):
            validar_e_extrair_json(resp_sem_ct)

        resp_json_em_html = _mock_response(status_code=200, content_type="application/json")
        with pytest.raises(ErroValidacaoResposta, match="Content-Type inválido"):
            validar_e_extrair_html(resp_json_em_html)

    def test_rejeita_payload_vazio_ou_json_invalido(self):
        resp_vazio = _mock_response(status_code=200, content_type="application/json", body="   ")
        with pytest.raises(ErroValidacaoResposta, match="Payload vazio"):
            validar_e_extrair_json(resp_vazio)

        resp_json_vazio = _mock_response(status_code=200, content_type="application/json", body="{}", json_data={})
        with pytest.raises(ErroValidacaoResposta, match="Payload JSON vazio"):
            validar_e_extrair_json(resp_json_vazio)

        resp_json_quebrado = _mock_response(
            status_code=200,
            content_type="application/json",
            body="{invalido",
            json_data=ValueError("invalid json"),
        )
        with pytest.raises(ErroValidacaoResposta, match="Payload JSON inválido"):
            validar_e_extrair_json(resp_json_quebrado)

        resp_html_vazio = _mock_response(status_code=200, content_type="text/html", body="  \n ")
        with pytest.raises(ErroValidacaoResposta, match="Payload vazio"):
            validar_e_extrair_html(resp_html_vazio)

    def test_aceita_respostas_validas_json_e_html(self):
        resp_json = _mock_response(
            status_code=200,
            content_type="application/vnd.api+json; charset=utf-8",
            body='{"data": [1]}',
            json_data={"data": [1]},
        )
        assert validar_e_extrair_json(resp_json) == {"data": [1]}

        resp_html = _mock_response(
            status_code=200,
            content_type="text/html; charset=utf-8",
            body="<html><body>ok</body></html>",
        )
        assert "ok" in validar_e_extrair_html(resp_html)


class TestIsolamentoDeFalhasNoLoad:
    def test_callix_http_401_registra_falha_e_nao_avanca_para_load(self):
        pipeline = PipelineCallix()
        mock_db_clientes = MagicMock()
        mock_db_clientes.listar_ativos_sem_token.return_value = []
        mock_db_clientes.consultar_view.return_value = [
            {
                "id": 100001,
                "cliente": "cliente_401",
                "url": "https://cliente401.callix.com.br",
                "token": "tok-revogado",
                "operadores_contratados": 5,
            },
            {
                "id": 100002,
                "cliente": "cliente_ok",
                "url": "https://clienteok.callix.com.br",
                "token": "tok-valido",
                "operadores_contratados": 8,
            },
        ]
        mock_db_callix = MagicMock()

        @contextmanager
        def _fake_conn(_settings=None):
            yield MagicMock()

        def _fake_coletar(alvo, token):
            if "cliente401" in alvo:
                raise ErroAutenticacao("Acesso negado (HTTP 401)")
            return {
                "resumo": {
                    "data": [
                        {
                            "attributes": {
                                "outgoing_count": 10,
                                "outgoing_completed_count": 6,
                                "outgoing_missed_count": 4,
                                "outgoing_missed_agents_count": 1,
                            }
                        }
                    ]
                },
                "operadores": {"data": [], "included": []},
            }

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
            mock_col_cls.return_value.coletar_cliente.side_effect = _fake_coletar
            resumo = pipeline.executar(data=date(2026, 11, 27))

        assert resumo.total == 2
        assert resumo.persistidos == 1
        assert len(resumo.falhas) == 1
        assert "cliente_401" in resumo.falhas[0]
        assert mock_db_callix.db_callix.call_count == 1
        cliente_persistido = mock_db_callix.db_callix.call_args.args[0]
        assert cliente_persistido.cliente == "cliente_ok"

    def test_ipbox_falha_get_ta1_registra_falha_e_nao_avanca_para_load(self):
        pipeline = PipelineIpbox()
        mock_auth = MagicMock()
        mock_auth.coletar_ids_filas.return_value = (
            "<html>filas</html>",
            [
                {"id_fila": "1", "nome_fila": "EquipeFalha"},
                {"id_fila": "2", "nome_fila": "EquipeOk"},
            ],
        )

        mock_html = MagicMock()
        mock_html.coletar_usuarios.return_value = "<html>usuarios</html>"
        mock_html.coletar_edit_fila.return_value = SAMPLE_EDIT_FILA_HTML

        mock_api = MagicMock()
        mock_api.coletar_filas.return_value = {"data": []}
        mock_api.coletar_agentes.return_value = {"data": []}

        def _fake_ta1(operacao):
            if _fake_ta1.chamadas == 0:
                _fake_ta1.chamadas += 1
                raise ErroValidacaoResposta("Status HTTP inválido: esperado 200, recebido 500")
            return {
                "data": {
                    "resultado": {
                        "total": {"qtd": 50},
                        "ATENDIDO": {"qtd": 30},
                        "OCUPADO": {"qtd": 10},
                        "SEM_RESPOSTA": {"qtd": 5},
                        "DESCONHECIDO": {"qtd": 2},
                        "CONGESTIONADO": {"qtd": 3},
                    }
                }
            }

        _fake_ta1.chamadas = 0
        mock_api.coletar_chamadas.side_effect = _fake_ta1

        mock_db_clientes = MagicMock()
        mock_db_clientes.garantir_id_cliente.return_value = 12345
        mock_db_ipbox = MagicMock()

        @contextmanager
        def _fake_conn(_settings=None):
            yield MagicMock()

        with (
            patch(
                "src.rivex.pipeline.pipeline_discador.pipeline_ipbox.IpboxAuthClient",
                return_value=mock_auth,
            ),
            patch(
                "src.rivex.pipeline.pipeline_discador.pipeline_ipbox.ColetaHtmlIpbox",
                return_value=mock_html,
            ),
            patch(
                "src.rivex.pipeline.pipeline_discador.pipeline_ipbox.ColetaApiIpbox",
                return_value=mock_api,
            ),
            patch("src.rivex.pipeline.pipeline_discador.pipeline_ipbox.conexao_rivex", _fake_conn),
            patch(
                "src.rivex.pipeline.pipeline_discador.pipeline_ipbox.DatabaseClientesIpbox",
                return_value=mock_db_clientes,
            ),
            patch(
                "src.rivex.pipeline.pipeline_discador.pipeline_ipbox.DatabaseIpbox",
                return_value=mock_db_ipbox,
            ),
            patch(
                "src.rivex.pipeline.pipeline_discador.pipeline_ipbox.parsear_html",
                wraps=beautiful_soup_utils.parsear_html,
            ) as spy_parsear,
        ):
            resumo = pipeline.executar(data=date(2026, 11, 27), persistir_raw=False)

        assert resumo.total == 2
        assert resumo.persistidos == 1
        assert len(resumo.falhas) == 1
        assert "EquipeFalha" in resumo.falhas[0]
        assert "getTA1" in resumo.falhas[0]
        assert mock_db_ipbox.db_ipbox.call_count == 1
        cliente_persistido = mock_db_ipbox.db_ipbox.call_args.args[0]
        assert cliente_persistido.cliente == "EquipeOk"
        # BeautifulSoup instanciado exatamente 1 vez por fila (2 filas = 2 parses)
        assert spy_parsear.call_count == 2


class TestLimpezaIpboxDadosConfigFila:
    def test_extrair_config_fila_retorna_value_object_imutavel_com_unico_parse(self):
        limpeza = LimpezaIpbox()
        with patch(
            "src.rivex.data_processing.IPBox.limpeza_ipbox.parsear_html",
            wraps=beautiful_soup_utils.parsear_html,
        ) as spy_parsear:
            config = limpeza.extrair_config_fila(SAMPLE_EDIT_FILA_HTML, fallback_operacao="Fallback")

        assert spy_parsear.call_count == 1
        assert isinstance(config, DadosConfigFila)
        assert config.operacao == "Operacao Alpha"
        assert config.agressividade == 2.75
        assert config.rota == "ROTA_SIP_01"
        assert config.operadores == ("Ana", "Carlos")

        with pytest.raises(FrozenInstanceError):
            config.operacao = "Outro"  # type: ignore[misc]

    def test_empacotar_cliente_instancia_soup_uma_unica_vez(self):
        limpeza = LimpezaIpbox()
        with patch(
            "src.rivex.data_processing.IPBox.limpeza_ipbox.parsear_html",
            wraps=beautiful_soup_utils.parsear_html,
        ) as spy_parsear:
            reg = limpeza.empacotar_cliente(
                cliente_id=55555,
                equipe="EquipeAlpha",
                data_ref=date(2026, 11, 27),
                chamadas_json={"data": {"resultado": {"total": {"qtd": 10}, "ATENDIDO": {"qtd": 5}}}},
                edit_fila_html=SAMPLE_EDIT_FILA_HTML,
            )

        assert spy_parsear.call_count == 1
        assert reg.agressividade == 2.75
        assert reg.operadores_contratados == 2
        assert reg.rota_cliente == "ROTA_SIP_01"


class TestHttpRequisitionsBackoffJitter:
    def test_calcular_backoff_exponencial_com_jitter_e_retry_after(self):
        with patch("src.rivex.utils.requests_utils.requests.random.uniform", return_value=0.4):
            assert calcular_backoff_com_jitter(0, backoff_base=2.0, backoff_max=60.0, jitter_max=1.0) == pytest.approx(2.4)
            assert calcular_backoff_com_jitter(1, backoff_base=2.0, backoff_max=60.0, jitter_max=1.0) == pytest.approx(4.4)
            assert calcular_backoff_com_jitter(2, backoff_base=2.0, backoff_max=60.0, jitter_max=1.0) == pytest.approx(8.4)
            assert calcular_backoff_com_jitter(10, backoff_base=2.0, backoff_max=30.0, jitter_max=1.0) == pytest.approx(30.4)
            assert calcular_backoff_com_jitter(
                0, backoff_base=2.0, backoff_max=60.0, jitter_max=1.0, retry_after="45"
            ) == pytest.approx(45.4)

    def test_http_requisitions_retenta_429_e_503_com_backoff_e_jitter(self):
        session = MagicMock(spec=requests.Session)
        session.request.side_effect = [
            _mock_response(status_code=429, headers_extra={"Retry-After": "3"}),
            _mock_response(status_code=503),
            _mock_response(status_code=200),
        ]
        http = HttpRequisitions(
            session=session,
            servico="callix",
            timeout=10,
            max_retries=3,
            backoff_base=1.0,
            backoff_max=30.0,
            jitter_max=0.5,
        )
        with (
            patch("src.rivex.utils.requests_utils.requests.random.uniform", side_effect=[0.25, 0.35]),
            patch("src.rivex.utils.requests_utils.requests.time.sleep") as mock_sleep,
        ):
            resp = http.req_get("https://api.callix.com.br/test")

        assert resp.status_code == 200
        assert session.request.call_count == 3
        assert [c.args[0] for c in mock_sleep.call_args_list] == [pytest.approx(3.25), pytest.approx(2.35)]

    def test_callix_configura_http_requisitions_com_backoff_e_jitter(self):
        coletor = CallixClienteCollector(data="2026-11-27", retry_429_wait=60.0, retry_429_max=5)
        assert coletor.hr.max_retries == 5
        assert coletor.hr.backoff_base > 0
        assert coletor.hr.backoff_max == 60.0
        assert coletor.hr.jitter_max > 0


class TestVonixCredenciaisELimpezaDiretorios:
    def test_payloads_vonix_nao_instancia_credenciais_no_modulo_e_le_env_dinamicamente(self, monkeypatch):
        assert not hasattr(payloads_vonix, "load_vonix")

        monkeypatch.setenv("LOGIN_VONIX", "user_dinamico_1")
        monkeypatch.setenv("SENHA_VONIX", "senha_dinamica_1")
        payload_1 = payloads_vonix.payload_de_login("csrf-1")
        assert payload_1["username"] == "user_dinamico_1"
        assert payload_1["password"] == "senha_dinamica_1"

        monkeypatch.setenv("LOGIN_VONIX", "user_dinamico_2")
        monkeypatch.setenv("SENHA_VONIX", "senha_dinamica_2")
        payload_2 = payloads_vonix.payload_de_login("csrf-2")
        assert payload_2["username"] == "user_dinamico_2"
        assert payload_2["password"] == "senha_dinamica_2"

    def test_diretorios_vazios_e_pastas_legadas_de_log_foram_removidos(self):
        raiz = Path(__file__).resolve().parents[1]
        removidos = [
            "Log",
            "logs",
            "src/rivex/pipeline/pipeline_discador/Log",
            "src/rivex/environments/operadoras",
            "src/rivex/pipeline/pipeline_operadora",
            "src/rivex/utils/database_utils",
            "src/rivex/utils/environments_utils",
            "src/rivex/utils/logging_config/request_log",
            "src/rivex/utils/utils_system",
            "tests/e2e",
        ]
        for rel in removidos:
            assert not (raiz / rel).exists(), f"Diretório legado/vazio ainda existe: {rel}"
