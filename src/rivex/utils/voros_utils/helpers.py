from __future__ import annotations

import re
from decimal import Decimal, ROUND_HALF_UP
from typing import Any

import requests

from src.rivex.utils.beautiful_soup_utils.beautiful_soup_utils import parsear_html
from src.rivex.utils.infra_utils.parsers import parse_decimal_ptbr

_RE_CAMPO_SENHA = re.compile(r'<input[^>]+type=["\']?password', re.IGNORECASE)
_RE_SESSAO_EXPIRADA = re.compile(
    r"sess[aã]o\s+expirada|fa[çc]a\s+(o\s+)?login|acesso\s+negado",
    re.IGNORECASE,
)
_RE_TOTAL_REGISTROS = re.compile(r"Registros\s+\d+\s*-\s*\d+\s+de\s+(\d+)", re.IGNORECASE)
_RE_DURACAO_TOTAL = re.compile(r"Dura[çc][aã]o\s+Total\s*:\s*([^\n(]+)", re.IGNORECASE)
_RE_CONSUMO_TOTAL = re.compile(r"Consumo\s+Total\s*:\s*R\$\s*([\d.,]+)", re.IGNORECASE)
_RE_UNIDADE_TEMPO = re.compile(r"(\d+)\s*(dia|hora|minuto|segundo)s?", re.IGNORECASE)
_PESO_SEGUNDOS: dict[str, int] = {
    "dia": 86400,
    "hora": 3600,
    "minuto": 60,
    "segundo": 1,
}


def limpar_token(token: str | None) -> str:
    return (token or "").strip().strip('"').strip("'")


def mascarar_token(token: str) -> str:
    limpo = limpar_token(token)
    if len(limpo) <= 8:
        return "****"
    return f"{limpo[:4]}...{limpo[-4:]}"


def montar_url_voros(url_base: str, pagina: str) -> str:
    return f"{url_base.rstrip('/')}/{pagina.lstrip('/')}"


def extrair_tabelas_html(html: str) -> list[list[dict[str, str]]]:
    soup = parsear_html(html)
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


def extrair_primeira_tabela_html(html: str) -> list[dict[str, str]]:
    tabelas = extrair_tabelas_html(html)
    return tabelas[0] if tabelas else []


def extrair_linhas_voip(contas: list[dict[str, str]]) -> list[str]:
    return [c["Num. Taho"] for c in contas if c.get("Num. Taho")]


def extrair_cookie_rotacionado(resp: requests.Response, token_atual: str) -> str | None:
    for r in [*(getattr(resp, "history", None) or []), resp]:
        cookies = getattr(r, "cookies", None)
        if not cookies:
            continue
        novo = cookies.get("PHPSESSID")
        if novo and novo != token_atual:
            return novo
    return None


def verificar_sessao_ativa(
    resp: requests.Response,
    exigir_linhas_index: bool = False,
) -> tuple[bool, str]:
    status = getattr(resp, "status_code", 0)
    if status >= 400:
        return False, f"HTTP {status}"

    url_final = (getattr(resp, "url", "") or "").lower()
    if "login" in url_final or "/contaonline/app/" not in url_final:
        return False, "redirecionado para fora de /contaonline/app/"

    html = getattr(resp, "text", "") or ""
    if _RE_CAMPO_SENHA.search(html):
        return False, "campo de senha detectado no HTML"
    if _RE_SESSAO_EXPIRADA.search(html):
        return False, "mensagem de sessão expirada no HTML"

    if exigir_linhas_index:
        # Portal retorna pagina publica TAHO com HTTP 200 quando PHPSESSID expira.
        if "TAHO :: Telefonia via Internet" in html:
            return False, "página pública sem sessão autenticada (TAHO)"
        if not extrair_tabelas_html(html):
            return False, "tabela de contas vazia no index.php"

    return True, "OK"


def extrair_resumo_conta_detalhada(html: str) -> dict[str, Any] | None:
    """Extrai total de chamadas, duracao em segundos e consumo do HTML de popup_conta.php."""
    soup = parsear_html(html)
    for tabela in soup.find_all("table"):
        tabela.decompose()
    texto = "\n".join(linha.strip() for linha in soup.get_text("\n").splitlines() if linha.strip())

    if not texto or "nenhuma chamada encontrada" in texto.lower():
        return None

    m_reg = _RE_TOTAL_REGISTROS.search(texto)
    chamadas = int(m_reg.group(1)) if m_reg else 0
    if chamadas <= 0:
        return None

    tempo_segundos = 0
    m_dur = _RE_DURACAO_TOTAL.search(texto)
    if m_dur:
        for qtd, unidade in _RE_UNIDADE_TEMPO.findall(m_dur.group(1)):
            tempo_segundos += int(qtd) * _PESO_SEGUNDOS[unidade.lower()]

    m_custo = _RE_CONSUMO_TOTAL.search(texto)
    custo_bruto = parse_decimal_ptbr(m_custo.group(1)) if m_custo else Decimal("0.00")
    custo = custo_bruto.quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)

    return {
        "chamadas_tarifadas": chamadas,
        "tempo_total_segundos": tempo_segundos,
        "custo": custo,
    }
