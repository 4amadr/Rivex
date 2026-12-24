from __future__ import annotations

import os
from datetime import date
from typing import Any, Optional

from dotenv import load_dotenv

from src.rivex.config.settings import Settings
from src.rivex.data_processing.IPBox.limpeza_ipbox import DadosConfigFila, LimpezaIpbox
from src.rivex.database.config_database import conexao_rivex
from src.rivex.database.database_ipbox.database_ipbox import DatabaseIpbox
from src.rivex.database.database_ipbox.database_ipbox_clientes import DatabaseClientesIpbox
from src.rivex.database.database_raw.raw_data import raw_ipbox
from src.rivex.domain.exceptions import ErroAutenticacao
from src.rivex.domain.registros import (
    ResultadoExtracao,
    ResumoExecucao,
)
from src.rivex.environments.discadores.IPBox.colect_ipbox import (
    ColetaApiIpbox,
    ColetaHtmlIpbox,
    IpboxAuthClient,
)
from src.rivex.utils.beautiful_soup_utils.beautiful_soup_utils import parsear_html
from src.rivex.utils.infra_utils.date_config import DateConfig
from src.rivex.utils.logging_config import PipelineLogger, TransformLogger


class PipelineIpbox:
    nome = "ipbox"

    def __init__(self, settings: Optional[Settings] = None):
        load_dotenv(interpolate=False)
        self.settings = settings
        self.log = PipelineLogger("ipbox")
        self.transform_log = TransformLogger("ipbox")
        self.limpeza = LimpezaIpbox()

        ipbox_cfg = settings.ipbox if settings is not None else None
        self.url = ipbox_cfg.url if ipbox_cfg else (os.getenv("URL_IPBOX") or "")
        self.login = ipbox_cfg.login if ipbox_cfg else (os.getenv("IPBOX_LOGIN") or "")
        self.senha = ipbox_cfg.password if ipbox_cfg else (os.getenv("IPBOX_PASSWORD") or "")
        self.token = ipbox_cfg.token if ipbox_cfg else (os.getenv("IPBOX_TOKEN") or "")

    def extrair(self, data: date) -> ResultadoExtracao:
        """Executa a extração do IPBox isolando falhas por fila e evitando avanço ao LOAD."""
        data_yyyymmdd = DateConfig.data_ipbox(data_ref=data)
        auth = IpboxAuthClient(
            url_base=self.url,
            login=self.login,
            senha=self.senha,
            token=self.token,
        )
        falhas: list[str] = []
        filas_ativas: list[dict[str, str]] = []
        html_por_equipe: dict[str, dict[str, str]] = {}
        configs_por_equipe: dict[str, DadosConfigFila] = {}
        ta1_por_equipe: dict[str, dict[str, Any]] = {}
        ta1_horas_por_equipe: dict[str, dict[int, dict[str, Any]]] = {}
        equipes_validas: list[str] = []
        filas_api_json: dict[str, Any] = {}
        pa1_json: dict[str, Any] = {}
        list_fila_html = ""

        try:
            list_fila_html, filas_brutas = auth.coletar_ids_filas()
            filas_ativas = self.limpeza.filtrar_filas_ativas(filas_brutas)
            if not filas_ativas:
                raise ErroAutenticacao("Nenhuma fila ativa encontrada no IPBox.")

            coleta_html = ColetaHtmlIpbox(auth)
            coleta_api = ColetaApiIpbox(auth, data_yyyymmdd=data_yyyymmdd)

            list_usuario_html = coleta_html.coletar_usuarios()
            filas_api_json = coleta_api.coletar_filas()
            pa1_json = coleta_api.coletar_agentes()

            for fila in filas_ativas:
                equipe = fila["nome_fila"]
                fila_id = fila["id_fila"]
                try:
                    edit_html = coleta_html.coletar_edit_fila(fila_id)
                except Exception as erro:
                    falhas.append(f"{equipe}: erro HTML editFila ({erro})")
                    self.log.erro("Falha ao coletar HTML da fila IPBox", erro=erro, cliente=equipe)
                    continue

                html_por_equipe[equipe] = {
                    "id_fila": fila_id,
                    "edit_fila_html": edit_html,
                    "list_usuario_html": list_usuario_html,
                }

                soup = parsear_html(edit_html)
                config_fila = self.limpeza.extrair_config_fila(soup, fallback_operacao=equipe)
                configs_por_equipe[equipe] = config_fila

                try:
                    ta1_dia = coleta_api.coletar_chamadas(config_fila.operacao)
                    ta1_por_equipe[equipe] = ta1_dia
                    total_dia = self.limpeza.extrair_chamadas_json(ta1_dia)["totais"]
                    if total_dia > 0 and hasattr(coleta_api, "coletar_chamadas_por_hora"):
                        try:
                            ta1_horas_por_equipe[equipe] = coleta_api.coletar_chamadas_por_hora(
                                config_fila.operacao
                            )
                        except Exception as erro_hora:
                            self.log.aviso(
                                "Falha ao coletar getTA1 por hora no IPBox; seguindo com consolidado diário",
                                erro=str(erro_hora),
                                cliente=equipe,
                            )
                    else:
                        ta1_horas_por_equipe[equipe] = {}
                    equipes_validas.append(equipe)
                except Exception as erro:
                    falhas.append(f"{equipe}: erro API getTA1 ({erro})")
                    self.log.erro("Falha na API getTA1 do IPBox", erro=erro, cliente=equipe)
        finally:
            auth.fechar()

        return ResultadoExtracao(
            dados_brutos={
                "list_fila_html": list_fila_html,
                "filas_ativas": filas_ativas,
                "html_por_equipe": html_por_equipe,
                "configs_por_equipe": configs_por_equipe,
                "ta1_por_equipe": ta1_por_equipe,
                "ta1_horas_por_equipe": ta1_horas_por_equipe,
                "equipes_validas": equipes_validas,
                "filas_api_json": filas_api_json,
                "pa1_json": pa1_json,
            },
            falhas_extracao=falhas,
        )

    def executar(
        self,
        data: Optional[date] = None,
        persistir_raw: bool = True,
    ) -> ResumoExecucao:
        data_ref = data or DateConfig.ontem()
        self.log.inicio("Iniciando pipeline IPBox", data=str(data_ref))

        extracao = self.extrair(data_ref)
        dados = extracao.dados_brutos
        falhas: list[str] = list(extracao.falhas_extracao)
        filas_ativas: list[dict[str, str]] = dados["filas_ativas"]
        html_por_equipe: dict[str, dict[str, str]] = dados["html_por_equipe"]
        configs_por_equipe: dict[str, DadosConfigFila] = dados["configs_por_equipe"]
        ta1_por_equipe: dict[str, dict[str, Any]] = dados["ta1_por_equipe"]
        ta1_horas_por_equipe: dict[str, dict[int, dict[str, Any]]] = dados.get("ta1_horas_por_equipe") or {}
        equipes_validas: list[str] = dados["equipes_validas"]
        filas_api_json: dict[str, Any] = dados["filas_api_json"]
        pa1_json: dict[str, Any] = dados["pa1_json"]
        list_fila_html: str = dados["list_fila_html"]

        db_settings = self.settings.db if self.settings is not None else None
        persistidos = 0
        with conexao_rivex(db_settings) as conn:
            if persistir_raw:
                db_raw = raw_ipbox(conexao_compartilhada=conn)
                for equipe in equipes_validas:
                    dados_html = html_por_equipe.get(equipe, {})
                    db_raw.enviar_html_raw(
                        equipe=equipe,
                        list_fila_html=list_fila_html,
                        edit_fila_html=dados_html.get("edit_fila_html"),
                        list_usuario_html=dados_html.get("list_usuario_html"),
                        data_coleta=data_ref,
                    )
                    db_raw.enviar_json_raw(
                        equipe=equipe,
                        get_filas_json=filas_api_json,
                        get_ta1_json=ta1_por_equipe.get(equipe),
                        get_pa1_json=pa1_json,
                        data_coleta=data_ref,
                    )

            db_clientes = DatabaseClientesIpbox(conexao_compartilhada=conn)
            db_ipbox = DatabaseIpbox(conexao_compartilhada=conn)

            for equipe in equipes_validas:
                try:
                    cliente_id = db_clientes.garantir_id_cliente(equipe, nome_fila=equipe)
                    dados_cliente, agentes = self.limpeza.transformar(
                        {
                            "cliente_id": cliente_id,
                            "equipe": equipe,
                            "chamadas_json": ta1_por_equipe[equipe],
                            "config_fila": configs_por_equipe[equipe],
                            "agentes_json": pa1_json,
                            "filas_ativas_normalizadas": self.limpeza.filas_ativas_normalizadas,
                        },
                        data_ref=data_ref,
                    )
                    self.transform_log.registrar_limpeza_chamadas(dados_cliente)
                    self.transform_log.registrar_limpeza_agente([a.model_dump() for a in agentes])
                    chamadas_hora = (
                        self.limpeza.extrair_chamadas_por_hora_json(
                            ta1_horas_por_equipe.get(equipe),
                            cliente_reg=dados_cliente,
                        )
                        if equipe in ta1_horas_por_equipe
                        else []
                    )
                    db_ipbox.db_ipbox(dados_cliente, agentes, chamadas_hora=chamadas_hora)
                    persistidos += 1
                except Exception as erro:
                    falhas.append(f"{equipe}: {erro}")
                    self.log.erro("Erro ao persistir cliente IPBox", erro=erro, cliente=equipe)

        resumo = ResumoExecucao(
            pipeline=self.nome,
            data=data_ref,
            total=len(filas_ativas),
            persistidos=persistidos,
            falhas=falhas,
        )
        self.log.fim(
            "Pipeline IPBox finalizada",
            total=resumo.total,
            persistidos=resumo.persistidos,
            falhas=len(resumo.falhas),
        )
        return resumo
