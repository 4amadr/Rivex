from __future__ import annotations

import math
import re
from decimal import Decimal, InvalidOperation, ROUND_HALF_UP
from typing import Any

_VALORES_VAZIOS = frozenset({"", "-", "--", "—", "n/a", "na", "null", "none"})
_REGEX_MIN_SEG = re.compile(r"^\s*([\d\.]+)\s*min\s*(\d+)\s*seg\s*$", re.IGNORECASE)
_REGEX_MILHAR_PTBR = re.compile(r"^[+-]?[1-9]\d{0,2}(?:\.\d{3})+$")
_REGEX_MILHAR_EN = re.compile(r"^[+-]?[1-9]\d{0,2}(?:,\d{3})+$")


def _normalizar_texto_numerico(valor: str) -> str | None:
    texto = valor.strip()
    if texto.lower() in _VALORES_VAZIOS:
        return None

    # Formato Vonix '5.50% 952' ou '5.50 % 952': usa apenas o valor absoluto final.
    tokens = texto.split()
    if len(tokens) > 1 and ("%" in tokens[0] or (len(tokens) > 2 and tokens[1] == "%")):
        texto = tokens[-1]

    texto = texto.rstrip("%").strip()
    if texto.lower() in _VALORES_VAZIOS:
        return None

    if "." in texto and "," in texto:
        if texto.rfind(",") > texto.rfind("."):
            texto = texto.replace(".", "").replace(",", ".")
        else:
            texto = texto.replace(",", "")
    elif "," in texto:
        if _REGEX_MILHAR_EN.match(texto):
            texto = texto.replace(",", "")
        else:
            texto = texto.replace(",", ".")
    elif _REGEX_MILHAR_PTBR.match(texto):
        texto = texto.replace(".", "")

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


def parse_int_ptbr(texto: str, default: int = 0) -> int:
    limpo = (texto or "").strip().replace(".", "")
    return parse_int_seguro(limpo, default=default) if limpo else default


def parse_decimal_ptbr(texto: str, default: Decimal = Decimal("0.00")) -> Decimal:
    bruto = (texto or "").strip()
    if not bruto or bruto.lower() in _VALORES_VAZIOS:
        return default
    bruto = re.sub(r"(?i)^r\$\s*", "", bruto).strip()
    if not bruto or bruto.lower() in _VALORES_VAZIOS:
        return default
    limpo = bruto.replace(".", "").replace(",", ".")
    try:
        valor = Decimal(limpo)
        if not valor.is_finite():
            return default
        return valor.quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
    except InvalidOperation:
        return default


def parse_duracao_min_seg(texto: str) -> int | None:
    match = _REGEX_MIN_SEG.match(texto or "")
    if not match:
        return None
    minutos = parse_int_ptbr(match.group(1))
    segundos = parse_int_seguro(match.group(2))
    return minutos * 60 + segundos


def segundos_para_minutos_decimal(total_segundos: int) -> Decimal:
    return (Decimal(total_segundos) / Decimal(60)).quantize(
        Decimal("0.01"), rounding=ROUND_HALF_UP
    )


def extrair_inteiro_digitos(texto: str) -> int | None:
    digitos = re.sub(r"\D", "", texto or "")
    return parse_int_seguro(digitos) if digitos else None
