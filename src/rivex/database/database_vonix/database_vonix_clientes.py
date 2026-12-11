from __future__ import annotations

from typing import Optional

from src.rivex.config.settings import DatabaseSettings
from src.rivex.data_processing.administrativo.equipe_tech_matcher import (
    extrair_tech_da_equipe,
    normalizar_chave_nome,
)
from src.rivex.database.catalogo_clientes import RepositorioCatalogoClientes
from src.rivex.database.config_database import ConexaoDatabaseRivex


class DatabaseClientesVonix(RepositorioCatalogoClientes):
    """Especialização do catálogo unificado para ``core.clientes_discador`` (vonix)."""

    def __init__(
        self,
        conexao_compartilhada: Optional[ConexaoDatabaseRivex] = None,
        db_settings: Optional[DatabaseSettings] = None,
    ) -> None:
        super().__init__(
            discador="vonix",
            tabela_alvo="clientes_discador",
            view_ativos="vw_clientes_vonix_ativos",
            conexao_compartilhada=conexao_compartilhada,
            db_settings=db_settings,
        )

    def carregar_mapa_tech(self) -> dict[str, int]:
        """Cruza clientes Vonix com ``core.clientes_cadastrados`` (Trello) e ``core.equipe_tech``."""
        try:
            self.cursor.execute(
                """
                SELECT tech, cliente_nome, status
                FROM core.clientes_cadastrados
                ORDER BY CASE WHEN lower(btrim(status)) = 'ativo' THEN 0 ELSE 1 END, tech;
                """
            )
            trello_rows = self.cursor.fetchall()
            techs_validas = {int(t) for t, _, _ in trello_rows}
            trello_por_nome: dict[str, int] = {}
            for tech, nome, _ in trello_rows:
                chave = normalizar_chave_nome(nome)
                if chave and chave not in trello_por_nome:
                    trello_por_nome[chave] = int(tech)

            self.cursor.execute(
                """
                SELECT equipe, tech
                FROM core.equipe_tech
                WHERE discador = 'vonix' AND tech IS NOT NULL;
                """
            )
            mapa: dict[str, int] = {
                str(equipe): int(tech) for equipe, tech in self.cursor.fetchall()
            }

            self.cursor.execute(
                "SELECT equipe FROM core.clientes_discador WHERE discador = 'vonix';"
            )
            for (equipe,) in self.cursor.fetchall():
                eq_str = str(equipe)
                if eq_str in mapa:
                    continue
                tech_regex = extrair_tech_da_equipe(eq_str)
                if tech_regex and tech_regex in techs_validas:
                    mapa[eq_str] = tech_regex
                    continue
                chave = normalizar_chave_nome(eq_str)
                if chave in trello_por_nome:
                    mapa[eq_str] = trello_por_nome[chave]
            return mapa
        except Exception as erro:
            self.conexao.rollback()
            self.load_log.registrar_erro_db("carregar_mapa_tech_vonix", erro)
            raise
