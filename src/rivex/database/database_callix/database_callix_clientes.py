from __future__ import annotations

from typing import Optional

from src.rivex.config.settings import DatabaseSettings
from src.rivex.database.catalogo_clientes import RepositorioCatalogoClientes
from src.rivex.database.config_database import ConexaoDatabaseRivex


class DatabaseClientesCallix(RepositorioCatalogoClientes):
    """Especialização do catálogo unificado para ``clientes.clientes_callix``."""

    def __init__(
        self,
        conexao_compartilhada: Optional[ConexaoDatabaseRivex] = None,
        db_settings: Optional[DatabaseSettings] = None,
    ) -> None:
        possui_propia = conexao_compartilhada is None
        conn = conexao_compartilhada or ConexaoDatabaseRivex(db_settings=db_settings)
        super().__init__(
            discador="callix",
            tabela_alvo="clientes_callix",
            view_ativos="vw_clientes_ativos",
            conexao_compartilhada=conn,
        )
        self._possui_conexao = possui_propia
