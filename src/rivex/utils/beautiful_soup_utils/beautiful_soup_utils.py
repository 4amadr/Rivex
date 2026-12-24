from __future__ import annotations

import csv
import io
import re
from collections import Counter
from datetime import date
from typing import Any

from bs4 import BeautifulSoup

from src.rivex.domain.exceptions import ErroValidacaoResposta
from src.rivex.utils.infra_utils.parsers import parse_int_seguro


def parsear_html(conteudo: Any) -> BeautifulSoup:
    """Converte uma resposta HTTP ou string HTML em um objeto BeautifulSoup."""
    texto = conteudo.text if hasattr(conteudo, "text") else conteudo
    if not isinstance(texto, str):
        texto = ""
    return BeautifulSoup(texto, "html.parser")


def extrair_filas_html(soup: BeautifulSoup) -> list[dict[str, str]]:
    """Extrai todas as filas (id e nome) presentes no HTML de /admin/queues."""
    filas: list[dict[str, str]] = []
    menu = soup.find("ul", id="queues_menu")

    if menu is not None:
        for inp in menu.find_all("input", attrs={"name": "queue_id[]"}):
            queue_id = str(inp.get("value") or "").strip()
            nome = inp.parent.get_text(" ", strip=True) if inp.parent else ""
            if queue_id:
                filas.append({"id": queue_id, "nome": nome})
        return filas

    for row in soup.find_all("tr", id=lambda x: x and x.startswith("queue_")):
        queue_id = str(row["id"]).replace("queue_", "", 1).strip()
        primeira_celula = row.find("td")
        nome = primeira_celula.get_text(" ", strip=True) if primeira_celula else ""
        if queue_id:
            filas.append({"id": queue_id, "nome": nome})

    return filas


def extrair_valor_input_html(soup: BeautifulSoup, element_id: str) -> str:
    """Extrai o atributo ``value`` de um elemento ``input`` pelo ``id``."""
    elemento = soup.find("input", id=element_id)
    if elemento is None:
        return ""
    return str(elemento.get("value") or "").strip()


def extrair_opcao_selecionada_html(soup: BeautifulSoup, select_id: str) -> str:
    """Extrai o texto da opção selecionada em um ``select`` pelo ``id``."""
    select = soup.find("select", id=select_id)
    if select is None:
        return ""
    opcao = select.find("option", selected=True)
    if opcao is None:
        return ""
    return opcao.get_text(" ", strip=True)


def _extrair_inteiro_celula(texto: str) -> int:
    """Extrai a quantidade inteira de células como ``'17297'`` ou ``'5.50% 952'``."""
    return parse_int_seguro(texto, default=0)


def extrair_total_chamadas_filtro_html(conteudo: Any) -> int:
    """Extrai o total de chamadas retornado pela tela filtrada ``/calls`` do Vonix."""
    texto = conteudo.text if hasattr(conteudo, "text") else str(conteudo or "")
    for padrao in (
        r"\bcall_count\s*=\s*(\d+)",
        r"total\s+de:\s*([0-9.,]+)",
        r"Chamadas\s+Encontradas\s*\(\s*([0-9.,]+)\s*\)",
    ):
        match = re.search(padrao, texto, flags=re.IGNORECASE)
        if match:
            return parse_int_seguro(match.group(1), default=0)
    raise ErroValidacaoResposta(
        "Total de chamadas não encontrado no HTML retornado pelo endpoint /calls do Vonix."
    )


