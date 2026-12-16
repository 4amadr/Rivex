from __future__ import annotations

from datetime import datetime
from typing import Any

_USER_AGENT = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
    "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"
)

_MESES_VOROS: dict[int, str] = {
    1: "Jan",
    2: "Feb",
    3: "Mar",
    4: "Apr",
    5: "May",
    6: "Jun",
    7: "Jul",
    8: "Aug",
    9: "Sep",
    10: "Oct",
    11: "Nov",
    12: "Dec",
}


def headers_voros() -> dict[str, str]:
    return {"User-Agent": _USER_AGENT}


def normalizar_mes_voros(mes: str | int, referencia: datetime | None = None) -> str:
    bruto = str(mes or "").strip()
    if not bruto:
        agora = referencia or datetime.now()
        return _MESES_VOROS[agora.month]
    if bruto.isdigit():
        num = int(bruto)
        if num in _MESES_VOROS:
            return _MESES_VOROS[num]
    return bruto


def payload_conta_detalhada(
    num_voip: list[str] | None = None,
    data_inicio: str = "",
    data_fim: str = "",
    tipo_ligacao: str = "",
    nac_int: str = "",
) -> dict[str, Any]:
    payload: dict[str, Any] = {
        "tipo_ligacao": tipo_ligacao,
        "nac_int": nac_int,
        "di": data_inicio,
        "df": data_fim,
        "consultar": "Consultar",
    }
    if num_voip:
        payload["num_voip[]"] = num_voip
    return payload


def payload_resumo_mensal(
    mes: str = "",
    ano: str = "",
    referencia: datetime | None = None,
) -> dict[str, str]:
    agora = referencia or datetime.now()
    return {
        "mes": normalizar_mes_voros(mes, referencia=agora),
        "IYear": ano or str(agora.year),
        "consultar": "Consultar",
    }
