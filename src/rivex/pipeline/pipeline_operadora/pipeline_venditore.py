from __future__ import annotations

from datetime import date
from typing import Optional

from src.rivex.config.settings import CredenciaisVenditore, Settings
from src.rivex.data_processing.venditore.venditore_cleaning import VenditoreCleaning
from src.rivex.database.config_database import conexao_rivex
from src.rivex.database.database_operadora.database_venditore import DatabaseVenditore
from src.rivex.database.database_raw.raw_data import enviar_venditore_raw
from src.rivex.domain.registros import ResumoExecucao
from src.rivex.environments.operadoras.sip6.sip6_scrap import coletar_dados_venditore
from src.rivex.utils.infra_utils.date_config import DateConfig
from src.rivex.utils.logging_config import PipelineLogger


class PipelineVenditore:
    nome = "venditore"

    def __init__(self, settings: Optional[Settings] = None) -> None:
        self.settings = settings
        self.log = PipelineLogger("venditore")
        self.limpeza = VenditoreCleaning()
        self.credenciais = CredenciaisVenditore()

    def executar(
        self,
        data: Optional[date] = None,
        persistir_raw: bool = True,
    ) -> ResumoExecucao:
        data_ref = data or DateConfig.ontem()
        self.log.inicio("Iniciando pipeline Venditore", data=str(data_ref))

        db_settings = self.settings.db if self.settings is not None else None
        persistidos = 0

        coleta = coletar_dados_venditore(
            data_ref=data_ref,
            persistir_raw=False,
            credenciais=self.credenciais,
            conexao_compartilhada=None,
            db_settings=None,
            operadora=self.nome,
        )
        registros = self.limpeza.limpar_coleta(coleta.paginas_html, data_ref)

        if (persistir_raw and coleta.paginas_html) or registros:
            with conexao_rivex(db_settings) as conn:
                if persistir_raw and coleta.paginas_html:
                    enviar_venditore_raw(
                        paginas_html=coleta.paginas_html,
                        data_coleta=data_ref,
                        conexao_compartilhada=conn,
                        db_settings=db_settings,
                        operadora=self.nome,
                    )
                if registros:
                    persistidos = DatabaseVenditore(
                        conexao_compartilhada=conn,
                        operadora=self.nome,
                    ).salvar_registros(registros)

        total = len(registros)
        self.log.fim(
            "Pipeline Venditore finalizada",
            data=str(data_ref),
            total=total,
            persistidos=persistidos,
            falhas=0,
        )
        return ResumoExecucao(
            pipeline=self.nome,
            data=data_ref,
            total=total,
            persistidos=persistidos,
            falhas=[],
        )
