from __future__ import annotations

import logging
from dataclasses import dataclass, field
from datetime import date, datetime
from typing import Any
from urllib.parse import urlparse

import requests

from src.rivex.config.settings import CredenciaisVoros
from src.rivex.domain.exceptions import (
    ErroAutenticacao,
    ErroConfiguracao,
    ErroValidacaoResposta,
)
from src.rivex.utils.voros_utils import (
    extrair_cookie_rotacionado,
    extrair_linhas_voip,
    extrair_primeira_tabela_html,
    headers_voros,
    limpar_token,
    mascarar_token,
    montar_url_voros,
    payload_conta_detalhada,
    payload_resumo_mensal,
    verificar_sessao_ativa,
)

DEFAULT_URL_VOROS = "http://seguro.voros.com.br/contaonline/app"


class SessaoVorosExpirada(ErroAutenticacao):
    """Cookie PHPSESSID da Voros expirou ou foi invalidado."""


@dataclass(frozen=True)
class ResultadoColetaVoros:
    coletado_em: datetime
    contas: list[dict[str, str]] = field(default_factory=list)
    conta_detalhada: list[dict[str, str]] = field(default_factory=list)
    resumo_mensal: list[dict[str, str]] = field(default_factory=list)
    token_mascarado: str = ""


class VorosSessionClient:
    """Cliente HTTP da operadora Voros autenticado via cookie PHPSESSID."""

    sessao_ativa = staticmethod(verificar_sessao_ativa)

    def __init__(
        self,
        token: str | None = None,
        url_base: str | None = None,
        timeout: int = 30,
        session: requests.Session | None = None,
        logger: Any | None = None,
    ) -> None:
        creds = CredenciaisVoros(url_base=url_base, token=token)
        self.url_base = (creds.url_base or DEFAULT_URL_VOROS).rstrip("/")
        self.token = creds.token
        self.timeout = timeout
        self.logger = logger or logging.getLogger(__name__)
        self.session = session or requests.Session()
        self.session.headers.update(headers_voros())
        self._dominio = urlparse(self.url_base).hostname or "seguro.voros.com.br"
        if self.token:
            self.aplicar_token(self.token)

    def aplicar_token(self, token: str) -> None:
        limpo = limpar_token(token)
        if not limpo:
            msg = "Variável TOKEN_VOROS não configurada ou vazia."
            self.logger.error(msg)
            raise ErroConfiguracao(msg)
        self.token = limpo
        self.session.cookies.set("PHPSESSID", limpo, domain=self._dominio, path="/")

    def _atualizar_cookie_se_rotacionado(self, resp: requests.Response) -> str | None:
        novo = extrair_cookie_rotacionado(resp, self.token)
        if not novo:
            return None
        self.aplicar_token(novo)
        self.logger.info("PHPSESSID rotacionado pelo servidor para %s", mascarar_token(novo))
        return novo

    def _requisitar(
        self,
        metodo: str,
        pagina: str,
        *,
        data: dict[str, Any] | None = None,
        exigir_linhas_index: bool = False,
    ) -> requests.Response:
        if not self.token:
            msg = "Variável TOKEN_VOROS não configurada."
            self.logger.error(msg)
            raise ErroConfiguracao(msg)

        url = montar_url_voros(self.url_base, pagina)
        try:
            resp = self.session.request(
                method=metodo.upper(),
                url=url,
                data=data,
                timeout=self.timeout,
                allow_redirects=True,
            )
        except requests.RequestException as exc:
            msg = f"Falha na requisição Voros ({pagina}): {exc}"
            self.logger.error(msg)
            raise ErroValidacaoResposta(msg) from exc

        self._atualizar_cookie_se_rotacionado(resp)
        ativa, motivo = verificar_sessao_ativa(resp, exigir_linhas_index=exigir_linhas_index)
        if not ativa:
            msg = (
                f"Sessão Voros expirada ou inválida em '{pagina}' "
                f"({motivo}; token={mascarar_token(self.token)})."
            )
            self.logger.error(msg)
            raise SessaoVorosExpirada(msg)
        return resp

    def autenticar_com_token(self, token: str | None = None) -> bool:
        self.aplicar_token(token if token is not None else self.token)
        self._requisitar("GET", "index.php", exigir_linhas_index=True)
        self.logger.info("Login Voros validado com token %s", mascarar_token(self.token))
        return True

    def coletar_contas_index(self) -> list[dict[str, str]]:
        resp = self._requisitar("GET", "index.php", exigir_linhas_index=True)
        return extrair_primeira_tabela_html(resp.text)

    def coletar_conta_detalhada(
        self,
        num_voip: list[str] | None = None,
        data_inicio: str = "",
        data_fim: str = "",
        tipo_ligacao: str = "",
        nac_int: str = "",
    ) -> list[dict[str, str]]:
        payload = payload_conta_detalhada(
            num_voip=num_voip,
            data_inicio=data_inicio,
            data_fim=data_fim,
            tipo_ligacao=tipo_ligacao,
            nac_int=nac_int,
        )
        resp = self._requisitar("POST", "popup_conta.php", data=payload)
        return extrair_primeira_tabela_html(resp.text)

    def coletar_html_diario_por_conta(
        self,
        data_ref: date,
        linhas_voip: list[str] | None = None,
    ) -> dict[str, str]:
        linhas = linhas_voip if linhas_voip is not None else extrair_linhas_voip(self.coletar_contas_index())
        data_br = data_ref.strftime("%d/%m/%Y")
        paginas: dict[str, str] = {}
        for linha in linhas:
            payload = payload_conta_detalhada(
                num_voip=[linha],
                data_inicio=data_br,
                data_fim=data_br,
            )
            resp = self._requisitar("POST", "popup_conta.php", data=payload)
            paginas[linha] = resp.text
        return paginas

    def coletar_resumo_mensal(self, mes: str = "", ano: str = "") -> list[dict[str, str]]:
        payload = payload_resumo_mensal(mes=mes, ano=ano)
        resp = self._requisitar("POST", "popup_resumo.php", data=payload)
        return extrair_primeira_tabela_html(resp.text)

    def coletar_dados(
        self,
        *,
        incluir_detalhada: bool = False,
        incluir_resumo: bool = False,
        data_inicio: str = "",
        data_fim: str = "",
        mes: str = "",
        ano: str = "",
    ) -> ResultadoColetaVoros:
        contas = self.coletar_contas_index()
        detalhada: list[dict[str, str]] = []
        resumo: list[dict[str, str]] = []

        if incluir_detalhada:
            linhas_voip = extrair_linhas_voip(contas)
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
        )
