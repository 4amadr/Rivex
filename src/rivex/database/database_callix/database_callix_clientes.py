from __future__ import annotations

from typing import Optional

from src.rivex.config.settings import DatabaseSettings
from src.rivex.database.catalogo_clientes import RepositorioCatalogoClientes
from src.rivex.database.config_database import ConexaoDatabaseRivex


class DatabaseClientesCallix(RepositorioCatalogoClientes):
    """Especialização do catálogo unificado para ``core.clientes_callix_coletados``."""

    def __init__(
        self,
        conexao_compartilhada: Optional[ConexaoDatabaseRivex] = None,
        db_settings: Optional[DatabaseSettings] = None,
    ) -> None:
        possui_propia = conexao_compartilhada is None
        conn = conexao_compartilhada or ConexaoDatabaseRivex(db_settings=db_settings)
        super().__init__(
            discador="callix",
            tabela_alvo="clientes_callix_coletados",
            view_ativos="vw_clientes_ativos_callix",
            view_schema="resumo",
            conexao_compartilhada=conn,
        )
        self._possui_conexao = possui_propia
