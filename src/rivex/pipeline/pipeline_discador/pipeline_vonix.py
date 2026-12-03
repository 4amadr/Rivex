from __future__ import annotations

import os
from datetime import date
from typing import Any

from dotenv import load_dotenv

from src.rivex.data_processing.Vonix.limpeza_vonix import LimpezaVonix
from src.rivex.database.config_database import conexao_rivex
from src.rivex.database.database_raw.raw_data import raw_vonix
from src.rivex.database.database_vonix.database_vonix import DatabaseVonix
from src.rivex.database.database_vonix.database_vonix_clientes import DatabaseClientesVonix
from src.rivex.domain.exceptions import ErroValidacaoResposta
from src.rivex.domain.registros import (
    ClienteRegistro,
    OperadorRegistro,
    ResultadoExtracao,
    ResumoExecucao,
)
from src.rivex.environments.discadores.vonix.fluxo_coleta import GetDadosVonix
from src.rivex.utils.infra_utils.date_config import DateConfig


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

    def coletar(self, equipe: str, data_ref: date | None = None) -> dict[str, Any]:
        return self.get_dados.get_dados(equipe, data_ref=data_ref)

    def coletar_operadores_ativos(self, equipe: str | None = None):
        return self.get_dados.coletar_operadores_ativos(equipe)

    def carregar_raw(
        self,
        equipe: str,
        dados_raw: dict[str, Any],
        db_raw: raw_vonix | None = None,
        data_coleta: date | None = None,
    ) -> None:
        queue_edit_raw = dados_raw.get("queue_edit")
        calls_raw = dados_raw.get("calls")
        agents_raw = dados_raw.get("agents")
        agents_calls_raw = dados_raw.get("agents_calls")

        if db_raw is not None:
            db_raw.enviar_cliente_raw(
                equipe=equipe,
                queue_edit_raw=queue_edit_raw,
                calls_raw=calls_raw,
                data_coleta=data_coleta,
            )
            db_raw.enviar_operador_raw(
                equipe=equipe,
                agents_raw=agents_raw,
                data_coleta=data_coleta,
                agents_calls_raw=agents_calls_raw,
            )
            return

        with raw_vonix() as db:
            db.enviar_cliente_raw(
                equipe=equipe,
                queue_edit_raw=queue_edit_raw,
                calls_raw=calls_raw,
                data_coleta=data_coleta,
            )
            db.enviar_operador_raw(
                equipe=equipe,
                agents_raw=agents_raw,
                data_coleta=data_coleta,
                agents_calls_raw=agents_calls_raw,
            )

    def carregar(
        self,
        dados_silver: tuple[ClienteRegistro, list[OperadorRegistro]] | dict[str, Any],
    ) -> None:
        db = DatabaseVonix()
        try:
            if isinstance(dados_silver, tuple):
                cliente_reg, operadores_reg = dados_silver
                db.db_vonix(cliente_reg, operadores_reg)
            else:
                db.db_vonix(dados_silver["cliente_registro"], dados_silver["operadores_registro"])
        finally:
            db.fechar_db_vonix()

    def gerar_silver(
        self,
        dados_raw_por_equipe: dict[str, dict[str, Any]],
        mapa_ids: dict[str, int] | None = None,
        data_ref: date | None = None,
    ) -> dict[str, tuple[ClienteRegistro, list[OperadorRegistro]]]:
        """Gera diretamente ``(ClienteRegistro, list[OperadorRegistro])`` por cliente via ``TransformerProtocol``."""
        ids = mapa_ids or {}
        ref_data = data_ref or DateConfig.ontem()
        silver: dict[str, tuple[ClienteRegistro, list[OperadorRegistro]]] = {}
        for equipe, dados_raw in dados_raw_por_equipe.items():
            silver[equipe] = self.limpeza.transformar(
                {
                    **dados_raw,
                    "equipe": equipe,
                    "cliente_id": ids.get(equipe),
                },
                data_ref=ref_data,
            )
        return silver

    def gerar_silver_chamadas_operadores(
        self,
        dados_raw_por_equipe: dict[str, dict[str, Any]],
        mapa_ids: dict[str, int] | None = None,
        mapa_tech: dict[str, int] | None = None,
        data_ref: date | None = None,
    ) -> dict[str, list[OperadorRegistro]]:
        """Gera os registros de chamadas por operador para ``dados_discador.chamadas_agente_vonix``."""
        ids = mapa_ids or {}
        techs = mapa_tech or {}
        ref_data = data_ref or DateConfig.ontem()
        resultado: dict[str, list[OperadorRegistro]] = {}
        for equipe, dados_raw in dados_raw_por_equipe.items():
            cliente_id = ids.get(equipe)
            if cliente_id is None:
                continue
            resultado[equipe] = self.limpeza.gerar_silver_chamadas_operadores(
                equipe=equipe,
                agents_calls_conteudo=dados_raw.get("agents_calls"),
                cliente_id=cliente_id,
                tech=techs.get(equipe, 0),
                data_ref=ref_data,
            )
        return resultado

    def extrair(self, data: date) -> ResultadoExtracao:
        """Executa a camada de extração do Vonix isolando falhas por fila."""
        filas_raw = self.get_filas_raw()
        lista_filas = self.limpeza.filtrar_filas_disponiveis(filas_raw)
        resultados: dict[str, dict[str, Any]] = {}
        falhas: list[str] = []

        for idx, equipe in enumerate(lista_filas):
            if idx > 0:
                self.get_dados._aguardar(self.get_dados.pausa_entre_filas)
            try:
                resultados[equipe] = self.coletar(equipe, data_ref=data)
            except Exception as erro:
                falhas.append(f"{equipe}: coleta ({erro})")

        return ResultadoExtracao(
            dados_brutos={
                "filas_raw": filas_raw,
                "lista_filas": lista_filas,
                "resultados": resultados,
            },
            falhas_extracao=falhas,
        )

    def executar(
        self,
        data: date | None = None,
        persistir_raw: bool = True,
    ) -> ResumoExecucao:
        data_ref = data or DateConfig.ontem()
        extracao = self.extrair(data_ref)
        filas_raw = extracao.dados_brutos["filas_raw"]
        lista_filas: list[str] = extracao.dados_brutos["lista_filas"]
        resultados: dict[str, dict[str, Any]] = extracao.dados_brutos["resultados"]
        falhas: list[str] = list(extracao.falhas_extracao)

        db_settings = self.settings.db if self.settings is not None else None
        persistidos = 0
        with conexao_rivex(db_settings) as conn:
            mapa_ids: dict[str, int] = {}
            db_clientes = DatabaseClientesVonix(conexao_compartilhada=conn)
            for equipe, dados_raw in resultados.items():
                nome_fila = self.limpeza.extrair_nome_fila(dados_raw.get("queue_edit"))
                mapa_ids[equipe] = db_clientes.garantir_id_cliente(equipe, nome_fila or None)
            raw_mapa_tech = (
                db_clientes.carregar_mapa_tech()
                if hasattr(db_clientes, "carregar_mapa_tech")
                else {}
            )
            mapa_tech: dict[str, int] = raw_mapa_tech if isinstance(raw_mapa_tech, dict) else {}

            silver: dict[str, tuple[ClienteRegistro, list[OperadorRegistro]]] = {}
            chamadas_agentes_por_equipe: dict[str, list[OperadorRegistro]] = {}
            equipes_validas: dict[str, dict[str, Any]] = {}

            for equipe, dados_raw in resultados.items():
                try:
                    silver_item = self.limpeza.transformar(
                        {
                            **dados_raw,
                            "equipe": equipe,
                            "cliente_id": mapa_ids.get(equipe),
                        },
                        data_ref=data_ref,
                    )
                    cliente_id = mapa_ids.get(equipe)
                    if cliente_id is not None:
                        try:
                            chamadas_agentes = self.limpeza.gerar_silver_chamadas_operadores(
                                equipe=equipe,
                                agents_calls_conteudo=dados_raw.get("agents_calls"),
                                cliente_id=cliente_id,
                                tech=mapa_tech.get(equipe, 0),
                                data_ref=data_ref,
                            )
                        except ErroValidacaoResposta:
                            chamadas_agentes = []
                    else:
                        chamadas_agentes = []
                except Exception as erro:
                    falhas.append(f"{equipe}: transform ({erro})")
                    continue

                silver[equipe] = silver_item
                chamadas_agentes_por_equipe[equipe] = chamadas_agentes
                equipes_validas[equipe] = dados_raw

            if persistir_raw and equipes_validas:
                db_raw = raw_vonix(conexao_compartilhada=conn)
                db_raw.enviar_fila_raw(filas_raw, data_coleta=data_ref)
                for equipe, dados_raw in list(equipes_validas.items()):
                    try:
                        self.carregar_raw(
                            equipe=equipe,
                            dados_raw=dados_raw,
                            db_raw=db_raw,
                            data_coleta=data_ref,
                        )
                    except Exception as erro:
                        falhas.append(f"{equipe}: raw ({erro})")
                        silver.pop(equipe, None)

            db = DatabaseVonix(conexao_compartilhada=conn)
            for equipe, (cliente_reg, operadores_reg) in silver.items():
                try:
                    db.db_vonix(
                        cliente_reg,
                        operadores_reg,
                        chamadas_agentes=chamadas_agentes_por_equipe.get(equipe, []),
                    )
                    persistidos += 1
                except Exception as erro:
                    falhas.append(f"{equipe}: load ({erro})")

        return ResumoExecucao(
            pipeline=self.nome,
            data=data_ref,
            total=len(lista_filas),
            persistidos=persistidos,
            falhas=falhas,
        )
