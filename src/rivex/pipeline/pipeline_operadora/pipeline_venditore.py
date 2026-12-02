from __future__ import annotations

from datetime import date
from typing import Optional

from src.rivex.config.settings import CredenciaisVenditore, Settings
from src.rivex.data_processing.venditore.venditore_cleaning import VenditoreCleaning
from src.rivex.database.config_database import conexao_rivex
from src.rivex.database.database_operadora.database_venditore import DatabaseVenditore
from src.rivex.domain.registros import ResumoExecucao
from src.rivex.environments.operadoras.venditore.venditore import coletar_dados_venditore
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

        with conexao_rivex(db_settings) as conn:
            coleta = coletar_dados_venditore(
                data_ref=data_ref,
                persistir_raw=persistir_raw,
                credenciais=self.credenciais,
                conexao_compartilhada=conn,
                db_settings=db_settings,
            )
            registros = self.limpeza.limpar_coleta(coleta.paginas_html, data_ref)
            if registros:
                persistidos = DatabaseVenditore(conexao_compartilhada=conn).salvar_registros(registros)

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
