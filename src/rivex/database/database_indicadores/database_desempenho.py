from __future__ import annotations

import re
from datetime import date
from typing import Mapping, Optional

import psycopg2
from psycopg2 import sql

from src.rivex.config.settings import DatabaseSettings
from src.rivex.database.config_database import ConexaoDatabaseRivex, conexao_rivex
from src.rivex.utils.logging_config import LoadLogger

SCHEMA_INDICADORES = "indicadores"
TABELA_DESEMPENHO = "desempenho_pipeline"
COLUNAS_RESERVADAS = frozenset({"data", "total"})


def normalizar_coluna_pipeline(nome_pipeline: str) -> str:
    """Normaliza o nome de uma pipeline para um identificador seguro."""
    bruto = (nome_pipeline or "").strip().lower()
    normalizado = re.sub(r"[^a-z0-9_]", "_", bruto)
    normalizado = re.sub(r"_+", "_", normalizado).strip("_")
    if not normalizado:
        raise ValueError(f"Nome de pipeline inválido para coluna SQL: {nome_pipeline!r}")
    if normalizado[0].isdigit():
        normalizado = f"p_{normalizado}"
    if normalizado in COLUNAS_RESERVADAS:
        raise ValueError(
            f"Nome de pipeline {nome_pipeline!r} conflita com coluna reservada ({sorted(COLUNAS_RESERVADAS)})."
        )
    return normalizado


class DatabaseDesempenhoPipeline:
    """Persiste os tempos de execução das pipelines em ``indicadores.desempenho_pipeline`` (modelo vertical).

    Colunas fixas: ``(data, pipeline_nome, duracao_segundos, status, criado_em)``
    com chave primária composta ``(data, pipeline_nome)``.
    """

    def __init__(
        self,
        conexao_compartilhada: Optional[ConexaoDatabaseRivex] = None,
        db_settings: Optional[DatabaseSettings] = None,
    ):
        self._possui_conexao = conexao_compartilhada is None
        self.db = conexao_compartilhada or ConexaoDatabaseRivex(db_settings=db_settings)
        self.cursor = self.db.cursor
        self.conexao = self.db.conexao
        self.load_log = LoadLogger("database")

    def garantir_estrutura(self) -> None:
        """Garante schema e tabela vertical fixa sem alterações dinâmicas de colunas."""
        tabela = sql.Identifier(SCHEMA_INDICADORES, TABELA_DESEMPENHO)
        try:
            self.cursor.execute(
                sql.SQL("CREATE SCHEMA IF NOT EXISTS {};").format(
                    sql.Identifier(SCHEMA_INDICADORES)
                )
            )
            self.cursor.execute(
                sql.SQL(
                    """
                    CREATE TABLE IF NOT EXISTS {} (
                        data DATE NOT NULL,
                        pipeline_nome TEXT NOT NULL,
                        duracao_segundos DOUBLE PRECISION NOT NULL,
                        status TEXT NOT NULL DEFAULT 'sucesso',
                        criado_em TIMESTAMPTZ NOT NULL DEFAULT NOW(),
                        PRIMARY KEY (data, pipeline_nome)
                    );
                    """
                ).format(tabela)
            )
            self.conexao.commit()
        except psycopg2.Error as erro:
            self.conexao.rollback()
            self.load_log.registrar_erro_db("garantir_estrutura_desempenho", erro)
            raise

    def enviar_desempenho(
        self,
        data_ref: date,
        tempos_pipelines: Mapping[str, float],
        status_pipelines: Optional[Mapping[str, str]] = None,
        total: Optional[float] = None,
    ) -> None:
        """Insere ou atualiza (UPSERT) o desempenho vertical por ``(data, pipeline_nome)``."""
        if not tempos_pipelines:
            return

        status_map = status_pipelines or {}
        linhas: list[tuple[date, str, float, str]] = []
        for nome, duracao in tempos_pipelines.items():
            pipeline_norm = normalizar_coluna_pipeline(nome)
            duracao_norm = round(float(duracao), 2)
            status = str(status_map.get(nome) or status_map.get(pipeline_norm) or "sucesso").strip()
            linhas.append((data_ref, pipeline_norm, duracao_norm, status))

        self.garantir_estrutura()

        tabela = sql.Identifier(SCHEMA_INDICADORES, TABELA_DESEMPENHO)
        query = sql.SQL(
            """
            INSERT INTO {tabela} (
                data, pipeline_nome, duracao_segundos, status, criado_em
            )
            VALUES (%s, %s, %s, %s, NOW())
            ON CONFLICT (data, pipeline_nome) DO UPDATE SET
                duracao_segundos = EXCLUDED.duracao_segundos,
                status = EXCLUDED.status,
                criado_em = NOW();
            """
        ).format(tabela=tabela)

        total_log = (
            round(float(total), 2)
            if total is not None
            else round(sum(linha[2] for linha in linhas), 2)
        )

        try:
            self.cursor.executemany(query, linhas)
            self.conexao.commit()
            self.load_log.registrar_envio_db(
                "enviar_desempenho_pipeline",
                total_agentes=len(linhas),
                cliente=f"data={data_ref} total={total_log}s",
            )
        except Exception as erro:
            self.conexao.rollback()
            self.load_log.registrar_erro_db(
                "enviar_desempenho_pipeline", erro, cliente=f"data={data_ref}"
            )
            raise

    def fechar_db(self) -> None:
        if self._possui_conexao:
            self.db.fechar_db(self.cursor, self.conexao)


def enviar_desempenho_pipeline(
    data_ref: date,
    tempos_pipelines: Mapping[str, float],
    total: Optional[float] = None,
    status_pipelines: Optional[Mapping[str, str]] = None,
    db_settings: Optional[DatabaseSettings] = None,
    conexao_compartilhada: Optional[ConexaoDatabaseRivex] = None,
) -> None:
    """Função de envio dos dados de tempo de execução para ``indicadores.desempenho_pipeline``."""
    if not tempos_pipelines:
        return
    if conexao_compartilhada is not None:
        db = DatabaseDesempenhoPipeline(conexao_compartilhada=conexao_compartilhada)
        db.enviar_desempenho(
            data_ref=data_ref,
            tempos_pipelines=tempos_pipelines,
            status_pipelines=status_pipelines,
            total=total,
        )
        return

    with conexao_rivex(db_settings) as conn:
        db = DatabaseDesempenhoPipeline(conexao_compartilhada=conn)
        db.enviar_desempenho(
            data_ref=data_ref,
            tempos_pipelines=tempos_pipelines,
            status_pipelines=status_pipelines,
            total=total,
        )
