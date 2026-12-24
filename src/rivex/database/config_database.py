from __future__ import annotations

import os
from contextlib import contextmanager
from typing import Iterator, Optional

import psycopg2
from psycopg2 import OperationalError, sql
from dotenv import load_dotenv

from src.rivex.config.settings import DatabaseSettings
from src.rivex.domain.registros import ChamadaHoraRegistro, ClienteRegistro, OperadorRegistro
from src.rivex.utils.logging_config import LoadLogger, SystemLogger

QUERY_CRIAR_TABELA_CHAMADAS_HORA = """
    CREATE TABLE IF NOT EXISTS core.chamadas_cliente_hora (
        discador TEXT NOT NULL,
        tech INTEGER NOT NULL DEFAULT 0,
        equipe TEXT NOT NULL,
        data DATE NOT NULL,
        hora SMALLINT NOT NULL CHECK (hora >= 0 AND hora <= 23),
        chamadas INTEGER NOT NULL,
        completas INTEGER NOT NULL,
        recusadas INTEGER NOT NULL,
        abandonadas INTEGER NOT NULL,
        taxa_completamento DOUBLE PRECISION NOT NULL DEFAULT 0,
        rota_cliente TEXT,
        PRIMARY KEY (discador, tech, equipe, data, hora)
    );
"""

QUERY_INSERT_CHAMADAS_HORA = """
    INSERT INTO core.chamadas_cliente_hora (
        discador, tech, equipe, data, hora, chamadas, completas,
        recusadas, abandonadas, taxa_completamento, rota_cliente
    )
    VALUES (
        %(discador)s, %(tech)s, %(cliente)s, %(data)s, %(hora)s, %(chamadas)s,
        %(aceitas)s, %(recusadas)s, %(abandonadas)s, %(taxa_completamento)s, %(rota_cliente)s
    )
    ON CONFLICT (discador, tech, equipe, data, hora) DO UPDATE SET
        chamadas = EXCLUDED.chamadas,
        completas = EXCLUDED.completas,
        recusadas = EXCLUDED.recusadas,
        abandonadas = EXCLUDED.abandonadas,
        taxa_completamento = EXCLUDED.taxa_completamento,
        rota_cliente = EXCLUDED.rota_cliente;
"""


class ConexaoDatabaseRivex:
    def __init__(self, db_settings: Optional[DatabaseSettings] = None):
        self.system_log = SystemLogger("database")
        self._config = self._carregar_banco(db_settings)
        self.cursor, self.conexao = self.abrir_banco()

    def _carregar_banco(self, db_settings: Optional[DatabaseSettings]) -> dict:
        if db_settings is not None:
            return {
                "host": db_settings.host,
                "database": db_settings.database,
                "user": db_settings.user,
                "password": db_settings.password,
                "port": db_settings.port,
                "sslmode": db_settings.sslmode,
            }
        load_dotenv(interpolate=False)
        return {
            "host": os.getenv("HOST_DB"),
            "database": os.getenv("DATABASE_CONTECH"),
            "user": os.getenv("USER_DB"),
            "password": os.getenv("SENHA_DB"),
            "port": os.getenv("PORT_DB") or 5432,
            "sslmode": (os.getenv("SSLMODE_DB") or "prefer").strip(),
        }

    def abrir_banco(self):
        try:
            self.connection = psycopg2.connect(**self._config)
            self.system_log.info(
                "Conexão com banco de dados estabelecida",
                host=self._config.get("host"),
                database=self._config.get("database"),
            )
            return self.connection.cursor(), self.connection
        except OperationalError as erro_abrir_banco:
            self.system_log.erro("Falha operacional ao abrir banco de dados", erro=erro_abrir_banco)
            raise
        except UnicodeDecodeError as erro_decode:
            self.system_log.erro("Erro de decode nas variáveis de ambiente do banco", erro=erro_decode)
            raise

    def fechar_db(self, cursor=None, conexao=None):
        cur = cursor if cursor is not None else getattr(self, "cursor", None)
        conn = conexao if conexao is not None else getattr(self, "conexao", None)
        if cur:
            cur.close()
        if conn:
            conn.close()
            self.system_log.info("Conexão com banco de dados encerrada")

    def __enter__(self) -> "ConexaoDatabaseRivex":
        return self

    def __exit__(self, exc_type, exc_val, exc_tb) -> None:
        self.fechar_db()


@contextmanager
def conexao_rivex(db_settings: Optional[DatabaseSettings] = None) -> Iterator[ConexaoDatabaseRivex]:
    db = ConexaoDatabaseRivex(db_settings=db_settings)
    try:
        yield db
    finally:
        db.fechar_db()


