from __future__ import annotations

from typing import Any, Iterable, Optional

import psycopg2

from src.rivex.config.settings import DatabaseSettings
from src.rivex.database.config_database import ConexaoDatabaseRivex
from src.rivex.utils.logging_config import LoadLogger


class DatabaseVenditore:
    def __init__(
        self,
        conexao_compartilhada: Optional[ConexaoDatabaseRivex] = None,
        db_settings: Optional[DatabaseSettings] = None,
    ) -> None:
        self._possui_conexao = conexao_compartilhada is None
        self.db = conexao_compartilhada or ConexaoDatabaseRivex(db_settings=db_settings)
        self.cursor = self.db.cursor
        self.conexao = self.db.conexao
        self.load_log = LoadLogger("venditore")

        self.query_upsert = """
            INSERT INTO dados_operadora.venditore (
                tech,
                linha_ip,
                data,
                chamadas_tarifadas,
                minutagem,
                tempo_total_segundos,
                custo,
                fixo_nacional,
                movel_nacional,
                total_ddi,
                atualizado_em
            )
            VALUES (
                %(tech)s,
                %(linha_ip)s,
                %(data)s,
                %(chamadas_tarifadas)s,
                %(minutagem)s,
                %(tempo_total_segundos)s,
                %(custo)s,
                %(fixo_nacional)s,
                %(movel_nacional)s,
                %(total_ddi)s,
                NOW()
            )
            ON CONFLICT (tech, data) DO UPDATE SET
                linha_ip = EXCLUDED.linha_ip,
                chamadas_tarifadas = EXCLUDED.chamadas_tarifadas,
                minutagem = EXCLUDED.minutagem,
                tempo_total_segundos = EXCLUDED.tempo_total_segundos,
                custo = EXCLUDED.custo,
                fixo_nacional = EXCLUDED.fixo_nacional,
                movel_nacional = EXCLUDED.movel_nacional,
                total_ddi = EXCLUDED.total_ddi,
                atualizado_em = NOW();
        """
        self._criar_tabelas()

    def _criar_tabelas(self) -> None:
        queries = [
            "CREATE SCHEMA IF NOT EXISTS dados_operadora;",
            """
            CREATE TABLE IF NOT EXISTS dados_operadora.venditore (
                tech INTEGER NOT NULL,
                linha_ip TEXT NOT NULL,
                data DATE NOT NULL,
                chamadas_tarifadas INTEGER NOT NULL,
                minutagem NUMERIC(12, 2) NOT NULL,
                tempo_total_segundos INTEGER NOT NULL,
                custo NUMERIC(12, 2) NOT NULL,
                fixo_nacional INTEGER NOT NULL DEFAULT 0,
                movel_nacional INTEGER NOT NULL DEFAULT 0,
                total_ddi INTEGER NOT NULL DEFAULT 0,
                atualizado_em TIMESTAMPTZ NOT NULL DEFAULT NOW(),
                PRIMARY KEY (tech, data)
            );
            """,
            "CREATE INDEX IF NOT EXISTS idx_venditore_data ON dados_operadora.venditore (data);",
        ]
        try:
            for query in queries:
                self.cursor.execute(query)
            self.conexao.commit()
        except psycopg2.Error as erro:
            self.conexao.rollback()
            self.load_log.registrar_erro_db("criar_tabelas_venditore", erro)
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
                cliente=f"venditore:{payloads[0].get('data')}",
            )
            return len(payloads)
        except Exception as erro:
            self.conexao.rollback()
            self.load_log.registrar_erro_db("salvar_registros", erro)
            raise

    def fechar(self) -> None:
        if self._possui_conexao:
            self.db.fechar_db(self.cursor, self.conexao)

    def __enter__(self) -> "DatabaseVenditore":
        return self

    def __exit__(self, exc_type, exc_val, exc_tb) -> None:
        self.fechar()
