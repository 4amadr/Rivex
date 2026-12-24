from __future__ import annotations

from datetime import datetime, timedelta, timezone
from typing import Any

from src.rivex.domain.registros import HORA_FIM_FUNCIONAMENTO, HORA_INICIO_FUNCIONAMENTO

FUSO_HORARIO_BRT = timezone(timedelta(hours=-3))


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


def payload_chamadas_campanha_janela(
    data_str: str,
    hora_inicio: int = HORA_INICIO_FUNCIONAMENTO,
    hora_fim: int = HORA_FIM_FUNCIONAMENTO,
    limit: int = 2000,
    offset: int = 0,
) -> dict[str, Any]:
    """Parâmetros ``filter[started_at]`` em UTC equivalentes à janela ``[hora_inicio, hora_fim)`` em BRT (UTC-3)."""
    ano, mes, dia = (int(p) for p in data_str.split("-"))
    inicio_utc = datetime(ano, mes, dia, hora_inicio, 0, 0, tzinfo=FUSO_HORARIO_BRT).astimezone(timezone.utc)
    fim_utc = datetime(ano, mes, dia, hora_fim - 1, 59, 59, 999000, tzinfo=FUSO_HORARIO_BRT).astimezone(timezone.utc)
    inicio_iso = inicio_utc.strftime("%Y-%m-%dT%H:%M:%S.000Z")
    fim_iso = fim_utc.strftime("%Y-%m-%dT%H:%M:%S.999Z")
    return {
        "filter[started_at]": f"{inicio_iso},{fim_iso}",
        "page[limit]": limit,
        "page[offset]": offset,
    }
