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

    def carregar_mapa_tech(self) -> dict[str, int]:
        """Retorna mapeamento ``{equipe: tech}`` quando a coluna ``tech`` existe no catálogo Vonix."""
        try:
            self.cursor.execute(
                """
                SELECT 1
                FROM information_schema.columns
                WHERE table_schema = %s
                  AND table_name = %s
                  AND column_name = 'tech'
                LIMIT 1;
                """,
                (self.schema, self.tabela_alvo),
            )
            if self.cursor.fetchone() is None:
                return {}
            self.cursor.execute(
                f'SELECT equipe, tech FROM "{self.schema}"."{self.tabela_alvo}";'
            )
            return {
                str(equipe): int(tech) if tech is not None else 0
                for equipe, tech in self.cursor.fetchall()
            }
        except Exception as erro:
            self.conexao.rollback()
            self.load_log.registrar_erro_db("carregar_mapa_tech_vonix", erro)
            raise
