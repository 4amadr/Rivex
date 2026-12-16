from __future__ import annotations

from datetime import date
from typing import Optional

from src.rivex.config.settings import CredenciaisVoros, Settings
from src.rivex.data_processing.voros.voros_cleaning import VorosCleaning
from src.rivex.database.config_database import conexao_rivex
from src.rivex.database.database_operadora.database_venditore import DatabaseVenditore
from src.rivex.database.database_raw.raw_data import raw_html_voros
from src.rivex.domain.exceptions import ErroAutenticacao, ErroConfiguracao
from src.rivex.domain.registros import ResumoExecucao
from src.rivex.environments.operadoras.voros.voros import (
    DEFAULT_URL_VOROS,
    VorosSessionClient,
)
from src.rivex.utils.infra_utils.date_config import DateConfig
from src.rivex.utils.logging_config import PipelineLogger
from src.rivex.utils.voros_utils import extrair_linhas_voip


class PipelineVoros:
    nome = "voros"

    def __init__(self, settings: Optional[Settings] = None) -> None:
        self.settings = settings
        self.log = PipelineLogger("voros")
        self.limpeza = VorosCleaning(operadora=self.nome)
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
        )
        try:
            contas = cliente.coletar_contas_index()
            linhas_voip = extrair_linhas_voip(contas)
            paginas_por_linha = cliente.coletar_html_diario_por_conta(
                data_ref=data_ref,
                linhas_voip=linhas_voip,
            )
        except (ErroAutenticacao, ErroConfiguracao) as exc:
            self.log.erro("Falha de autenticação na coleta Voros", erro=exc, data=str(data_ref))
            raise

        registros = self.limpeza.limpar_coleta(paginas_por_linha, data_ref)
        db_settings = self.settings.db if self.settings is not None else None
        persistidos = 0

        if (persistir_raw and paginas_por_linha) or registros:
            with conexao_rivex(db_settings) as conn:
                if persistir_raw and paginas_por_linha:
                    raw_db = raw_html_voros(conexao_compartilhada=conn)
                    for pagina_idx, (linha_ip, html) in enumerate(paginas_por_linha.items(), start=1):
                        raw_db.enviar_html_voros(
                            html_raw=html,
                            data_coleta=data_ref,
                            pagina=pagina_idx,
                            filtro=f"linha:{linha_ip}",
                            url=cliente.url_base,
                        )
                if registros:
                    persistidos = DatabaseVenditore(
                        conexao_compartilhada=conn,
                        operadora=self.nome,
                    ).salvar_registros(registros)

        total = len(registros)
        self.log.fim(
            "Pipeline Voros finalizada",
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