def extrair_chamadas_automaticas_html(
    soup: BeautifulSoup,
    data_ref: date | None = None,
) -> dict[str, int]:
    """Extrai totais, aceitas, recusadas e abandonadas do bloco de chamadas automáticas para ``data_ref``."""
    resultado = {
        "totais": 0,
        "aceitas": 0,
        "recusadas": 0,
        "abandonadas": 0,
    }
    tabela = soup.find("table", class_="grid") or soup.find("table")
    if tabela is None:
        return resultado

    mapa_metricas = {
        "total": "totais",
        "completadas": "aceitas",
        "descartadas": "recusadas",
        "abandonadas": "abandonadas",
    }

    alvo_hoje = data_ref is None or data_ref == date.today()
    prefixo_data = data_ref.strftime("%d/%m") if data_ref is not None else ""
    col_idx: int | None = 1 if alvo_hoje else None
    em_automaticas = False

    for tr in tabela.find_all("tr"):
        celulas = [c.get_text(" ", strip=True) for c in tr.find_all(["th", "td"])]
        if not celulas:
            continue

        if celulas[0] == "" and len(celulas) >= 2 and "hoje" in celulas[1].lower():
            if not alvo_hoje:
                col_idx = None
                for idx, titulo in enumerate(celulas[1:], start=1):
                    if titulo.startswith(prefixo_data):
                        col_idx = idx
                        break
                if col_idx is None:
                    raise ErroValidacaoResposta(
                        f"Coluna da data {prefixo_data} não encontrada no cabeçalho de chamadas "
                        f"automáticas do Vonix (colunas disponíveis: {celulas[1:]})."
                    )
            continue

        cabecalho = celulas[0].lower()
        if "parametros de qualidade" in cabecalho:
            em_automaticas = "automáticas" in cabecalho or "automaticas" in cabecalho
            continue

        if not em_automaticas or col_idx is None:
            continue

        chave_destino = mapa_metricas.get(cabecalho)
        if chave_destino and len(celulas) > col_idx:
            resultado[chave_destino] = _extrair_inteiro_celula(celulas[col_idx])

    return resultado


def extrair_operadores_ativos_html(soup: BeautifulSoup) -> list[dict[str, str]]:
    """Extrai operadores ativos (``Último Login == 'Logado'``) do HTML de ``/admin/agents``.

    Retorna lista com ``matricula`` (PK), ``nome_operador`` e ``fila``.
    """
    tabela = soup.find("table", class_="grid") or soup.find("table")
    if tabela is None:
        return []

    operadores: list[dict[str, str]] = []
    matriculas_vistas: set[str] = set()

    for tr in tabela.find_all("tr"):
        celulas = [td.get_text(" ", strip=True) for td in tr.find_all("td")]
        if len(celulas) < 5:
            continue

        nome_operador = celulas[1].strip()
        matricula = celulas[2].strip()
        ultimo_login = celulas[3].strip().lower()
        fila = celulas[4].strip()

        if ultimo_login != "logado":
            continue
        if not matricula or matricula in matriculas_vistas:
            continue

        matriculas_vistas.add(matricula)
        operadores.append(
            {
                "matricula": matricula,
                "nome_operador": nome_operador,
                "fila": fila,
            }
        )

    return operadores


def extrair_chamadas_operadores_csv(conteudo: Any) -> list[dict[str, Any]]:
    """Extrai chamadas completadas por operador a partir do CSV exportado de ``/calls?to_csv=1``."""
    texto = conteudo.text if hasattr(conteudo, "text") else str(conteudo or "")
    texto = texto.lstrip("\ufeff").strip()
    if not texto:
        return []

    leitor = csv.DictReader(io.StringIO(texto), delimiter=";")
    if not leitor.fieldnames:
        return []

    coluna_agente = next(
        (campo for campo in leitor.fieldnames if campo and campo.strip().lower() == "agente"),
        None,
    )
    if coluna_agente is None:
        return []

    contagem: Counter[str] = Counter()
    for linha in leitor:
        bruto = str(linha.get(coluna_agente) or "").strip()
        if not bruto or bruto == "-":
            continue
        nome_limpo = re.sub(r"\s*\(\d+\)\s*$", "", bruto).strip()
        if not nome_limpo or nome_limpo.lower() == "sem agentes":
            continue
        contagem[nome_limpo] += 1

    return [
        {"nome_agente": nome, "chamadas_agente": total}
        for nome, total in contagem.items()
        if total > 0
    ]


