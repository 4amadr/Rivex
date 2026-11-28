from __future__ import annotations

import os
from datetime import date
from typing import Any

from dotenv import load_dotenv

from src.rivex.data_processing.Vonix.limpeza_vonix import LimpezaVonix
from src.rivex.database.database_raw.raw_data import raw_vonix
from src.rivex.database.database_vonix.database_vonix import DatabaseVonix
from src.rivex.database.database_vonix.database_vonix_clientes import DatabaseClientesVonix
from src.rivex.domain.registros import ClienteRegistro, ResumoExecucao
from src.rivex.environments.discadores.vonix.fluxo_coleta import GetDadosVonix


class PipelineVonix:
    nome = "vonix"

    def __init__(self, url_base: str | None = None, settings: Any = None) -> None:
        load_dotenv()
        self.settings = settings
        base = url_base or os.getenv("URL_BASE_VONIX6") or ""
        self.get_dados = GetDadosVonix(base)
        self.config_vonix = self.get_dados.config_vonix
        self.limpeza = LimpezaVonix()

    def get_filas_raw(self):
        return self.config_vonix.fluxo_fila()

    def get_filas(self) -> list[str]:
        filas_raw = self.get_filas_raw()
        return self.limpeza.filtrar_filas_disponiveis(filas_raw)

    def coletar(self, equipe: str) -> dict[str, Any]:
        return self.get_dados.get_dados(equipe)

    def coletar_operadores_ativos(self, equipe: str | None = None):
        return self.get_dados.coletar_operadores_ativos(equipe)

    def carregar_raw(
        self,
        equipe: str,
        dados_raw: dict[str, Any],
        db_raw: raw_vonix | None = None,
    ) -> None:
        queue_edit_raw = dados_raw.get("queue_edit")
        calls_raw = dados_raw.get("calls")
        agents_raw = dados_raw.get("agents")

        if db_raw is not None:
            db_raw.enviar_cliente_raw(
                equipe=equipe,
                queue_edit_raw=queue_edit_raw,
                calls_raw=calls_raw,
            )
            db_raw.enviar_operador_raw(
                equipe=equipe,
                agents_raw=agents_raw,
            )
            return

        with raw_vonix() as db:
            db.enviar_cliente_raw(
                equipe=equipe,
                queue_edit_raw=queue_edit_raw,
                calls_raw=calls_raw,
            )
            db.enviar_operador_raw(
                equipe=equipe,
                agents_raw=agents_raw,
            )

    def carregar(self, dados_silver: dict[str, Any]) -> None:
        db = DatabaseVonix()
        try:
            db.db_vonix(dados_silver["cliente_registro"], dados_silver["operadores_registro"])
        finally:
            db.fechar_db_vonix()

    def gerar_silver(
        self,
        dados_raw_por_equipe: dict[str, dict[str, Any]],
        mapa_ids: dict[str, int] | None = None,
        data_ref: date | None = None,
    ) -> dict[str, dict[str, Any]]:
        """Gera a camada silver por cliente a partir dos dados raw coletados (sem ``tech``)."""
        ids = mapa_ids or {}
        silver: dict[str, dict[str, Any]] = {}
        for equipe, dados_raw in dados_raw_por_equipe.items():
            silver[equipe] = self.limpeza.gerar_silver_cliente(
                equipe=equipe,
                queue_edit_conteudo=dados_raw.get("queue_edit"),
                calls_conteudo=dados_raw.get("calls"),
                agents_conteudo=dados_raw.get("agents"),
                cliente_id=ids.get(equipe),
                data_ref=data_ref,
            )
        return silver

    def executar(
        self,
        data: date | None = None,
        persistir_raw: bool = True,
    ) -> ResumoExecucao:
        data_ref = data or date.today()
        filas_raw = self.get_filas_raw()
        lista_filas = self.limpeza.filtrar_filas_disponiveis(filas_raw)
        resultados: dict[str, dict[str, Any]] = {}
        falhas: list[str] = []

        if persistir_raw:
            with raw_vonix() as db_raw:
                db_raw.enviar_fila_raw(filas_raw, data_coleta=data_ref)
                for equipe in lista_filas:
                    try:
                        dados_raw = self.coletar(equipe)
                        self.carregar_raw(equipe=equipe, dados_raw=dados_raw, db_raw=db_raw)
                        resultados[equipe] = dados_raw
                    except Exception as erro:
                        falhas.append(f"{equipe}: coleta/raw ({erro})")
        else:
            for equipe in lista_filas:
                try:
                    resultados[equipe] = self.coletar(equipe)
                except Exception as erro:
                    falhas.append(f"{equipe}: coleta ({erro})")

        mapa_ids: dict[str, int] = {}
        silver = self.gerar_silver(resultados, data_ref=data_ref)

        db_clientes = DatabaseClientesVonix()
        try:
            for equipe, reg in silver.items():
                mapa_ids[equipe] = db_clientes.garantir_id_cliente(
                    equipe, reg.get("nome_fila")
                )
        finally:
            db_clientes.fechar()

        persistidos = 0
        db = DatabaseVonix()
        try:
            for equipe, reg in silver.items():
                try:
                    cliente_id = mapa_ids[equipe]
                    ca = reg["chamadas_automaticas"]
                    operadores = [
                        {
                            "matricula": op["matricula"],
                            "id": cliente_id,
                            "nome_operador": op["nome_operador"],
                            "fila": op["fila"],
                            "data": data_ref,
                        }
                        for op in (reg.get("operadores_ativos") or [])
                    ]
                    cliente_reg = ClienteRegistro(
                        id=cliente_id,
                        discador="Vonix",
                        cliente=equipe,
                        data=data_ref,
                        chamadas=ca["totais"],
                        aceitas=ca["aceitas"],
                        recusadas=ca["recusadas"],
                        abandonadas=ca["abandonadas"],
                        agressividade=reg["agressividade"],
                        operadores_contratados=len(operadores),
                        rota_cliente=reg.get("rota"),
                    )
                    db.db_vonix(cliente_reg, operadores)
                    persistidos += 1
                except Exception as erro:
                    falhas.append(f"{equipe}: load ({erro})")
        finally:
            db.fechar_db_vonix()

        return ResumoExecucao(
            pipeline=self.nome,
            total=len(lista_filas),
            persistidos=persistidos,
            falhas=falhas,
        )
