from __future__ import annotations

from typing import Any


def headers_callix(token: str) -> dict[str, str]:
    """Retorna os headers padrão JSON:API autenticados via Bearer token para a API v1 do Callix."""
    return {
        "Accept": "application/vnd.api+json",
        "Content-Type": "application/vnd.api+json",
        "Authorization": f"Bearer {token}",
    }


def payload_sub_accounts(limit: int = 2000, offset: int = 0) -> dict[str, Any]:
    """Parâmetros de paginação para consulta de subcontas no ambiente central."""
    return {
        "page[limit]": limit,
        "page[offset]": offset,
    }


def payload_resumo_campanha(data_str: str) -> dict[str, Any]:
    """Parâmetros de filtro diário para ``/api/v1/campaign_call_summaries``."""
    return {
        "filter[date]": f"{data_str}T00:00:00.000Z,{data_str}T23:59:59.999Z",
        "page[limit]": 2000,
    }


def payload_performance_operadores(
    data_str: str,
    limit: int = 2000,
    offset: int = 0,
) -> dict[str, Any]:
    """Parâmetros para ``/api/v1/user_performance_reports`` com inclusão dos dados do operador."""
    return {
        "filter[date]": f"{data_str}T00:00:00.000Z,{data_str}T23:59:59.999Z",
        "include": "user",
        "page[limit]": limit,
        "page[offset]": offset,
    }


def payload_chamadas_completadas(
    data_str: str,
    limit: int = 2000,
    offset: int = 0,
) -> dict[str, Any]:
    """Parâmetros para ``/api/v1/campaign_completed_calls`` com agente e qualificação."""
    return {
        "filter[started_at]": f"{data_str}T00:00:00.000Z,{data_str}T23:59:59.999Z",
        "include": "agent,qualification",
        "sort": "-started_at",
        "page[limit]": limit,
        "page[offset]": offset,
    }