def extrair_chamadas_por_hora_csv(
    conteudo: Any,
    hora_inicio: int = 9,
    hora_fim: int = 18,
) -> dict[int, dict[str, int]]:
    """Agrega chamadas automáticas por faixa horária a partir do CSV de ``/calls?to_csv=1``."""
    buckets: dict[int, dict[str, int]] = {
        h: {"totais": 0, "aceitas": 0, "recusadas": 0, "abandonadas": 0}
        for h in range(hora_inicio, hora_fim)
    }
    texto = conteudo.text if hasattr(conteudo, "text") else str(conteudo or "")
    texto = texto.lstrip("\ufeff").strip()
    if not texto:
        return buckets

    leitor = csv.DictReader(io.StringIO(texto), delimiter=";")
    if not leitor.fieldnames:
        return buckets

    col_data = next(
        (c for c in leitor.fieldnames if c and c.strip().lower() == "data"),
        None,
    )
    col_status = next(
        (c for c in leitor.fieldnames if c and c.strip().lower() == "status"),
        None,
    )
    if col_data is None or col_status is None:
        return buckets

    for linha in leitor:
        data_bruta = str(linha.get(col_data) or "").strip()
        match_hora = re.search(r"\b(\d{1,2}):\d{2}(?::\d{2})?\b", data_bruta)
        if not match_hora:
            continue
        hora = parse_int_seguro(match_hora.group(1), default=-1)
        if hora not in buckets:
            continue

        status = str(linha.get(col_status) or "").strip().lower()
        if not status:
            continue

        if status.startswith("completada"):
            buckets[hora]["aceitas"] += 1
        elif status.startswith("abandonada"):
            buckets[hora]["abandonadas"] += 1
        else:
            buckets[hora]["recusadas"] += 1
        buckets[hora]["totais"] += 1

    return buckets


def extrair_chamadas_operadores_html(
    soup: BeautifulSoup,
    data_ref: date | None = None,
) -> list[dict[str, Any]]:
    """Extrai chamadas por operador (Ativo + Receptivo) do HTML de ``/overview/agents`` para ``data_ref``."""
    tabela = soup.find("table", class_="grid") or soup.find("table")
    if tabela is None:
        return []

    alvo_hoje = data_ref is None or data_ref == date.today()
    prefixo_data = data_ref.strftime("%d/%m") if data_ref is not None else ""
    col_idx: int | None = 1 if alvo_hoje else None

    chamadas_por_agente: dict[str, int] = {}
    agente_atual: str | None = None

    for tr in tabela.find_all("tr"):
        celulas = [c.get_text(" ", strip=True) for c in tr.find_all(["th", "td"])]
        if not celulas:
            continue

        primeiro_lower = celulas[0].lower()
        if primeiro_lower in ("indicador", "") and len(celulas) >= 2 and "hoje" in celulas[1].lower():
            if not alvo_hoje:
                col_idx = None
                for idx, titulo in enumerate(celulas[1:], start=1):
                    if titulo.startswith(prefixo_data):
                        col_idx = idx
                        break
                if col_idx is None:
                    raise ErroValidacaoResposta(
                        f"Coluna da data {prefixo_data} não encontrada no cabeçalho de chamadas "
                        f"por operador do Vonix (colunas disponíveis: {celulas[1:]})."
                    )
            continue

        if len(celulas) == 1 and tr.find("th") is not None:
            nome = celulas[0].strip()
            if not nome or nome.lower() in ("média geral", "media geral"):
                agente_atual = None
            else:
                agente_atual = nome
                chamadas_por_agente.setdefault(agente_atual, 0)
            continue

        if agente_atual is None or col_idx is None:
            continue

        if primeiro_lower in ("ativo", "receptivo") and len(celulas) > col_idx:
            chamadas_por_agente[agente_atual] += _extrair_inteiro_celula(celulas[col_idx])

    return [
        {"nome_agente": nome, "chamadas_agente": total}
        for nome, total in chamadas_por_agente.items()
        if total > 0
    ]
