from __future__ import annotations

from typing import Optional

from src.rivex.config.settings import DatabaseSettings
from src.rivex.database.catalogo_clientes import RepositorioCatalogoClientes
from src.rivex.database.config_database import ConexaoDatabaseRivex


class DatabaseClientesVonix(RepositorioCatalogoClientes):
    """Especialização do catálogo unificado para ``clientes.clientes_vonix``."""

    def __init__(
        self,
        conexao_compartilhada: Optional[ConexaoDatabaseRivex] = None,
        db_settings: Optional[DatabaseSettings] = None,
    ) -> None:
        super().__init__(
            discador="vonix",
            tabela_alvo="clientes_vonix",
            view_ativos="vw_clientes_vonix_ativos",
            conexao_compartilhada=conexao_compartilhada,
            db_settings=db_settings,
        )
