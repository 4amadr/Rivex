from __future__ import annotations

import logging
from datetime import date, datetime
from decimal import Decimal
from unittest.mock import MagicMock

import pytest
import requests

from src.rivex.data_processing.voros import VorosCleaning
from src.rivex.domain.exceptions import ErroConfiguracao, ErroValidacaoResposta
from src.rivex.environments.operadoras.voros.voros import (
    DEFAULT_URL_VOROS,
    ResultadoColetaVoros,
    SessaoVorosExpirada,
    VorosSessionClient,
)
from src.rivex.utils.voros_utils import (
    extrair_linhas_voip,
    extrair_resumo_conta_detalhada,
    headers_voros,
    limpar_token,
    mascarar_token,
    montar_url_voros,
    payload_conta_detalhada,
    payload_resumo_mensal,
)

HTML_INDEX_VIVA = """
<html>
<head><title>Voros Telecom</title></head>
<body>
  <table>
    <thead>
      <tr>
        <th>Num. Taho</th>
        <th>Num. Virtual</th>
        <th>Saldo total</th>
        <th>Status</th>
      </tr>
    </thead>
    <tbody>
      <tr>
        <td>1001</td>
        <td>1130001001</td>
        <td>R$ 150,00</td>
        <td>Ativo</td>
      </tr>
      <tr>
        <td>1002</td>
        <td>1130001002</td>
        <td>R$ 75,50</td>
        <td>Ativo</td>
      </tr>
    </tbody>
  </table>
</body>
</html>
"""

HTML_INDEX_EXPIRADA_TAHO = """
<html>
<head><title>TAHO :: Telefonia via Internet</title></head>
<body>
  <p>Notícias - Visualizar , ! Aguarde... Finalizar</p>
  <table>
    <thead>
      <tr>
        <th>Num. Taho</th>
        <th>Num. Virtual</th>
        <th>Saldo total</th>
        <th>Status</th>
      </tr>
    </thead>
    <tbody></tbody>
  </table>
</body>
</html>
"""

HTML_DETALHADA_OK = """
<html>
<head><title>Voros Telecom - Conta Detalhada</title></head>
<body>
  <table>
    <thead>
      <tr><th>Data</th><th>Destino</th><th>Duração</th><th>Valor</th></tr>
    </thead>
    <tbody>
      <tr><td>10/12/2026</td><td>11999990000</td><td>02:30</td><td>R$ 0,45</td></tr>
    </tbody>
  </table>
</body>
</html>
"""

HTML_RESUMO_OK = """
<html>
<head><title>Voros Telecom - Resumo</title></head>
<body>
  <table>
    <thead>
      <tr><th>Mês</th><th>Chamadas</th><th>Total</th></tr>
    </thead>
    <tbody>
      <tr><td>12/2026</td><td>42</td><td>R$ 19,80</td></tr>
    </tbody>
  </table>
</body>
</html>
"""


def _mock_response(
    *,
    status_code: int = 200,
    url: str = f"{DEFAULT_URL_VOROS}/index.php",
    text: str = HTML_INDEX_VIVA,
    cookies: dict[str, str] | None = None,
    history: list[MagicMock] | None = None,
) -> MagicMock:
    resp = MagicMock(spec=requests.Response)
    resp.status_code = status_code
    resp.url = url
    resp.text = text
    jar = requests.cookies.RequestsCookieJar()
    for k, v in (cookies or {}).items():
        jar.set(k, v)
    resp.cookies = jar
    resp.history = history or []
    return resp


def test_mascarar_e_limpar_token():
    assert limpar_token('  "g2093idl0vrn3bq05oacclmle4"  ') == "g2093idl0vrn3bq05oacclmle4"
    assert mascarar_token("g2093idl0vrn3bq05oacclmle4") == "g209...mle4"
    assert mascarar_token("curto") == "****"


def test_headers_e_payloads_em_utils():
    headers = headers_voros()
    assert "User-Agent" in headers

    payload_det = payload_conta_detalhada(
        num_voip=["1001", "1002"],
        data_inicio="01/12/2026",
        data_fim="10/12/2026",
    )
    assert payload_det == {
        "tipo_ligacao": "",
        "nac_int": "",
        "di": "01/12/2026",
        "df": "10/12/2026",
        "consultar": "Consultar",
        "num_voip[]": ["1001", "1002"],
    }

    payload_res = payload_resumo_mensal(referencia=datetime(2026, 5, 10))
    assert payload_res == {
        "mes": "May",
        "IYear": "2026",
        "consultar": "Consultar",
    }
    assert payload_resumo_mensal(mes="12", ano="2026") == {
        "mes": "Dec",
        "IYear": "2026",
        "consultar": "Consultar",
    }

    assert montar_url_voros(f"{DEFAULT_URL_VOROS}/", "/index.php") == f"{DEFAULT_URL_VOROS}/index.php"
    assert extrair_linhas_voip([{"Num. Taho": "1001"}, {"Num. Taho": ""}, {}]) == ["1001"]


