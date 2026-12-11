from __future__ import annotations

from typing import Optional

from src.rivex.config.settings import DatabaseSettings
from src.rivex.database.catalogo_clientes import RepositorioCatalogoClientes
from src.rivex.database.config_database import ConexaoDatabaseRivex


class DatabaseClientesIpbox(RepositorioCatalogoClientes):
    """Especialização do catálogo unificado para ``core.clientes_discador`` (ipbox)."""

    def __init__(
        self,
        conexao_compartilhada: Optional[ConexaoDatabaseRivex] = None,
        db_settings: Optional[DatabaseSettings] = None,
    ) -> None:
        super().__init__(
            discador="ipbox",
            tabela_alvo="clientes_discador",
            view_ativos="vw_clientes_ipbox_ativos",
            conexao_compartilhada=conexao_compartilhada,
            db_settings=db_settings,
        )
