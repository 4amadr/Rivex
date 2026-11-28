from __future__ import annotations

import re
import unicodedata
from datetime import date
from html import unescape
from typing import Any

from bs4 import BeautifulSoup

from src.rivex.domain.registros import ClienteRegistro, OperadorRegistro
from src.rivex.utils.beautiful_soup_utils.beautiful_soup_utils import (
    extrair_opcao_selecionada_html,
    parsear_html,
)


def limpar_nome_cliente(nome: str) -> str:
    return unescape(nome or "").split(" - ", 1)[0].strip()


def normalizar_nome_comparacao(nome: str) -> str:
    texto = unicodedata.normalize("NFD", unescape(nome or ""))
    sem_acento = "".join(c for c in texto if unicodedata.category(c) != "Mn")
    return re.sub(r"\s+", " ", sem_acento).strip().lower()


class LimpezaIpbox:
    def _soup(self, conteudo: Any) -> BeautifulSoup:
        return conteudo if isinstance(conteudo, BeautifulSoup) else parsear_html(conteudo)

    def filtrar_filas_ativas(self, filas: list[dict[str, str]]) -> list[dict[str, str]]:
        ativas: list[dict[str, str]] = []
        for fila in filas:
            nome = (fila.get("nome_fila") or "").strip()
            nome_lower = nome.lower()
            if not nome or "teste" in nome_lower or nome_lower == "disponivel":
                continue
            ativas.append({"id_fila": fila["id_fila"], "nome_fila": nome})
        return ativas

    def extrair_operacao_html(self, edit_fila_html: Any, fallback: str = "") -> str:
        soup = self._soup(edit_fila_html)
        select = soup.find("select", attrs={"name": "obj_fila_cc_operacao_id"})
        if select is not None:
            opcao = select.find("option", selected=True)
            if opcao is not None:
                texto = opcao.get_text(" ", strip=True)
                if texto:
                    return texto
        return fallback.strip()

    def extrair_agressividade_html(self, edit_fila_html: Any) -> float:
        soup = self._soup(edit_fila_html)
        valor = extrair_opcao_selecionada_html(soup, "obj_fila_valor_overdial").replace(",", ".")
        return float(valor) if valor else 0.0

    def extrair_rota_html(self, edit_fila_html: Any) -> str | None:
        soup = self._soup(edit_fila_html)
        rota = extrair_opcao_selecionada_html(soup, "obj_fila_canal_dialer")
        return rota or None

    def extrair_operadores_html(self, edit_fila_html: Any) -> list[str]:
        soup = self._soup(edit_fila_html)
        container = soup.find(id="gridUsuarios") or soup.find(id="intGridUsuarios")
        if container is None:
            return []

        operadores: list[str] = []
        for tabela in container.find_all("table", class_="grid"):
            for linha in tabela.find_all("tr", class_=["linha1", "linha2"]):
                colunas = linha.find_all("td")
                if len(colunas) >= 2 and colunas[1].get_text(strip=True).lower() == "agente":
                    operadores.append(colunas[0].get_text(strip=True))
        return list(dict.fromkeys(operadores))

    def extrair_chamadas_json(self, chamadas_json: dict[str, Any] | None) -> dict[str, int]:
        resultado = (chamadas_json or {}).get("data", {}).get("resultado", {})
        ocupado = int(resultado.get("OCUPADO", {}).get("qtd", 0) or 0)
        sem_resposta = int(resultado.get("SEM_RESPOSTA", {}).get("qtd", 0) or 0)
        desconhecido = int(resultado.get("DESCONHECIDO", {}).get("qtd", 0) or 0)
        return {
            "totais": int(resultado.get("total", {}).get("qtd", 0) or 0),
            "aceitas": int(resultado.get("ATENDIDO", {}).get("qtd", 0) or 0),
            "recusadas": ocupado + sem_resposta + desconhecido,
            "abandonadas": int(resultado.get("CONGESTIONADO", {}).get("qtd", 0) or 0),
        }

    def extrair_agentes_json(
        self,
        agentes_json: dict[str, Any] | None,
        cliente_reg: ClienteRegistro,
        data_ref: date,
    ) -> list[OperadorRegistro]:
        cliente_norm = normalizar_nome_comparacao(limpar_nome_cliente(cliente_reg.cliente))
        registros: list[OperadorRegistro] = []

        for agente in (agentes_json or {}).get("data", []):
            nome_agente = (agente.get("agente") or "").strip()
            if not nome_agente or nome_agente == "TOTAIS":
                continue
            times = agente.get("times") or []
            if not times:
                continue
            if normalizar_nome_comparacao(limpar_nome_cliente(times[0])) != cliente_norm:
                continue

            atendimentos = agente.get("atendimentos")
            qtd = 0 if atendimentos in (None, "-") else int(atendimentos)
            registros.append(
                OperadorRegistro(
                    id=cliente_reg.id,
                    discador="IPBox",
                    cliente=cliente_reg.cliente,
                    data=data_ref,
                    nome_operador=nome_agente,
                    chamada_aceita=qtd,
                )
            )

        return registros

    def empacotar_cliente(
        self,
        cliente_id: int,
        equipe: str,
        data_ref: date,
        chamadas_json: dict[str, Any] | None,
        edit_fila_html: Any,
    ) -> ClienteRegistro:
        chamadas = self.extrair_chamadas_json(chamadas_json)
        operadores = self.extrair_operadores_html(edit_fila_html)
        return ClienteRegistro(
            id=cliente_id,
            discador="IPBox",
            cliente=equipe,
            data=data_ref,
            chamadas=chamadas["totais"],
            aceitas=chamadas["aceitas"],
            recusadas=chamadas["recusadas"],
            abandonadas=chamadas["abandonadas"],
            agressividade=self.extrair_agressividade_html(edit_fila_html),
            operadores_contratados=len(operadores),
            rota_cliente=self.extrair_rota_html(edit_fila_html),
        )