class DatabaseBase:
    def __init__(
        self,
        query_insert_chamada: str,
        query_insert_operador: str,
        servico: str = "database",
        conexao_compartilhada: Optional[ConexaoDatabaseRivex] = None,
        db_settings: Optional[DatabaseSettings] = None,
    ):
        self._possui_conexao = conexao_compartilhada is None
        self.db = conexao_compartilhada or ConexaoDatabaseRivex(db_settings=db_settings)
        self.cursor = self.db.cursor
        self.conexao = self.db.conexao
        self.query_insert_chamada = query_insert_chamada
        self.query_insert_operador = query_insert_operador
        self.servico = (servico or "database").strip().lower()
        self.load_log = LoadLogger(servico)
        self._mapa_tech_trello: Optional[dict[str, int]] = None

    def _carregar_mapa_tech_trello(self) -> dict[str, int]:
        """Carrega mapa ``{equipe_normalizada: tech}`` a partir de ``core.clientes_cadastrados`` (Trello) e ``core.equipe_tech``."""
        if self._mapa_tech_trello is not None:
            return self._mapa_tech_trello

        from src.rivex.data_processing.administrativo.equipe_tech_matcher import (
            extrair_tech_da_equipe,
            normalizar_chave_nome,
        )

        mapa: dict[str, int] = {}
        try:
            with self.conexao.cursor() as cur:
                cur.execute(
                    """
                    SELECT equipe, tech
                    FROM core.equipe_tech
                    WHERE discador = %s AND tech IS NOT NULL;
                    """,
                    (self.servico,),
                )
                for row in cur.fetchall() or []:
                    if isinstance(row, (tuple, list)) and len(row) >= 2 and row[1] is not None:
                        mapa[normalizar_chave_nome(str(row[0]))] = int(row[1])

                cur.execute(
                    """
                    SELECT tech, cliente_nome
                    FROM core.clientes_cadastrados
                    ORDER BY CASE WHEN lower(btrim(status)) = 'ativo' THEN 0 ELSE 1 END, tech;
                    """
                )
                for row in cur.fetchall() or []:
                    if isinstance(row, (tuple, list)) and len(row) >= 2 and row[0] is not None:
                        chave = normalizar_chave_nome(str(row[1]))
                        if chave and chave not in mapa:
                            mapa[chave] = int(row[0])
                        tech_int = int(row[0])
                        mapa.setdefault(f"__tech__:{tech_int}", tech_int)
        except Exception:
            mapa = {}

        self._mapa_tech_trello = mapa
        return mapa

    def resolver_tech_trello(self, equipe: str, tech_fallback: int = 0) -> int:
        """Resolve ``tech`` usando ``core.clientes_cadastrados`` (Trello API) como fonte principal."""
        from src.rivex.data_processing.administrativo.equipe_tech_matcher import (
            extrair_tech_da_equipe,
            normalizar_chave_nome,
        )

        mapa = self._carregar_mapa_tech_trello()
        chave = normalizar_chave_nome(equipe)
        if chave and chave in mapa:
            return mapa[chave]
        if chave.endswith("contech") and len(chave) > 7:
            chave_sem_sufixo = chave[:-7]
            if chave_sem_sufixo in mapa:
                return mapa[chave_sem_sufixo]
        tech_regex = extrair_tech_da_equipe(equipe)
        if tech_regex and f"__tech__:{tech_regex}" in mapa:
            return tech_regex
        return int(tech_fallback or 0)

    def criar_tabelas(
        self,
        query_tabela_chamadas: str,
        query_tabela_agentes: str,
        migracoes: Optional[list[str]] = None,
        schema: Optional[str] = "core",
    ) -> None:
        try:
            if schema:
                self.cursor.execute(
                    sql.SQL("CREATE SCHEMA IF NOT EXISTS {};").format(sql.Identifier(schema))
                )
            self.cursor.execute(query_tabela_chamadas)
            self.cursor.execute(query_tabela_agentes)
            for sql_migracao in migracoes or []:
                self.cursor.execute(sql_migracao)
            self.conexao.commit()
        except psycopg2.Error as erro:
            self.conexao.rollback()
            self.load_log.registrar_erro_db("criar_tabelas", erro)
            raise

    def enviar_dados(
        self,
        dados_cliente: ClienteRegistro,
        agentes: list[OperadorRegistro],
    ) -> None:
        cliente_dict = dados_cliente.model_dump()
        tech_resolvida = self.resolver_tech_trello(
            cliente_dict.get("cliente", ""),
            int(cliente_dict.get("tech") or 0),
        )
        cliente_dict["tech"] = tech_resolvida
        agentes_dicts = []
        for agente in agentes:
            item = agente.model_dump()
            item["tech"] = self.resolver_tech_trello(
                item.get("cliente", ""),
                int(item.get("tech") or tech_resolvida),
            )
            agentes_dicts.append(item)
        try:
            self.cursor.execute(self.query_insert_chamada, cliente_dict)
            if agentes_dicts:
                self.cursor.executemany(self.query_insert_operador, agentes_dicts)
            self.conexao.commit()
            self.load_log.registrar_envio_db(
                "enviar_dados",
                total_agentes=len(agentes_dicts),
                cliente=dados_cliente.cliente,
            )
        except Exception as erro:
            self.conexao.rollback()
            self.load_log.registrar_erro_db(
                "enviar_dados", erro, cliente=dados_cliente.cliente
            )
            raise

    def enviar_chamadas_hora(
        self,
        registros_hora: list[ChamadaHoraRegistro],
        tech_fallback: int = 0,
        commit: bool = True,
    ) -> None:
        """Persiste registros horários em ``core.chamadas_cliente_hora``."""
        if not registros_hora:
            return
        itens: list[dict] = []
        for reg in registros_hora:
            item = reg.model_dump()
            item["discador"] = str(item.get("discador") or self.servico).strip().lower()
            item["tech"] = self.resolver_tech_trello(
                str(item.get("cliente") or ""),
                int(item.get("tech") or tech_fallback),
            )
            itens.append(item)
        try:
            self.cursor.executemany(QUERY_INSERT_CHAMADAS_HORA, itens)
            if commit:
                self.conexao.commit()
        except Exception as erro:
            if commit:
                self.conexao.rollback()
            self.load_log.registrar_erro_db(
                "enviar_chamadas_hora",
                erro,
                cliente=registros_hora[0].cliente,
            )
            raise

    def fechar_db(self) -> None:
        if self._possui_conexao:
            self.db.fechar_db(self.cursor, self.conexao)