def test_carrega_token_da_variavel_de_ambiente(monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setenv("TOKEN_VOROS", "env_token_voros_987654")
    sessao = requests.Session()
    sessao.request = MagicMock(return_value=_mock_response(text=HTML_INDEX_VIVA))

    cliente = VorosSessionClient(session=sessao)
    assert cliente.token == "env_token_voros_987654"
    assert sessao.cookies.get("PHPSESSID") == "env_token_voros_987654"
    assert sessao.headers["User-Agent"] == headers_voros()["User-Agent"]
    assert cliente.autenticar_com_token() is True


def test_erro_quando_token_ausente(
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
):
    monkeypatch.delenv("TOKEN_VOROS", raising=False)
    cliente = VorosSessionClient(token="")
    with caplog.at_level(logging.ERROR):
        with pytest.raises(ErroConfiguracao):
            cliente.autenticar_com_token()
    assert "TOKEN_VOROS" in caplog.text


def test_login_com_token_valido_e_coleta_contas():
    sessao = requests.Session()
    sessao.request = MagicMock(return_value=_mock_response(text=HTML_INDEX_VIVA))

    cliente = VorosSessionClient(token="g2093idl0vrn3bq05oacclmle4", session=sessao)
    assert cliente.autenticar_com_token() is True
    assert sessao.cookies.get("PHPSESSID") == "g2093idl0vrn3bq05oacclmle4"

    contas = cliente.coletar_contas_index()
    assert len(contas) == 2
    assert contas[0]["Num. Taho"] == "1001"
    assert contas[1]["Saldo total"] == "R$ 75,50"


@pytest.mark.parametrize(
    "resp_kwargs",
    [
        {"status_code": 401, "text": "Unauthorized"},
        {"status_code": 403, "text": "Forbidden"},
        {"status_code": 200, "url": "http://seguro.voros.com.br/login.php", "text": "<html></html>"},
        {"status_code": 200, "text": '<form><input type="password" name="senha"></form>'},
        {"status_code": 200, "text": HTML_INDEX_EXPIRADA_TAHO},
    ],
)
def test_detecta_sessao_expirada_loga_e_lanca_erro(
    resp_kwargs: dict,
    caplog: pytest.LogCaptureFixture,
):
    sessao = requests.Session()
    sessao.request = MagicMock(return_value=_mock_response(**resp_kwargs))

    cliente = VorosSessionClient(token="token_antigo_123456", session=sessao)
    with caplog.at_level(logging.ERROR):
        with pytest.raises(SessaoVorosExpirada):
            cliente.coletar_contas_index()
    assert "Sessão Voros expirada ou inválida" in caplog.text


def test_atualiza_cookie_quando_servidor_rotaciona_phpsessid():
    sessao = requests.Session()
    sessao.request = MagicMock(
        return_value=_mock_response(
            text=HTML_INDEX_VIVA,
            cookies={"PHPSESSID": "novo_cookie_rotacionado_9999"},
        )
    )

    cliente = VorosSessionClient(token="g2093idl0vrn3bq05oacclmle4", session=sessao)
    contas = cliente.coletar_contas_index()

    assert len(contas) == 2
    assert cliente.token == "novo_cookie_rotacionado_9999"
    assert sessao.cookies.get("PHPSESSID") == "novo_cookie_rotacionado_9999"


def test_coletar_dados_completo():
    sessao = requests.Session()
    sessao.request = MagicMock(
        side_effect=[
            _mock_response(text=HTML_INDEX_VIVA),
            _mock_response(url=f"{DEFAULT_URL_VOROS}/popup_conta.php", text=HTML_DETALHADA_OK),
            _mock_response(url=f"{DEFAULT_URL_VOROS}/popup_resumo.php", text=HTML_RESUMO_OK),
        ]
    )

    cliente = VorosSessionClient(token="token_valido_12348888", session=sessao)
    resultado = cliente.coletar_dados(incluir_detalhada=True, incluir_resumo=True)

    assert isinstance(resultado, ResultadoColetaVoros)
    assert resultado.token_mascarado == "toke...8888"
    assert len(resultado.contas) == 2
    assert resultado.conta_detalhada[0]["Destino"] == "11999990000"
    assert resultado.resumo_mensal[0]["Chamadas"] == "42"


def test_erro_rede_lanca_erro_validacao(caplog: pytest.LogCaptureFixture):
    sessao = requests.Session()
    sessao.request = MagicMock(side_effect=requests.ConnectionError("timeout"))

    cliente = VorosSessionClient(token="g2093idl0vrn3bq05oacclmle4", session=sessao)
    with caplog.at_level(logging.ERROR):
        with pytest.raises(ErroValidacaoResposta):
            cliente.coletar_contas_index()
    assert "Falha na requisição Voros" in caplog.text


def test_extrair_resumo_conta_detalhada_e_voros_cleaning():
    html_com_consumo = """
    <html><body>
      <p>Registros 1 - 50 de 11144</p>
      <p>Duração Total: 4 dias 3 horas 15 minutos e 6 segundos ( 5955 minutos )</p>
      <p>*Consumo Total: R$ 232,249</p>
      <table><tr><td>ignorado</td></tr></table>
    </body></html>
    """
    html_sem_consumo = """
    <html><body>
      <p>Registros 1 - 0 de 0</p>
      <p>Nenhuma chamada encontrada.</p>
    </body></html>
    """

    resumo = extrair_resumo_conta_detalhada(html_com_consumo)
    assert resumo == {
        "chamadas_tarifadas": 11144,
        "tempo_total_segundos": 357306,
        "custo": Decimal("232.25"),
    }
    assert extrair_resumo_conta_detalhada(html_sem_consumo) is None

    cleaning = VorosCleaning()
    registros = cleaning.limpar_coleta(
        {"21010899": html_com_consumo, "21010896": html_sem_consumo},
        date(2026, 12, 14),
    )
    assert len(registros) == 1
    reg = registros[0]
    assert reg.operadora == "voros"
    assert reg.tech == 123401
    assert reg.linha_ip == "21010899"
    assert reg.chamadas_tarifadas == 11144
    assert reg.tempo_total_segundos == 357306
    assert reg.minutagem == Decimal("5955.10")
    assert reg.custo == Decimal("232.25")
