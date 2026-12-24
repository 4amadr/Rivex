from __future__ import annotations

from typing import Any
from urllib.parse import urlparse

import requests

from src.rivex.config.settings import CredenciaisCallix
from src.rivex.domain.exceptions import ErroConfiguracao
from src.rivex.domain.registros import HORA_FIM_FUNCIONAMENTO, HORA_INICIO_FUNCIONAMENTO
from src.rivex.utils.callix_utils import (
    headers_callix,
    payload_chamadas_campanha_janela,
    payload_chamadas_completadas,
    payload_performance_operadores,
    payload_resumo_campanha,
    payload_sub_accounts,
)
from src.rivex.utils.logging_config import ExtractLogger
from src.rivex.utils.requests_utils.requests import (
    HttpRequisitions,
    validar_e_extrair_json,
)


class GerarUrlCallix:
    """Constrói e normaliza as URLs da API REST v1 do Callix (ambiente central e instâncias)."""

    @staticmethod
    def url_base_cliente(cliente_ou_url: str) -> str:
        bruto = (cliente_ou_url or "").strip().rstrip("/")
        if not bruto:
            raise ValueError("Identificador ou URL do cliente Callix não pode ser vazio.")

        if bruto.lower().startswith(("http://", "https://")):
            parsed = urlparse(bruto)
            host = (parsed.netloc or parsed.path).strip().rstrip("/")
            if not host:
                raise ValueError(f"URL do cliente Callix inválida: '{cliente_ou_url}'.")
            return f"{parsed.scheme.lower()}://{host}"

        subdominio = bruto.lower().removesuffix(".callix.com.br").strip(".")
        if not subdominio:
            raise ValueError(f"Subdomínio do cliente Callix inválido: '{cliente_ou_url}'.")
        return f"https://{subdominio}.callix.com.br"

    def url_sub_accounts(self, url_central: str) -> str:
        return f"{url_central.rstrip('/')}/api/v1/sub_accounts"

    def url_campaign_call_summaries(self, cliente_ou_url: str) -> str:
        return f"{self.url_base_cliente(cliente_ou_url)}/api/v1/campaign_call_summaries"

    def url_user_performance_reports(self, cliente_ou_url: str) -> str:
        return f"{self.url_base_cliente(cliente_ou_url)}/api/v1/user_performance_reports"

    def url_campaign_completed_calls(self, cliente_ou_url: str) -> str:
        return f"{self.url_base_cliente(cliente_ou_url)}/api/v1/campaign_completed_calls"

    def url_campaign_missed_calls(self, cliente_ou_url: str) -> str:
        return f"{self.url_base_cliente(cliente_ou_url)}/api/v1/campaign_missed_calls"

def _criar_http_callix(
    session: requests.Session,
    retry_429_wait: float,
    retry_429_max: int,
) -> HttpRequisitions:
    backoff_max = max(float(retry_429_wait), 2.0) if retry_429_wait > 0 else 0.0
    backoff_base = min(2.0, backoff_max) if backoff_max > 0 else 0.0
    jitter_max = min(2.0, backoff_max) if backoff_max > 0 else 0.0
    return HttpRequisitions(
        session=session,
        servico="callix",
        timeout=30,
        max_retries=retry_429_max,
        backoff_base=backoff_base,
        backoff_max=backoff_max,
        jitter_max=jitter_max,
    )


def _get_json_validado(
    http: HttpRequisitions,
    url: str,
    headers: dict[str, str],
    params: dict[str, Any] | None,
    cliente: str | None = None,
) -> dict[str, Any]:
    resp = http.req_get(url=url, headers=headers, payload=params or {})
    return validar_e_extrair_json(
        resp,
        contexto=f"url={url}, cliente={cliente or 'central'}",
    )


