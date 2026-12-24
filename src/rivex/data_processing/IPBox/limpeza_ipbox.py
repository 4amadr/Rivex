from __future__ import annotations

import re
import unicodedata
from dataclasses import dataclass
from datetime import date
from html import unescape
from typing import Any

from bs4 import BeautifulSoup

from src.rivex.domain.registros import (
    HORA_FIM_FUNCIONAMENTO,
    HORA_INICIO_FUNCIONAMENTO,
    ChamadaHoraRegistro,
    ClienteRegistro,
    OperadorRegistro,
)
from src.rivex.utils.beautiful_soup_utils.beautiful_soup_utils import (
    extrair_opcao_selecionada_html,
    parsear_html,
)
from src.rivex.utils.infra_utils.parsers import parse_float_seguro, parse_int_seguro


@dataclass(frozen=True)
class DadosConfigFila:
    """Value Object imutável com os dados consolidados da configuração de uma fila IPBox."""

    operacao: str
    agressividade: float
    rota: str | None
    operadores: tuple[str, ...]


def limpar_nome_cliente(nome: str) -> str:
    return unescape(nome or "").split(" - ", 1)[0].strip()


def normalizar_nome_comparacao(nome: str) -> str:
    texto = unicodedata.normalize("NFD", unescape(nome or ""))
    sem_acento = "".join(c for c in texto if unicodedata.category(c) != "Mn")
    return re.sub(r"\s+", " ", sem_acento).strip().lower()


