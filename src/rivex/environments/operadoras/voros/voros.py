from __future__ import annotations

import logging
import os
import re
from dataclasses import dataclass, field
from datetime import datetime
from typing import Any, Callable, TypeVar
from urllib.parse import urlparse

import requests
from bs4 import BeautifulSoup

from src.rivex.config.settings import CredenciaisVoros
from src.rivex.domain.exceptions import (
    ErroAutenticacao,
    ErroConfiguracao,
    ErroValidacaoResposta,
)

T = TypeVar("T")

DEFAULT_URL_VOROS = "http://seguro.voros.com.br/contaonline/app"
_USER_AGENT = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
    "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"
)


class SessaoVorosExpirada(ErroAutenticacao):
    """Indica que o cookie PHPSESSID da Voros expirou ou foi invalidado."""


@dataclass(frozen=True)
class ResultadoColetaVoros:
    coletado_em: datetime
    contas: list[dict[str, str]] = field(default_factory=list)
    conta_detalhada: list[dict[str, str]] = field(default_factory=list)
    resumo_mensal: list[dict[str, str]] = field(default_factory=list)
    token_mascarado: str = ""
    renovacoes_realizadas: int = 0


def mascarar_token(token: str) -> str:
    """Exibe apenas os 4 primeiros e 4 últimos caracteres do token."""
    limpo = (token or "").strip()
    if len(limpo) <= 8:
        return "****"
    return f"{limpo[:4]}...{limpo[-4:]}"


def solicitar_novo_token_terminal() -> str:
    """Solicita ao operador um novo PHPSESSID após login manual no portal Voros."""
    print(
        "\n[VOROS] Sessão expirada ou inválida. Faça um novo login manual no portal "
        "(com captcha) e cole o novo PHPSESSID abaixo."
    )
    novo = input("Novo TOKEN_VOROS (PHPSESSID): ").strip().strip('"').strip("'")
    if not novo:
        raise SessaoVorosExpirada("Nenhum novo token PHPSESSID foi informado.")
    return novo


def _extrair_tabelas_html(html: str) -> list[list[dict[str, str]]]:
    """Converte tabelas HTML em listas de dicionários usando os cabeçalhos <th>."""
    soup = BeautifulSoup(html, "html.parser")
    resultados: list[list[dict[str, str]]] = []
    for tabela in soup.find_all("table"):
        headers = [th.get_text(" ", strip=True) for th in tabela.find_all("th")]
        linhas: list[dict[str, str]] = []
        for tr in tabela.find_all("tr"):
            celulas = [td.get_text(" ", strip=True) for td in tr.find_all("td")]
            if not celulas:
                continue
            if headers and len(celulas) == len(headers):
                linhas.append(dict(zip(headers, celulas)))
            else:
                linhas.append({f"col_{i}": val for i, val in enumerate(celulas)})
        if linhas:
            resultados.append(linhas)
    return resultados