def validar_token_callix(
    url_ou_cliente: str,
    token: str,
    data_str: str | None = None,
    session: requests.Session | None = None,
    timeout: int = 15,
) -> bool:
    """Valida um Bearer token Callix ao vivo contra ``/api/v1/campaign_call_summaries``."""
    token_limpo = (token or "").strip()
    if not token_limpo:
        raise ValueError("Token Callix não pode ser vazio.")

    from src.rivex.utils.infra_utils.date_config import DateConfig

    data_ref = data_str or DateConfig.ontem().strftime("%Y-%m-%d")
    urls = GerarUrlCallix()
    url = urls.url_campaign_call_summaries(url_ou_cliente)
    cliente_nome = urls.url_base_cliente(url_ou_cliente)
    possui_session = session is None
    sess = session or requests.Session()
    try:
        http = HttpRequisitions(
            session=sess,
            servico="callix",
            timeout=timeout,
            max_retries=1,
            backoff_base=1.0,
            backoff_max=5.0,
            jitter_max=0.5,
        )
        params = payload_resumo_campanha(data_ref)
        params["page[limit]"] = 1
        _get_json_validado(
            http=http,
            url=url,
            headers=headers_callix(token_limpo),
            params=params,
            cliente=cliente_nome,
        )
        return True
    finally:
        if possui_session:
            sess.close()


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
        self.hr = _criar_http_callix(
            session=self.session,
            retry_429_wait=retry_429_wait,
            retry_429_max=retry_429_max,
        )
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
            payload = _get_json_validado(
                http=self.hr,
                url=url_base,
                headers=headers,
                params=payload_sub_accounts(limit=limit, offset=offset),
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
        self.hr = _criar_http_callix(
            session=self.session,
            retry_429_wait=retry_429_wait,
            retry_429_max=retry_429_max,
        )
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
            pagina = _get_json_validado(
                http=self.hr,
                url=url,
                headers=headers,
                params=payload_performance_operadores(self.data, limit=limit, offset=offset),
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

        resumo = _get_json_validado(
            http=self.hr,
            url=self.urls.url_campaign_call_summaries(url_ou_cliente),
            headers=headers,
            params=payload_resumo_campanha(self.data),
            cliente=cliente_nome,
        )
        operadores = self._paginar_operadores(url_ou_cliente, headers, cliente_nome)

        return {
            "resumo": resumo,
            "operadores": operadores,
        }

    def _paginar_chamadas_campanha(
        self,
        url: str,
        headers: dict[str, str],
        cliente_nome: str,
        hora_inicio: int = HORA_INICIO_FUNCIONAMENTO,
        hora_fim: int = HORA_FIM_FUNCIONAMENTO,
        max_paginas: int = 100,
    ) -> dict[str, Any]:
        dados: list[dict[str, Any]] = []
        offset = 0
        limit = 2000
        paginas = 0

        while paginas < max_paginas:
            pagina = _get_json_validado(
                http=self.hr,
                url=url,
                headers=headers,
                params=payload_chamadas_campanha_janela(
                    self.data,
                    hora_inicio=hora_inicio,
                    hora_fim=hora_fim,
                    limit=limit,
                    offset=offset,
                ),
                cliente=cliente_nome,
            )
            lote = pagina.get("data") or []
            dados.extend(lote)
            paginas += 1
            proxima = (pagina.get("links") or {}).get("next")
            if not proxima or not lote:
                break
            offset += len(lote)

        return {"data": dados}

    def coletar_chamadas_por_hora(
        self,
        url_ou_cliente: str,
        token: str,
        resumo: dict[str, Any] | None = None,
        hora_inicio: int = HORA_INICIO_FUNCIONAMENTO,
        hora_fim: int = HORA_FIM_FUNCIONAMENTO,
    ) -> dict[str, Any]:
        """Coleta chamadas completadas e perdidas na janela horária (09h–17h BRT)."""
        if resumo is not None:
            total_dia = sum(
                int((item.get("attributes") or {}).get("outgoing_count") or 0)
                for item in (resumo.get("data") or [])
            )
            if total_dia <= 0:
                return {"chamadas_completadas": {"data": []}, "chamadas_perdidas": {"data": []}}

        headers = headers_callix(token)
        cliente_nome = self.urls.url_base_cliente(url_ou_cliente)
        chamadas_completadas = self._paginar_chamadas_campanha(
            url=self.urls.url_campaign_completed_calls(url_ou_cliente),
            headers=headers,
            cliente_nome=cliente_nome,
            hora_inicio=hora_inicio,
            hora_fim=hora_fim,
        )
        chamadas_perdidas = self._paginar_chamadas_campanha(
            url=self.urls.url_campaign_missed_calls(url_ou_cliente),
            headers=headers,
            cliente_nome=cliente_nome,
            hora_inicio=hora_inicio,
            hora_fim=hora_fim,
        )
        return {
            "chamadas_completadas": chamadas_completadas,
            "chamadas_perdidas": chamadas_perdidas,
        }


class CallixChamadasCollector:
    """Coleta chamadas completadas individuais (número, duração, encerramento, áudio e transcrição)."""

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
        self.hr = _criar_http_callix(
            session=self.session,
            retry_429_wait=retry_429_wait,
            retry_429_max=retry_429_max,
        )
        self.log = ExtractLogger("callix")
        self.retry_429_wait = retry_429_wait
        self.retry_429_max = retry_429_max

    def coletar_chamadas(
        self,
        url_ou_cliente: str,
        token: str,
        max_paginas: int = 100,
        limit: int = 2000,
    ) -> dict[str, Any]:
        """Pagina ``/api/v1/campaign_completed_calls`` retornando ``data`` e ``included`` consolidados."""
        headers = headers_callix(token)
        cliente_nome = self.urls.url_base_cliente(url_ou_cliente)
        url = self.urls.url_campaign_completed_calls(url_ou_cliente)

        dados: list[dict[str, Any]] = []
        incluidos: list[dict[str, Any]] = []
        offset = 0
        paginas = 0

        while paginas < max_paginas:
            pagina = _get_json_validado(
                http=self.hr,
                url=url,
                headers=headers,
                params=payload_chamadas_completadas(self.data, limit=limit, offset=offset),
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
