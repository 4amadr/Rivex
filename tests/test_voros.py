from __future__ import annotations

from unittest.mock import MagicMock

import pytest
import requests

from src.rivex.domain.exceptions import ErroConfiguracao, ErroValidacaoResposta
from src.rivex.environments.operadoras.voros.voros import (
    DEFAULT_URL_VOROS,
    ResultadoColetaVoros,
    SessaoVorosExpirada,
    VorosSessionClient,
    mascarar_token,
    solicitar_novo_token_terminal,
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


def test_mascarar_token():
    assert mascarar_token("g2093idl0vrn3bq05oacclmle4") == "g209...mle4"
    assert mascarar_token("curto") == "****"


def test_erro_quando_token_ausente(monkeypatch: pytest.MonkeyPatch):
    monkeypatch.delenv("TOKEN_VOROS", raising=False)
    cliente = VorosSessionClient(token="")
    with pytest.raises(ErroConfiguracao):
        cliente.autenticar_com_token()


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
def test_detecta_sessao_expirada(resp_kwargs: dict):
    sessao = requests.Session()
    sessao.request = MagicMock(return_value=_mock_response(**resp_kwargs))

    cliente = VorosSessionClient(token="token_antigo_123456", session=sessao)
    with pytest.raises(SessaoVorosExpirada):
        cliente.coletar_contas_index()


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


def test_token_morre_durante_coleta_solicita_novo_login_e_retoma():
    sessao = requests.Session()
    # 1a req (index.php) -> expirou!
    # 2a req (autenticar_com_token apos novo login em index.php) -> viva!
    # 3a req (coletar_contas_index) -> viva!
    # 4a req (popup_conta.php) -> detalhada ok!
    # 5a req (popup_resumo.php) -> resumo ok!
    sessao.request = MagicMock(
        side_effect=[
            _mock_response(text=HTML_INDEX_EXPIRADA_TAHO),
            _mock_response(text=HTML_INDEX_VIVA),
            _mock_response(text=HTML_INDEX_VIVA),
            _mock_response(url=f"{DEFAULT_URL_VOROS}/popup_conta.php", text=HTML_DETALHADA_OK),
            _mock_response(url=f"{DEFAULT_URL_VOROS}/popup_resumo.php", text=HTML_RESUMO_OK),
        ]
    )
    provider = MagicMock(return_value="novo_token_pos_login_8888")

    cliente = VorosSessionClient(
        token="token_morto_00001111",
        session=sessao,
        token_provider=provider,
    )
    resultado = cliente.coletar_dados(incluir_detalhada=True, incluir_resumo=True)

    assert isinstance(resultado, ResultadoColetaVoros)
    provider.assert_called_once()
    assert cliente.token == "novo_token_pos_login_8888"
    assert sessao.cookies.get("PHPSESSID") == "novo_token_pos_login_8888"
    assert resultado.renovacoes_realizadas == 1
    assert resultado.token_mascarado == "novo...8888"
    assert len(resultado.contas) == 2
    assert resultado.conta_detalhada[0]["Destino"] == "11999990000"
    assert resultado.resumo_mensal[0]["Chamadas"] == "42"


def test_token_morre_sem_provider_ou_provider_vazio_lanca_erro():
    sessao = requests.Session()
    sessao.request = MagicMock(return_value=_mock_response(text=HTML_INDEX_EXPIRADA_TAHO))

    cliente_sem_provider = VorosSessionClient(token="token_morto_1234", session=sessao)
    with pytest.raises(SessaoVorosExpirada):
        cliente_sem_provider.coletar_dados()

    cliente_provider_vazio = VorosSessionClient(
        token="token_morto_1234",
        session=sessao,
        token_provider=lambda: "   ",
    )
    with pytest.raises(SessaoVorosExpirada):
        cliente_provider_vazio.coletar_dados()


def test_erro_rede_lanca_erro_validacao():
    sessao = requests.Session()
    sessao.request = MagicMock(side_effect=requests.ConnectionError("timeout"))

    cliente = VorosSessionClient(token="g2093idl0vrn3bq05oacclmle4", session=sessao)
    with pytest.raises(ErroValidacaoResposta):
        cliente.coletar_contas_index()


def test_solicitar_novo_token_terminal(monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setattr("builtins.input", lambda _: '  "token_colado_1234"  ')
    assert solicitar_novo_token_terminal() == "token_colado_1234"

    monkeypatch.setattr("builtins.input", lambda _: "   ")
    with pytest.raises(SessaoVorosExpirada):
        solicitar_novo_token_terminal()
