from __future__ import annotations

import argparse
from datetime import date
from typing import Optional

from src.rivex.config.settings import CredenciaisTrello, Settings, carregar_settings
from src.rivex.data_processing.administrativo.administrativo_cleaning import AdministrativoCleaning
from src.rivex.database.config_database import conexao_rivex
from src.rivex.database.database_administrativo.database_clientes_cadastrados import (
    DatabaseClientesCadastrados,
)
from src.rivex.domain.registros import ResumoExecucao
from src.rivex.environments.administrativo.trello import coletar_dados_trello_administrativo
from src.rivex.utils.logging_config import PipelineLogger


class PipelineAdm:
    nome = "administrativo"

    def __init__(
        self,
        settings: Optional[Settings] = None,
        dias_cancelamento: int = 90,
        credenciais: Optional[CredenciaisTrello] = None,
    ) -> None:
        self.settings = settings
        self.dias_cancelamento = dias_cancelamento
        self.log = PipelineLogger("administrativo")
        self.limpeza = AdministrativoCleaning(dias_cancelamento=dias_cancelamento)
        self.credenciais = credenciais or CredenciaisTrello()

    def executar(self, data: Optional[date] = None) -> ResumoExecucao:
        data_ref = data or date.today()
        self.log.inicio(
            "Iniciando pipeline Administrativo (Trello)",
            data=str(data_ref),
            dias_cancelamento=self.dias_cancelamento,
        )

        db_settings = self.settings.db if self.settings is not None else None
        persistidos = 0

        coleta = coletar_dados_trello_administrativo(
            data_ref=data_ref,
            credenciais=self.credenciais,
        )
        registros = self.limpeza.limpar_cards(
            cards=coleta.cards,
            listas=coleta.listas,
            data_ref=data_ref,
        )

        if registros:
            with conexao_rivex(db_settings) as conn:
                persistidos = DatabaseClientesCadastrados(
                    conexao_compartilhada=conn
                ).salvar_registros(registros)

        total = len(registros)
        self.log.fim(
            "Pipeline Administrativo finalizada",
            data=str(data_ref),
            total=total,
            persistidos=persistidos,
            falhas=0,
        )
        return ResumoExecucao(
            pipeline=self.nome,
            total=total,
            persistidos=persistidos,
            falhas=[],
        )


def _parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Coleta clientes e techs do Trello (Controle de Equipes) para clientes.clientes_cadastrados."
    )
    parser.add_argument(
        "--dias-cancelamento",
        type=int,
        default=90,
        help="Janela em dias para incluir clientes cancelados (padrão: 90).",
    )
    return parser.parse_args()


if __name__ == "__main__":
    args = _parse_args()
    resumo = PipelineAdm(
        settings=carregar_settings("administrativo"),
        dias_cancelamento=args.dias_cancelamento,
    ).executar()
    print(
        f"[administrativo] total={resumo.total} "
        f"persistidos={resumo.persistidos} falhas={len(resumo.falhas)}"
    )
