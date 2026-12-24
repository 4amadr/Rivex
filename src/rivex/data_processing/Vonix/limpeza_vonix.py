from __future__ import annotations

from datetime import date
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
    extrair_chamadas_automaticas_html,
    extrair_chamadas_operadores_csv,
    extrair_chamadas_operadores_html,
    extrair_chamadas_por_hora_csv,
    extrair_filas_html,
    extrair_opcao_selecionada_html,
    extrair_operadores_ativos_html,
    extrair_total_chamadas_filtro_html,
    extrair_valor_input_html,
    parsear_html as _parsear_html_bs4,
)
from src.rivex.utils.infra_utils.parsers import parse_float_seguro


class LimpezaVonix:
    def parsear_html(self, conteudo: Any) -> BeautifulSoup:
        return _parsear_html_bs4(conteudo)

    def _garantir_soup(self, conteudo: Any) -> BeautifulSoup:
        return conteudo if isinstance(conteudo, BeautifulSoup) else self.parsear_html(conteudo)

    def listar_filas(self, conteudo: Any) -> list[dict[str, str]]:
        return extrair_filas_html(self._garantir_soup(conteudo))

    def filtrar_filas_disponiveis(self, conteudo: Any) -> list[str]:
        """Retorna IDs das filas disponíveis, excluindo manuais e prefixo Zz."""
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
        bruto = extrair_valor_input_html(soup, "dialer_dial_speed")
        return parse_float_seguro(bruto, default=0.0)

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
        """Extrai chamadas automáticas (totais, aceitas, recusadas, abandonadas).

        Aceita tanto o novo formato ``dict[str, Response|str]`` retornado pelo
        endpoint ``/calls`` (filtrado por status e data) quanto o HTML legado
        de ``/overview/calls``.
        """
        if isinstance(calls_conteudo, dict):
            chaves = ("totais", "aceitas", "recusadas", "abandonadas")
            return {
                chave: extrair_total_chamadas_filtro_html(calls_conteudo[chave])
                if chave in calls_conteudo and calls_conteudo[chave] is not None
                else 0
                for chave in chaves
            }
        soup = self._garantir_soup(calls_conteudo)
        return extrair_chamadas_automaticas_html(soup, data_ref=data_ref)

    def extrair_chamadas_operadores(
        self,
        agents_calls_conteudo: Any,
        data_ref: date | None = None,
    ) -> list[dict[str, Any]]:
        """Extrai a quantidade de chamadas por operador (CSV de ``/calls?to_csv=1`` ou HTML legado de ``/overview/agents``)."""
        if agents_calls_conteudo is None:
            return []
        texto = (
            agents_calls_conteudo.text
            if hasattr(agents_calls_conteudo, "text")
            else (agents_calls_conteudo if isinstance(agents_calls_conteudo, str) else "")
        )
        primeira_linha = texto.lstrip("\ufeff").splitlines()[0].strip().lower() if texto.strip() else ""
        colunas_csv = {col.strip().strip('"').strip("'") for col in primeira_linha.split(";")}
        if "agente" in colunas_csv and ";" in primeira_linha and "<table" not in primeira_linha:
            return extrair_chamadas_operadores_csv(texto)
        soup = self._garantir_soup(agents_calls_conteudo)
        return extrair_chamadas_operadores_html(soup, data_ref=data_ref)

    def gerar_silver_chamadas_operadores(
        self,
        equipe: str,
        agents_calls_conteudo: Any,
        cliente_id: int,
        tech: int = 0,
        data_ref: date | None = None,
    ) -> list[OperadorRegistro]:
        """Gera registros canônicos de chamadas por operador para ``dados_discador.chamadas_agente_vonix``."""
        ref_data = data_ref or date.today()
        operadores = self.extrair_chamadas_operadores(agents_calls_conteudo, data_ref=ref_data)
        return [
            OperadorRegistro(
                id=cliente_id,
                discador="Vonix",
                tech=tech,
                cliente=equipe,
                data=ref_data,
                nome_operador=op["nome_agente"],
                chamada_aceita=op["chamadas_agente"],
            )
            for op in operadores
        ]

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
    ) -> tuple[ClienteRegistro, list[OperadorRegistro]]:
        """Instancia e retorna diretamente ``(ClienteRegistro, list[OperadorRegistro])`` para um cliente Vonix."""
        ref_data = data_ref or date.today()
        soup_queue = self._garantir_soup(queue_edit_conteudo)
        nome_fila = self.extrair_nome_fila(soup_queue)
        agressividade = self.extrair_agressividade(soup_queue)
        rota = self.extrair_rota(soup_queue)
        ca = self.extrair_chamadas_automaticas(calls_conteudo, data_ref=ref_data)
        operadores_ativos = (
            [
                op
                for op in self.extrair_operadores_ativos(agents_conteudo, nome_fila=nome_fila)
                if (op.get("nome_operador") or "").strip()
            ]
            if nome_fila
            else []
        )

        kwargs_cliente: dict[str, Any] = {
            "discador": "Vonix",
            "cliente": equipe,
            "data": ref_data,
            "chamadas": ca["totais"],
            "aceitas": ca["aceitas"],
            "recusadas": ca["recusadas"],
            "abandonadas": ca["abandonadas"],
            "agressividade": agressividade,
            "operadores_contratados": len(operadores_ativos),
            "rota_cliente": rota,
        }
        if cliente_id is not None:
            kwargs_cliente["id"] = cliente_id

        cliente_reg = ClienteRegistro(**kwargs_cliente)
        operadores_reg = [
            OperadorRegistro(
                id=cliente_reg.id,
                discador="Vonix",
                cliente=op["fila"] or nome_fila or equipe,
                data=ref_data,
                nome_operador=op["nome_operador"],
                chamada_aceita=0,
                operador_id=op["matricula"],
            )
            for op in operadores_ativos
        ]
        return cliente_reg, operadores_reg

    def transformar(
        self,
        dados_brutos: dict[str, Any],
        data_ref: date,
    ) -> tuple[ClienteRegistro, list[OperadorRegistro]]:
        """Contrato canônico ``TransformerProtocol`` para o discador Vonix."""
        return self.gerar_silver_cliente(
            equipe=dados_brutos["equipe"],
            queue_edit_conteudo=dados_brutos.get("queue_edit"),
            calls_conteudo=dados_brutos.get("calls"),
            agents_conteudo=dados_brutos.get("agents"),
            cliente_id=dados_brutos.get("cliente_id"),
            data_ref=data_ref,
        )

    def gerar_silver_chamadas_por_hora(
        self,
        calls_hourly_csv: Any,
        cliente_reg: ClienteRegistro,
        hora_inicio: int = HORA_INICIO_FUNCIONAMENTO,
        hora_fim: int = HORA_FIM_FUNCIONAMENTO,
    ) -> list[ChamadaHoraRegistro]:
        """Gera registros horários (09h–17h) a partir do CSV filtrado de ``/calls?to_csv=1``."""
        buckets = extrair_chamadas_por_hora_csv(
            calls_hourly_csv,
            hora_inicio=hora_inicio,
            hora_fim=hora_fim,
        )
        return [
            ChamadaHoraRegistro(
                id=cliente_reg.id,
                discador="Vonix",
                tech=cliente_reg.tech,
                cliente=cliente_reg.cliente,
                data=cliente_reg.data,
                hora=hora,
                chamadas=buckets[hora]["totais"],
                aceitas=buckets[hora]["aceitas"],
                recusadas=buckets[hora]["recusadas"],
                abandonadas=buckets[hora]["abandonadas"],
                rota_cliente=cliente_reg.rota_cliente,
            )
            for hora in range(hora_inicio, hora_fim)
        ]