class LimpezaIpbox:
    def __init__(self) -> None:
        self.filas_ativas_normalizadas: dict[str, str] = {}

    def _soup(self, conteudo: Any) -> BeautifulSoup:
        return conteudo if isinstance(conteudo, BeautifulSoup) else parsear_html(conteudo)

    def construir_mapa_filas_normalizadas(
        self,
        filas: list[dict[str, str]] | list[str],
    ) -> dict[str, str]:
        """Constrói mapa em memória ``{nome_normalizado: nome_original}`` para busca O(1)."""
        mapa: dict[str, str] = {}
        for item in filas:
            nome = item.get("nome_fila", "") if isinstance(item, dict) else str(item)
            nome_limpo = (nome or "").strip()
            if not nome_limpo:
                continue
            chave = normalizar_nome_comparacao(limpar_nome_cliente(nome_limpo))
            if chave:
                mapa[chave] = nome_limpo
        self.filas_ativas_normalizadas = mapa
        return mapa

    def filtrar_filas_ativas(self, filas: list[dict[str, str]]) -> list[dict[str, str]]:
        ativas: list[dict[str, str]] = []
        for fila in filas:
            nome = (fila.get("nome_fila") or "").strip()
            nome_norm = normalizar_nome_comparacao(nome)
            if not nome or "teste" in nome_norm or nome_norm == "disponivel":
                continue
            ativas.append({"id_fila": fila["id_fila"], "nome_fila": nome})
        self.construir_mapa_filas_normalizadas(ativas)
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
        valor = extrair_opcao_selecionada_html(soup, "obj_fila_valor_overdial")
        return parse_float_seguro(valor, default=0.0)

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

    def extrair_config_fila(
        self,
        edit_fila_soup: BeautifulSoup | Any,
        fallback_operacao: str = "",
    ) -> DadosConfigFila:
        """Consolida operação, agressividade, rota e operadores a partir de um único BeautifulSoup."""
        soup = self._soup(edit_fila_soup)
        return DadosConfigFila(
            operacao=self.extrair_operacao_html(soup, fallback=fallback_operacao),
            agressividade=self.extrair_agressividade_html(soup),
            rota=self.extrair_rota_html(soup),
            operadores=tuple(self.extrair_operadores_html(soup)),
        )

    def extrair_chamadas_json(self, chamadas_json: dict[str, Any] | None) -> dict[str, int]:
        dados = (chamadas_json or {}).get("data") if isinstance(chamadas_json, dict) else None
        resultado = dados.get("resultado") if isinstance(dados, dict) else None
        if not isinstance(resultado, dict):
            resultado = {}

        def _qtd(chave: str) -> int:
            bloco = resultado.get(chave)
            return parse_int_seguro(bloco.get("qtd"), default=0) if isinstance(bloco, dict) else 0

        ocupado = _qtd("OCUPADO")
        sem_resposta = _qtd("SEM_RESPOSTA")
        desconhecido = _qtd("DESCONHECIDO")
        return {
            "totais": _qtd("total"),
            "aceitas": _qtd("ATENDIDO"),
            "recusadas": ocupado + sem_resposta + desconhecido,
            "abandonadas": _qtd("CONGESTIONADO"),
        }

    def extrair_chamadas_por_hora_json(
        self,
        chamadas_por_hora_json: dict[int, dict[str, Any]] | None,
        cliente_reg: ClienteRegistro,
        hora_inicio: int = HORA_INICIO_FUNCIONAMENTO,
        hora_fim: int = HORA_FIM_FUNCIONAMENTO,
    ) -> list[ChamadaHoraRegistro]:
        """Converte o mapa ``{hora: json_getTA1}`` em registros horários canônicos (09h–17h)."""
        mapa = chamadas_por_hora_json or {}
        registros: list[ChamadaHoraRegistro] = []
        for hora in range(hora_inicio, hora_fim):
            metricas = self.extrair_chamadas_json(mapa.get(hora))
            registros.append(
                ChamadaHoraRegistro(
                    id=cliente_reg.id,
                    discador="IPBox",
                    tech=cliente_reg.tech,
                    cliente=cliente_reg.cliente,
                    data=cliente_reg.data,
                    hora=hora,
                    chamadas=metricas["totais"],
                    aceitas=metricas["aceitas"],
                    recusadas=metricas["recusadas"],
                    abandonadas=metricas["abandonadas"],
                    rota_cliente=cliente_reg.rota_cliente,
                )
            )
        return registros

    def extrair_agentes_json(
        self,
        agentes_json: dict[str, Any] | None,
        cliente_reg: ClienteRegistro,
        data_ref: date,
        filas_ativas_normalizadas: dict[str, str] | set[str] | None = None,
    ) -> list[OperadorRegistro]:
        cliente_norm = normalizar_nome_comparacao(limpar_nome_cliente(cliente_reg.cliente))
        mapa_filas = (
            filas_ativas_normalizadas
            if filas_ativas_normalizadas is not None
            else (self.filas_ativas_normalizadas or {cliente_norm: cliente_reg.cliente})
        )
        if cliente_norm not in mapa_filas:
            return []

        registros: list[OperadorRegistro] = []
        cache_times_norm: dict[str, str] = {}

        lista_agentes = (agentes_json or {}).get("data") if isinstance(agentes_json, dict) else None
        if not isinstance(lista_agentes, list):
            return []

        for agente in lista_agentes:
            if not isinstance(agente, dict):
                continue
            nome_agente = (agente.get("agente") or "").strip()
            if not nome_agente or nome_agente == "TOTAIS":
                continue
            times = agente.get("times") or []
            if not times:
                continue

            pertence_ao_cliente = False
            for fila_agente in times:
                if not fila_agente:
                    continue
                chave_bruta = str(fila_agente)
                fila_norm = cache_times_norm.get(chave_bruta)
                if fila_norm is None:
                    fila_norm = normalizar_nome_comparacao(limpar_nome_cliente(chave_bruta))
                    cache_times_norm[chave_bruta] = fila_norm
                if fila_norm in mapa_filas and fila_norm == cliente_norm:
                    pertence_ao_cliente = True
                    break

            if not pertence_ao_cliente:
                continue

            qtd = parse_int_seguro(agente.get("atendimentos"), default=0)
            operador_id_bruto = agente.get("id") or agente.get("codigo")
            operador_id = str(operador_id_bruto).strip() if operador_id_bruto is not None else None
            registros.append(
                OperadorRegistro(
                    id=cliente_reg.id,
                    discador="IPBox",
                    cliente=cliente_reg.cliente,
                    data=data_ref,
                    nome_operador=nome_agente,
                    chamada_aceita=qtd,
                    operador_id=operador_id or None,
                )
            )

        return registros

    def empacotar_cliente(
        self,
        cliente_id: int,
        equipe: str,
        data_ref: date,
        chamadas_json: dict[str, Any] | None,
        edit_fila_html: Any = None,
        config_fila: DadosConfigFila | None = None,
    ) -> ClienteRegistro:
        chamadas = self.extrair_chamadas_json(chamadas_json)
        config = (
            config_fila
            if config_fila is not None
            else self.extrair_config_fila(self._soup(edit_fila_html), fallback_operacao=equipe)
        )
        return ClienteRegistro(
            id=cliente_id,
            discador="IPBox",
            cliente=equipe,
            data=data_ref,
            chamadas=chamadas["totais"],
            aceitas=chamadas["aceitas"],
            recusadas=chamadas["recusadas"],
            abandonadas=chamadas["abandonadas"],
            agressividade=config.agressividade,
            operadores_contratados=len(config.operadores),
            rota_cliente=config.rota,
        )

    def transformar(
        self,
        dados_brutos: dict[str, Any],
        data_ref: date,
    ) -> tuple[ClienteRegistro, list[OperadorRegistro]]:
        """Contrato canônico ``TransformerProtocol`` para o discador IPBox."""
        cliente_reg = self.empacotar_cliente(
            cliente_id=dados_brutos["cliente_id"],
            equipe=dados_brutos["equipe"],
            data_ref=data_ref,
            chamadas_json=dados_brutos.get("chamadas_json"),
            edit_fila_html=dados_brutos.get("edit_fila_html"),
            config_fila=dados_brutos.get("config_fila"),
        )
        agentes = self.extrair_agentes_json(
            agentes_json=dados_brutos.get("agentes_json"),
            cliente_reg=cliente_reg,
            data_ref=data_ref,
            filas_ativas_normalizadas=dados_brutos.get("filas_ativas_normalizadas"),
        )
        if not agentes:
            agentes = [
                OperadorRegistro(
                    id=cliente_reg.id,
                    discador="IPBox",
                    cliente=cliente_reg.cliente,
                    data=data_ref,
                    nome_operador="sem agentes",
                    chamada_aceita=0,
                    operador_id=None,
                )
            ]
        return cliente_reg, agentes
