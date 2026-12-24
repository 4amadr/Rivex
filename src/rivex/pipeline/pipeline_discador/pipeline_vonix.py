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
from src.rivex.domain.exceptions import ErroAutenticacao, ErroValidacaoResposta
from src.rivex.domain.registros import (
    ChamadaHoraRegistro,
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
        load_dotenv(interpolate=False)
        self.settings = settings
        base = url_base or os.getenv("URL_BASE_VONIX6") or ""
        self.get_dados = GetDadosVonix(base)
        self.config_vonix = self.get_dados.config_vonix
        self.limpeza = LimpezaVonix()

    def _persistir_raw_login(self, db_raw: raw_vonix, data_ref: date) -> None:
        for fase_info in getattr(self.config_vonix, "raw_login_fases", []) or []:
            db_raw.enviar_raw_config(
                fase=str(fase_info.get("fase") or "login"),
                raw_conteudo=fase_info.get("raw"),
                status_code=fase_info.get("status_code"),
                token_encontrado=fase_info.get("token_encontrado"),
                motivo=fase_info.get("motivo"),
                servico="vonix",
                data_coleta=data_ref,
            )

    def get_filas_raw(self):
        return self.config_vonix.fluxo_fila()

    def coletar(self, equipe: str, data_ref: date | None = None) -> dict[str, Any]:
        dados = self.get_dados.get_dados(equipe, data_ref=data_ref)
        if hasattr(self.get_dados, "get_chamadas_por_hora"):
            try:
                totais_dia = self.limpeza.extrair_chamadas_automaticas(
                    dados.get("calls"),
                    data_ref=data_ref,
                ).get("totais", 0)
            except Exception:
                totais_dia = 0
            if totais_dia > 0:
                try:
                    self.get_dados._aguardar(self.get_dados.pausa_requisicoes)
                    dados["calls_hourly_csv"] = self.get_dados.get_chamadas_por_hora(
                        equipe,
                        data_ref=data_ref,
                    )
                except Exception:
                    dados["calls_hourly_csv"] = None
            else:
                dados["calls_hourly_csv"] = ""
        return dados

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

        db_settings = self.settings.db if self.settings is not None else None
        with raw_vonix(db_settings=db_settings) as db:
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
            except ErroAutenticacao:
                raise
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
        db_settings = self.settings.db if self.settings is not None else None
        try:
            extracao = self.extrair(data_ref)
        except ErroAutenticacao:
            if persistir_raw and getattr(self.config_vonix, "raw_login_fases", None):
                try:
                    with conexao_rivex(db_settings) as conn:
                        db_raw = raw_vonix(conexao_compartilhada=conn)
                        self._persistir_raw_login(db_raw, data_ref)
                except Exception:
                    pass
            raise

        filas_raw = extracao.dados_brutos["filas_raw"]
        lista_filas: list[str] = extracao.dados_brutos["lista_filas"]
        resultados: dict[str, dict[str, Any]] = extracao.dados_brutos["resultados"]
        falhas: list[str] = list(extracao.falhas_extracao)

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
            chamadas_hora_por_equipe: dict[str, list[ChamadaHoraRegistro]] = {}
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
                if "calls_hourly_csv" in dados_raw and dados_raw.get("calls_hourly_csv") is not None:
                    chamadas_hora_por_equipe[equipe] = self.limpeza.gerar_silver_chamadas_por_hora(
                        calls_hourly_csv=dados_raw.get("calls_hourly_csv"),
                        cliente_reg=silver_item[0],
                    )
                equipes_validas[equipe] = dados_raw

            if persistir_raw and equipes_validas:
                db_raw = raw_vonix(conexao_compartilhada=conn)
                self._persistir_raw_login(db_raw, data_ref)
                db_raw.enviar_fila_raw(filas_raw, data_coleta=data_ref)
                for equipe, dados_raw in list(equipes_validas.items()):
                    try:
                        self.carregar_raw(
                            equipe=equipe,
                            dados_raw=dados_raw,
                            db_raw=db_raw,
                            data_coleta=data_ref,
                        )
                        queue_edit_resp = dados_raw.get("queue_edit")
                        db_raw.enviar_raw_req(
                            cliente=equipe,
                            raw_conteudo=dados_raw,
                            status_code=getattr(queue_edit_resp, "status_code", None),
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
                        chamadas_hora=chamadas_hora_por_equipe.get(equipe, []),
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
