from __future__ import annotations

import time
from typing import Any
from urllib.parse import urlparse

import requests

from src.rivex.config.settings import CredenciaisCallix
from src.rivex.domain.exceptions import ErroAutenticacao, ErroConfiguracao
from src.rivex.utils.callix_utils import (
    headers_callix,
    payload_performance_operadores,
    payload_resumo_campanha,
    payload_sub_accounts,
)
from src.rivex.utils.logging_config import ExtractLogger
from src.rivex.utils.requests_utils.requests import HttpRequisitions


class GerarUrlCallix:
    """Constrói e normaliza as URLs da API REST v1 do Callix (ambiente central e instâncias)."""

    @staticmethod
    def url_base_cliente(cliente_ou_url: str) -> str:
        bruto = (cliente_ou_url or "").strip().rstrip("/")
        if not bruto:
            raise ValueError("Identificador ou URL do cliente Callix não pode ser vazio.")

        if bruto.startswith(("http://", "https://")):
            parsed = urlparse(bruto)
            host = (parsed.netloc or parsed.path).strip().rstrip("/")
            return f"{parsed.scheme}://{host}"

        subdominio = bruto.lower().removesuffix(".callix.com.br").strip(".")
        return f"https://{subdominio}.callix.com.br"

    def url_sub_accounts(self, url_central: str) -> str:
        return f"{url_central.rstrip('/')}/api/v1/sub_accounts"

    def url_campaign_call_summaries(self, cliente_ou_url: str) -> str:
        return f"{self.url_base_cliente(cliente_ou_url)}/api/v1/campaign_call_summaries"

    def url_user_performance_reports(self, cliente_ou_url: str) -> str:
        return f"{self.url_base_cliente(cliente_ou_url)}/api/v1/user_performance_reports"


def _get_json_com_retry_429(
    http: HttpRequisitions,
    url: str,
    headers: dict[str, str],
    params: dict[str, Any] | None,
    log: ExtractLogger,
    retry_429_wait: float = 60.0,
    retry_429_max: int = 5,
    cliente: str | None = None,
) -> dict[str, Any]:
    """Executa GET JSON:API com tratamento de rate limit (HTTP 429) e erros HTTP tipados."""
    tentativas = 0
    while True:
        resp = http.req_get(url=url, headers=headers, payload=params or {})
        if resp.status_code == 429 and tentativas < retry_429_max:
            retry_after = resp.headers.get("Retry-After")
            espera = float(retry_after) if retry_after and retry_after.isdigit() else retry_429_wait
            tentativas += 1
            log.log_conf.log_warning(
                f"HTTP 429 em {url} (tentativa {tentativas}/{retry_429_max}); aguardando {espera}s"
            )
            time.sleep(espera)
            continue

        if resp.status_code in (401, 403):
            raise ErroAutenticacao(
                f"Acesso negado (HTTP {resp.status_code}) em {url} "
                f"(cliente={cliente or 'central'}): token inválido ou revogado."
            )

        if resp.status_code >= 400:
            raise RuntimeError(
                f"Erro HTTP {resp.status_code} ao consultar {url} "
                f"(cliente={cliente or 'central'}): {(resp.text or '')[:200]}"
            )

        return resp.json()


class CallixCentralClient:
    """Coleta a listagem de contas/subcontas no ambiente central do Callix."""

    def __init__(
        self,
        credenciais: CredenciaisCallix | None = None,
        session: requests.Session | None = None,
        retry_429_wait: float = 60.0,
        retry_429_max: int = 5,
    ) -> None:
        self.credenciais = credenciais or CredenciaisCallix()
        self.session = session or requests.Session()
        self.urls = GerarUrlCallix()
        self.hr = HttpRequisitions(session=self.session, servico="callix", timeout=30)
        self.log = ExtractLogger("callix")
        self.retry_429_wait = retry_429_wait
        self.retry_429_max = retry_429_max

    def coletar_contas(self, max_paginas: int = 100) -> list[dict[str, Any]]:
        """Lista todas as subcontas cadastradas no ambiente central via ``/api/v1/sub_accounts``."""
        if not self.credenciais.token:
            raise ErroConfiguracao("Variável de ambiente TOKEN_CALLIX não definida para o ambiente central.")

        headers = headers_callix(self.credenciais.token)
        url_base = self.urls.url_sub_accounts(self.credenciais.url_geral)

        contas: list[dict[str, Any]] = []
        offset = 0
        limit = 2000
        paginas = 0

        while paginas < max_paginas:
            payload = _get_json_com_retry_429(
                http=self.hr,
                url=url_base,
                headers=headers,
                params=payload_sub_accounts(limit=limit, offset=offset),
                log=self.log,
                retry_429_wait=self.retry_429_wait,
                retry_429_max=self.retry_429_max,
            )
            lote = payload.get("data") or []
            contas.extend(lote)
            paginas += 1
            proxima = (payload.get("links") or {}).get("next")
            if not proxima or not lote:
                break
            offset += len(lote)

        return contas


class CallixClienteCollector:
    """Executa a coleta operacional individual por instância de cliente Callix (API v1)."""

    def __init__(
        self,
        data: str,
        session: requests.Session | None = None,
        retry_429_wait: float = 60.0,
        retry_429_max: int = 5,
    ) -> None:
        self.data = data
        self.session = session or requests.Session()
        self.urls = GerarUrlCallix()
        self.hr = HttpRequisitions(session=self.session, servico="callix", timeout=30)
        self.log = ExtractLogger("callix")
        self.retry_429_wait = retry_429_wait
        self.retry_429_max = retry_429_max

    def _paginar_operadores(
        self,
        cliente_ou_url: str,
        headers: dict[str, str],
        cliente_nome: str,
        max_paginas: int = 100,
    ) -> dict[str, Any]:
        url = self.urls.url_user_performance_reports(cliente_ou_url)
        dados: list[dict[str, Any]] = []
        incluidos: list[dict[str, Any]] = []
        offset = 0
        limit = 2000
        paginas = 0

        while paginas < max_paginas:
            pagina = _get_json_com_retry_429(
                http=self.hr,
                url=url,
                headers=headers,
                params=payload_performance_operadores(self.data, limit=limit, offset=offset),
                log=self.log,
                retry_429_wait=self.retry_429_wait,
                retry_429_max=self.retry_429_max,
                cliente=cliente_nome,
            )
            lote = pagina.get("data") or []
            dados.extend(lote)
            incluidos.extend(pagina.get("included") or [])
            paginas += 1
            proxima = (pagina.get("links") or {}).get("next")
            if not proxima or not lote:
                break
            offset += len(lote)

        return {"data": dados, "included": incluidos}

    def coletar_cliente(self, url_ou_cliente: str, token: str) -> dict[str, Any]:
        """Coleta resumo diário de chamadas de campanha e performance de operadores para um cliente."""
        headers = headers_callix(token)
        cliente_nome = self.urls.url_base_cliente(url_ou_cliente)

        resumo = _get_json_com_retry_429(
            http=self.hr,
            url=self.urls.url_campaign_call_summaries(url_ou_cliente),
            headers=headers,
            params=payload_resumo_campanha(self.data),
            log=self.log,
            retry_429_wait=self.retry_429_wait,
            retry_429_max=self.retry_429_max,
            cliente=cliente_nome,
        )
        operadores = self._paginar_operadores(url_ou_cliente, headers, cliente_nome)

        return {
            "resumo": resumo,
            "operadores": operadores,
        }
