from __future__ import annotations

from datetime import date
from typing import Any

from bs4 import BeautifulSoup

from src.rivex.utils.beautiful_soup_utils.beautiful_soup_utils import (
    extrair_chamadas_automaticas_html,
    extrair_filas_html,
    extrair_opcao_selecionada_html,
    extrair_operadores_ativos_html,
    extrair_valor_input_html,
    parsear_html as _parsear_html_bs4,
)


class LimpezaVonix:
    def parsear_html(self, conteudo: Any) -> BeautifulSoup:
        """1 - Parseia a resposta ou string para BeautifulSoup."""
        return _parsear_html_bs4(conteudo)

    def _garantir_soup(self, conteudo: Any) -> BeautifulSoup:
        return conteudo if isinstance(conteudo, BeautifulSoup) else self.parsear_html(conteudo)

    def listar_filas(self, conteudo: Any) -> list[dict[str, str]]:
        """2 - Retorna a lista completa de filas extraídas do HTML."""
        return extrair_filas_html(self._garantir_soup(conteudo))

    def filtrar_filas_disponiveis(self, conteudo: Any) -> list[str]:
        """3 - Retorna apenas os IDs das filas disponíveis (sem manuais e sem ZzDisponivel/ZzInativado)."""
        filas = self.listar_filas(conteudo)
        disponiveis: list[str] = []

        for fila in filas:
            queue_id = fila["id"].strip()
            nome_lower = fila["nome"].strip().lower()
            id_lower = queue_id.lower()

            if nome_lower.startswith("zz") or id_lower.startswith("zz"):
                continue
            if "manual" in nome_lower or "manual" in id_lower:
                continue

            disponiveis.append(queue_id)

        return disponiveis

    def extrair_nome_fila(self, queue_edit_conteudo: Any) -> str:
        """Extrai o nome da fila a partir do HTML de ``/admin/queue_edit/{equipe}``."""
        soup = self._garantir_soup(queue_edit_conteudo)
        return extrair_valor_input_html(soup, "queue_name")

    def extrair_agressividade(self, queue_edit_conteudo: Any) -> float:
        """Extrai a agressividade (``dialer_dial_speed``) como ``float``."""
        soup = self._garantir_soup(queue_edit_conteudo)
        bruto = extrair_valor_input_html(soup, "dialer_dial_speed").replace(",", ".")
        if not bruto:
            return 0.0
        return float(bruto)

    def extrair_rota(self, queue_edit_conteudo: Any) -> str | None:
        """Extrai a rota de saída (``queue_lcr_profile_id``) selecionada."""
        soup = self._garantir_soup(queue_edit_conteudo)
        rota = extrair_opcao_selecionada_html(soup, "queue_lcr_profile_id")
        return rota or None

    def extrair_chamadas_automaticas(
        self,
        calls_conteudo: Any,
        data_ref: date | None = None,
    ) -> dict[str, int]:
        """Extrai apenas chamadas automáticas (totais, aceitas, recusadas, abandonadas), descartando manuais."""
        soup = self._garantir_soup(calls_conteudo)
        return extrair_chamadas_automaticas_html(soup, data_ref=data_ref)

    def extrair_operadores_ativos(
        self,
        agents_conteudo: Any,
        nome_fila: str | None = None,
    ) -> list[dict[str, str]]:
        """Limpa e retorna os operadores ativos (``matricula`` [PK], ``nome_operador``, ``fila``)."""
        if agents_conteudo is None:
            return []
        soup = self._garantir_soup(agents_conteudo)
        operadores = extrair_operadores_ativos_html(soup)

        if not nome_fila:
            return operadores

        alvo = nome_fila.strip().lower()
        filtrados: list[dict[str, str]] = []
        for op in operadores:
            filas_op = [f.strip().lower() for f in op["fila"].split(",") if f.strip()]
            if alvo in filas_op:
                filtrados.append(
                    {
                        "matricula": op["matricula"],
                        "nome_operador": op["nome_operador"],
                        "fila": nome_fila.strip(),
                    }
                )
        return filtrados

    def gerar_silver_cliente(
        self,
        equipe: str,
        queue_edit_conteudo: Any,
        calls_conteudo: Any,
        agents_conteudo: Any = None,
        cliente_id: int | None = None,
        data_ref: date | None = None,
    ) -> dict[str, Any]:
        """Centraliza a geração do registro silver de um cliente Vonix (sem ``tech``)."""
        nome_fila = self.extrair_nome_fila(queue_edit_conteudo)
        return {
            "id": cliente_id,
            "equipe": equipe,
            "nome_fila": nome_fila,
            "chamadas_automaticas": self.extrair_chamadas_automaticas(
                calls_conteudo, data_ref=data_ref
            ),
            "agressividade": self.extrair_agressividade(queue_edit_conteudo),
            "operadores_ativos": self.extrair_operadores_ativos(
                agents_conteudo, nome_fila=nome_fila
            ),
            "rota": self.extrair_rota(queue_edit_conteudo),
        }