class VorosSessionClient:
    """Cliente HTTP da operadora Voros autenticado via cookie de sessão PHPSESSID."""

    def __init__(
        self,
        token: str | None = None,
        url_base: str | None = None,
        timeout: int = 30,
        session: requests.Session | None = None,
        token_provider: Callable[[], str] | None = None,
        logger: Any | None = None,
    ) -> None:
        creds = CredenciaisVoros(url_base=url_base, token=token)
        self.url_base = (creds.url_base or DEFAULT_URL_VOROS).rstrip("/")
        self.token = creds.token
        self.timeout = timeout
        self.token_provider = token_provider
        self.logger = logger or logging.getLogger(__name__)
        self.session = session or requests.Session()
        self.session.headers.setdefault("User-Agent", _USER_AGENT)
        self._dominio = urlparse(self.url_base).hostname or "seguro.voros.com.br"
        self.renovacoes_realizadas = 0
        if self.token:
            self.aplicar_token(self.token)

    def _montar_url(self, pagina: str) -> str:
        return f"{self.url_base}/{pagina.lstrip('/')}"

    def aplicar_token(self, token: str) -> None:
        """Atualiza a variável de token e o cookie PHPSESSID na sessão."""
        limpo = (token or "").strip().strip('"').strip("'")
        if not limpo:
            raise ErroConfiguracao("Variável TOKEN_VOROS não configurada ou vazia.")
        self.token = limpo
        self.session.cookies.set("PHPSESSID", limpo, domain=self._dominio, path="/")

    def _atualizar_cookie_se_rotacionado(self, resp: requests.Response) -> str | None:
        for r in [*(getattr(resp, "history", None) or []), resp]:
            cookies = getattr(r, "cookies", None)
            if not cookies:
                continue
            novo = cookies.get("PHPSESSID")
            if novo and novo != self.token:
                self.aplicar_token(novo)
                self.logger.info(
                    "PHPSESSID rotacionado pelo servidor para %s",
                    mascarar_token(novo),
                )
                return novo
        return None

    @staticmethod
    def sessao_ativa(resp: requests.Response, exigir_linhas_index: bool = False) -> tuple[bool, str]:
        """Determina se a resposta pertence a uma sessão Voros autenticada."""
        status = getattr(resp, "status_code", 0)
        if status in (401, 403):
            return False, f"HTTP {status}"
        if status >= 400:
            return False, f"HTTP {status}"

        url_final = (getattr(resp, "url", "") or "").lower()
        if "login" in url_final or "/contaonline/app/" not in url_final:
            return False, "redirecionado para fora de /contaonline/app/"

        html = getattr(resp, "text", "") or ""
        if re.search(r'<input[^>]+type=["\']?password', html, re.I):
            return False, "campo de senha detectado no HTML"
        if re.search(r"sess[aã]o\s+expirada|fa[çc]a\s+(o\s+)?login|acesso\s+negado", html, re.I):
            return False, "mensagem de sessão expirada no HTML"

        if exigir_linhas_index:
            if "TAHO :: Telefonia via Internet" in html:
                return False, "página pública sem sessão autenticada (TAHO)"
            tabelas = _extrair_tabelas_html(html)
            if not tabelas:
                return False, "tabela de contas vazia no index.php"

        return True, "OK"

    def _requisitar(
        self,
        metodo: str,
        pagina: str,
        *,
        data: dict[str, Any] | None = None,
        exigir_linhas_index: bool = False,
    ) -> requests.Response:
        if not self.token:
            raise ErroConfiguracao("Variável TOKEN_VOROS não configurada.")

        url = self._montar_url(pagina)
        try:
            resp = self.session.request(
                method=metodo.upper(),
                url=url,
                data=data,
                timeout=self.timeout,
                allow_redirects=True,
            )
        except requests.RequestException as exc:
            raise ErroValidacaoResposta(f"Falha na requisição Voros ({pagina}): {exc}") from exc

        self._atualizar_cookie_se_rotacionado(resp)
        ativa, motivo = self.sessao_ativa(resp, exigir_linhas_index=exigir_linhas_index)
        if not ativa:
            raise SessaoVorosExpirada(
                f"Sessão Voros expirada ou inválida em '{pagina}' ({motivo}; token={mascarar_token(self.token)})."
            )
        return resp

    def autenticar_com_token(self, token: str | None = None) -> bool:
        """Aplica o token informado (ou atual) e valida se a sessão está viva em index.php."""
        if token is not None:
            self.aplicar_token(token)
        elif not self.token:
            raise ErroConfiguracao("Variável TOKEN_VOROS não configurada.")
        else:
            self.aplicar_token(self.token)

        self._requisitar("GET", "index.php", exigir_linhas_index=True)
        self.logger.info("Login Voros validado com token %s", mascarar_token(self.token))
        return True

    def renovar_sessao(self) -> str:
        """Solicita novo login/token ao provider configurado e revalida a sessão."""
        if self.token_provider is None:
            raise SessaoVorosExpirada(
                "Token Voros expirado e nenhum provedor de novo login (token_provider) foi configurado."
            )

        novo_token = (self.token_provider() or "").strip().strip('"').strip("'")
        if not novo_token:
            raise SessaoVorosExpirada("Novo token Voros retornado vazio pelo provedor de login.")

        self.aplicar_token(novo_token)
        self.autenticar_com_token(novo_token)
        self.renovacoes_realizadas += 1
        self.logger.info(
            "Sessão Voros renovada com sucesso (%s). Total de renovações: %d",
            mascarar_token(self.token),
            self.renovacoes_realizadas,
        )
        return self.token

    def executar_com_renovacao(
        self,
        operacao: Callable[[], T],
        max_tentativas_login: int = 1,
    ) -> T:
        """Executa uma operação e, se o token morrer, solicita novo login e tenta novamente."""
        tentativas = 0
        while True:
            try:
                return operacao()
            except SessaoVorosExpirada as exc:
                self.logger.warning("Token Voros morreu durante a execução: %s", exc)
                if tentativas >= max_tentativas_login or self.token_provider is None:
                    raise
                tentativas += 1
                self.renovar_sessao()

    def coletar_contas_index(self) -> list[dict[str, str]]:
        """Coleta as linhas/contas exibidas na tabela principal de index.php."""
        resp = self._requisitar("GET", "index.php", exigir_linhas_index=True)
        tabelas = _extrair_tabelas_html(resp.text)
        return tabelas[0] if tabelas else []

    def coletar_conta_detalhada(
        self,
        num_voip: list[str] | None = None,
        data_inicio: str = "",
        data_fim: str = "",
        tipo_ligacao: str = "T",
        nac_int: str = "T",
    ) -> list[dict[str, str]]:
        """Coleta registros de conta detalhada via POST em popup_conta.php."""
        payload: dict[str, Any] = {
            "tipo_ligacao": tipo_ligacao,
            "nac_int": nac_int,
            "di": data_inicio,
            "df": data_fim,
            "consultar": "Consultar",
        }
        if num_voip:
            payload["num_voip[]"] = num_voip
        resp = self._requisitar("POST", "popup_conta.php", data=payload)
        tabelas = _extrair_tabelas_html(resp.text)
        return tabelas[0] if tabelas else []

    def coletar_resumo_mensal(self, mes: str = "", ano: str = "") -> list[dict[str, str]]:
        """Coleta o resumo mensal via POST em popup_resumo.php."""
        agora = datetime.now()
        payload = {
            "mes": mes or f"{agora.month:02d}",
            "IYear": ano or str(agora.year),
            "consultar": "Consultar",
        }
        resp = self._requisitar("POST", "popup_resumo.php", data=payload)
        tabelas = _extrair_tabelas_html(resp.text)
        return tabelas[0] if tabelas else []

    def coletar_dados(
        self,
        *,
        incluir_detalhada: bool = False,
        incluir_resumo: bool = False,
        data_inicio: str = "",
        data_fim: str = "",
        mes: str = "",
        ano: str = "",
        max_tentativas_login: int = 1,
    ) -> ResultadoColetaVoros:
        """Executa o fluxo completo de coleta com tratamento automático de expiração de token."""
        def _executar() -> ResultadoColetaVoros:
            contas = self.coletar_contas_index()
            detalhada: list[dict[str, str]] = []
            resumo: list[dict[str, str]] = []

            if incluir_detalhada:
                linhas_voip = [
                    c.get("Num. Taho", "") for c in contas if c.get("Num. Taho")
                ]
                detalhada = self.coletar_conta_detalhada(
                    num_voip=linhas_voip or None,
                    data_inicio=data_inicio,
                    data_fim=data_fim,
                )

            if incluir_resumo:
                resumo = self.coletar_resumo_mensal(mes=mes, ano=ano)

            return ResultadoColetaVoros(
                coletado_em=datetime.now(),
                contas=contas,
                conta_detalhada=detalhada,
                resumo_mensal=resumo,
                token_mascarado=mascarar_token(self.token),
                renovacoes_realizadas=self.renovacoes_realizadas,
            )

        return self.executar_com_renovacao(_executar, max_tentativas_login=max_tentativas_login)


if __name__ == "__main__":
    token_env = os.getenv("TOKEN_VOROS", "").strip()
    cliente = VorosSessionClient(
        token=token_env or None,
        token_provider=solicitar_novo_token_terminal,
    )
    resultado = cliente.coletar_dados()
    print(
        f"Coleta Voros concluída | token={resultado.token_mascarado} | "
        f"contas={len(resultado.contas)} | resumo={len(resultado.resumo_mensal)} | "
        f"renovações={resultado.renovacoes_realizadas}"
    )
    for conta in resultado.contas:
        print(" -", conta)
