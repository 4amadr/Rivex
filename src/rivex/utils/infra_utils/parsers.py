from __future__ import annotations

import math
from decimal import Decimal
from typing import Any

_VALORES_VAZIOS = frozenset({"", "-", "--", "—", "n/a", "na", "null", "none"})


def _normalizar_texto_numerico(valor: str) -> str | None:
    texto = valor.strip()
    if texto.lower() in _VALORES_VAZIOS:
        return None

    # Trata células no formato Vonix como '5.50% 952' -> extrai o valor absoluto '952'
    tokens = texto.split()
    if len(tokens) > 1 and "%" in tokens[0]:
        texto = tokens[-1]

    texto = texto.rstrip("%").strip()
    if texto.lower() in _VALORES_VAZIOS:
        return None

    # Trata separadores de milhar e decimal (ex: '1.234,56' ou '2,75')
    if "." in texto and "," in texto:
        if texto.rfind(",") > texto.rfind("."):
            texto = texto.replace(".", "").replace(",", ".")
        else:
            texto = texto.replace(",", "")
    elif "," in texto:
        texto = texto.replace(",", ".")

    return texto


def parse_float_seguro(valor: Any, default: float = 0.0) -> float:
    """Converte ``valor`` para ``float`` de forma segura, tratando nulos, traços, vírgulas e porcentagens."""
    if valor is None or isinstance(valor, bool):
        return default

    if isinstance(valor, (int, float, Decimal)):
        try:
            resultado = float(valor)
            return resultado if math.isfinite(resultado) else default
        except (ValueError, TypeError, OverflowError):
            return default

    if isinstance(valor, str):
        texto = _normalizar_texto_numerico(valor)
        if texto is None:
            return default
        try:
            resultado = float(texto)
            return resultado if math.isfinite(resultado) else default
        except (ValueError, TypeError, OverflowError):
            return default

    return default


def parse_int_seguro(valor: Any, default: int = 0) -> int:
    """Converte ``valor`` para ``int`` de forma segura, tratando nulos, traços, vírgulas e porcentagens."""
    if valor is None or isinstance(valor, bool):
        return default

    if isinstance(valor, int):
        return valor

    if isinstance(valor, (float, Decimal)):
        try:
            f = float(valor)
            return int(f) if math.isfinite(f) else default
        except (ValueError, TypeError, OverflowError):
            return default

    if isinstance(valor, str):
        texto = _normalizar_texto_numerico(valor)
        if texto is None:
            return default
        try:
            return int(texto)
        except ValueError:
            try:
                f = float(texto)
                return int(f) if math.isfinite(f) else default
            except (ValueError, TypeError, OverflowError):
                return default

    return default
