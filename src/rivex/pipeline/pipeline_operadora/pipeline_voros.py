from __future__ import annotations

from datetime import date
from typing import Optional

from src.rivex.config.settings import CredenciaisVoros, Settings
from src.rivex.database.config_database import conexao_rivex
from src.rivex.database.database_raw.raw_data import raw_html_voros
from src.rivex.domain.registros import ResumoExecucao
from src.rivex.environments.operadoras.voros.voros import (
    DEFAULT_URL_VOROS,
    VorosSessionClient,
    solicitar_novo_token_terminal,
)
from src.rivex.utils.infra_utils.date_config import DateConfig
from src.rivex.utils.logging_config import PipelineLogger


class PipelineVoros:
    nome = "voros"

    def __init__(self, settings: Optional[Settings] = None) -> None:
        self.settings = settings
        self.log = PipelineLogger("voros")
        self.credenciais = CredenciaisVoros()

    def executar(
        self,
        data: Optional[date] = None,
        persistir_raw: bool = True,
    ) -> ResumoExecucao:
        data_ref = data or DateConfig.ontem()
        self.log.inicio("Iniciando pipeline Voros", data=str(data_ref))

        cliente = VorosSessionClient(
            url_base=self.credenciais.url_base or DEFAULT_URL_VOROS,
            token=self.credenciais.token or None,
            token_provider=solicitar_novo_token_terminal,
        )
        resultado = cliente.coletar_dados(
            incluir_detalhada=False,
            incluir_resumo=True,
        )

        db_settings = self.settings.db if self.settings is not None else None
        if persistir_raw and (resultado.contas or resultado.resumo_mensal):
            with conexao_rivex(db_settings) as conn:
                raw_html_voros(conexao_compartilhada=conn).enviar_html_voros(
                    html_raw=str(
                        {
                            "contas": resultado.contas,
                            "resumo_mensal": resultado.resumo_mensal,
                        }
                    ),
                    data_coleta=data_ref,
                    pagina=1,
                    filtro="resumo",
                    url=cliente.url_base,
                )

        total = len(resultado.contas)
        self.log.fim(
            "Pipeline Voros finalizada",
            data=str(data_ref),
            total=total,
            persistidos=total,
            falhas=0,
        )
        return ResumoExecucao(
            pipeline=self.nome,
            data=data_ref,
            total=total,
            persistidos=total,
            falhas=[],
        )
