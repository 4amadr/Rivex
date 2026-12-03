from __future__ import annotations

from typing import Any, Iterable, Optional

import psycopg2

from src.rivex.config.settings import DatabaseSettings
from src.rivex.database.config_database import ConexaoDatabaseRivex
from src.rivex.utils.logging_config import LoadLogger


class DatabaseClientesCadastrados:
    def __init__(
        self,
        conexao_compartilhada: Optional[ConexaoDatabaseRivex] = None,
        db_settings: Optional[DatabaseSettings] = None,
    ) -> None:
        self._possui_conexao = conexao_compartilhada is None
        self.db = conexao_compartilhada or ConexaoDatabaseRivex(db_settings=db_settings)
        self.cursor = self.db.cursor
        self.conexao = self.db.conexao
        self.load_log = LoadLogger("administrativo")

        self.query_upsert = """
            INSERT INTO clientes.clientes_cadastrados (
                tech,
                tech_formatada,
                cliente_nome,
                licencas,
                status,
                lista_trello,
                card_id,
                ultima_atividade,
                atualizado_em
            )
            VALUES (
                %(tech)s,
                %(tech_formatada)s,
                %(cliente_nome)s,
                %(licencas)s,
                %(status)s,
                %(lista_trello)s,
                %(card_id)s,
                %(ultima_atividade)s,
                NOW()
            )
            ON CONFLICT (tech) DO UPDATE SET
                tech_formatada = EXCLUDED.tech_formatada,
                cliente_nome = EXCLUDED.cliente_nome,
                licencas = COALESCE(EXCLUDED.licencas, clientes.clientes_cadastrados.licencas),
                status = EXCLUDED.status,
                lista_trello = EXCLUDED.lista_trello,
                card_id = EXCLUDED.card_id,
                ultima_atividade = EXCLUDED.ultima_atividade,
                atualizado_em = NOW();
        """
        self._criar_tabelas()

    def _criar_tabelas(self) -> None:
        queries = [
            "CREATE SCHEMA IF NOT EXISTS clientes;",
            """
            CREATE TABLE IF NOT EXISTS clientes.clientes_cadastrados (
                tech INTEGER PRIMARY KEY,
                tech_formatada TEXT NOT NULL,
                cliente_nome TEXT NOT NULL,
                licencas INTEGER,
                status TEXT NOT NULL,
                lista_trello TEXT,
                card_id TEXT,
                ultima_atividade TIMESTAMPTZ,
                atualizado_em TIMESTAMPTZ NOT NULL DEFAULT NOW()
            );
            """,
            "CREATE INDEX IF NOT EXISTS idx_clientes_cadastrados_status ON clientes.clientes_cadastrados (status);",
        ]
        try:
            for query in queries:
                self.cursor.execute(query)
            self.conexao.commit()
        except psycopg2.Error as erro:
            self.conexao.rollback()
            self.load_log.registrar_erro_db("criar_tabelas_clientes_cadastrados", erro)
            raise

    def salvar_registros(self, registros: Iterable[Any]) -> int:
        payloads = [
            reg.model_dump() if hasattr(reg, "model_dump") else dict(reg)
            for reg in registros
        ]
        if not payloads:
            return 0

        try:
            self.cursor.executemany(self.query_upsert, payloads)
            self.conexao.commit()
            self.load_log.registrar_envio_db(
                "salvar_registros",
                total_agentes=len(payloads),
                cliente="clientes.clientes_cadastrados",
            )
            return len(payloads)
        except Exception as erro:
            self.conexao.rollback()
            self.load_log.registrar_erro_db("salvar_registros", erro)
            raise

    def fechar(self) -> None:
        if self._possui_conexao:
            self.db.fechar_db(self.cursor, self.conexao)

    def __enter__(self) -> "DatabaseClientesCadastrados":
        return self

    def __exit__(self, exc_type, exc_val, exc_tb) -> None:
        self.fechar()
