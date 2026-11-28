from __future__ import annotations

from typing import Optional

from src.rivex.config.settings import DatabaseSettings
from src.rivex.database.config_database import ConexaoDatabaseRivex
from src.rivex.utils.logging_config import LoadLogger


class DatabaseClientesVonix:
    """Gerencia o ID único e imutável de 6 dígitos (IDENTITY) por cliente em ``clientes.clientes_vonix``."""

    def __init__(
        self,
        conexao_compartilhada: Optional[ConexaoDatabaseRivex] = None,
        db_settings: Optional[DatabaseSettings] = None,
    ):
        self.load_log = LoadLogger("vonix")
        self._possui_conexao = conexao_compartilhada is None
        self.db = conexao_compartilhada or ConexaoDatabaseRivex(db_settings=db_settings)
        self.cursor = self.db.cursor
        self.conexao = self.db.conexao

        self.query_criar_schema = "CREATE SCHEMA IF NOT EXISTS clientes;"
        self.query_criar_tabela = """
            CREATE TABLE IF NOT EXISTS clientes.clientes_vonix (
                id INTEGER GENERATED ALWAYS AS IDENTITY (
                    START WITH 100000
                    INCREMENT BY 1
                    MINVALUE 100000
                    MAXVALUE 999999
                ) PRIMARY KEY,
                equipe TEXT NOT NULL UNIQUE,
                nome_fila TEXT,
                ativo BOOLEAN NOT NULL DEFAULT TRUE,
                atualizado_em TIMESTAMPTZ NOT NULL DEFAULT NOW()
            );
        """
        self.query_criar_view = """
            CREATE OR REPLACE VIEW clientes.vw_clientes_vonix_ativos AS
            SELECT
                id,
                equipe,
                nome_fila
            FROM clientes.clientes_vonix
            WHERE ativo = TRUE;
        """
        self.query_listar_todos = """
            SELECT equipe, id
            FROM clientes.clientes_vonix
            ORDER BY equipe;
        """
        self.query_listar_ativos = """
            SELECT equipe, id
            FROM clientes.vw_clientes_vonix_ativos
            ORDER BY equipe;
        """
        self.query_inserir_imutavel = """
            INSERT INTO clientes.clientes_vonix (equipe, nome_fila, ativo, atualizado_em)
            VALUES (%s, %s, TRUE, NOW())
            ON CONFLICT (equipe) DO NOTHING;
        """
        self.query_buscar_por_equipe = """
            SELECT id
            FROM clientes.clientes_vonix
            WHERE equipe = %s;
        """

        try:
            self.cursor.execute(self.query_criar_schema)
            self.cursor.execute(self.query_criar_tabela)
            self.cursor.execute(self.query_criar_view)
            self.conexao.commit()
        except Exception as erro:
            self.conexao.rollback()
            self.load_log.registrar_erro_db("criar_tabela_clientes_vonix", erro)
            raise

    def carregar_mapa_ids(self, apenas_ativos: bool = False) -> dict[str, int]:
        """Retorna mapeamento ``{equipe: id}`` (6 dígitos, imutável) persistido em ``clientes.clientes_vonix``."""
        query = self.query_listar_ativos if apenas_ativos else self.query_listar_todos
        try:
            self.cursor.execute(query)
            return {equipe: int(cliente_id) for equipe, cliente_id in self.cursor.fetchall()}
        except Exception as erro:
            self.conexao.rollback()
            self.load_log.registrar_erro_db("carregar_mapa_ids_vonix", erro)
            raise

    def garantir_id_cliente(self, equipe: str, nome_fila: Optional[str] = None) -> int:
        """Garante e retorna o ID único e imutável de 6 dígitos (IDENTITY) para ``equipe``."""
        equipe_norm = (equipe or "").strip()
        if not equipe_norm:
            raise ValueError("Campo 'equipe' não pode ser vazio.")

        nome_norm = (nome_fila or "").strip() or None
        try:
            self.cursor.execute(self.query_inserir_imutavel, (equipe_norm, nome_norm))
            self.cursor.execute(self.query_buscar_por_equipe, (equipe_norm,))
            row = self.cursor.fetchone()
            self.conexao.commit()
            if not row:
                raise RuntimeError(f"Não foi possível obter ID IDENTITY para equipe '{equipe_norm}'.")
            return int(row[0])
        except Exception as erro:
            self.conexao.rollback()
            self.load_log.registrar_erro_db("garantir_id_cliente_vonix", erro, cliente=equipe_norm)
            raise

    def fechar(self) -> None:
        if self._possui_conexao:
            self.db.fechar_db(self.cursor, self.conexao)
