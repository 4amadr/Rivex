from __future__ import annotations

from typing import Any, Optional

from psycopg2 import sql

from src.rivex.config.settings import DatabaseSettings
from src.rivex.database.config_database import ConexaoDatabaseRivex
from src.rivex.utils.logging_config import LoadLogger

_VIEWS_PADRAO: dict[str, str] = {
    "callix": "vw_clientes_ativos",
    "ipbox": "vw_clientes_ipbox_ativos",
    "vonix": "vw_clientes_vonix_ativos",
}


class RepositorioCatalogoClientes:
    """Repositório unificado de catálogo de clientes com emissão determinística de IDs IDENTITY."""

    def __init__(
        self,
        discador: str,
        tabela_alvo: str,
        view_ativos: Optional[str] = None,
        schema: str = "clientes",
        conexao_compartilhada: Optional[ConexaoDatabaseRivex] = None,
        db_settings: Optional[DatabaseSettings] = None,
    ) -> None:
        self.discador = (discador or "").strip().lower()
        self.schema = (schema or "clientes").strip()
        self.tabela_alvo = (tabela_alvo or "").strip()
        self.view_ativos = (
            view_ativos.strip()
            if view_ativos
            else _VIEWS_PADRAO.get(self.discador, f"vw_{self.tabela_alvo}_ativos")
        )
        self.load_log = LoadLogger(self.discador or "database")
        self._possui_conexao = conexao_compartilhada is None
        self.db = conexao_compartilhada or ConexaoDatabaseRivex(db_settings=db_settings)
        self.cursor = self.db.cursor
        self.conexao = self.db.conexao

        self._ident_schema = sql.Identifier(self.schema)
        self._ident_tabela = sql.Identifier(self.schema, self.tabela_alvo)
        self._ident_view = sql.Identifier(self.schema, self.view_ativos)

        self._inicializar_estrutura()

    def _coluna_id_existe(self) -> bool:
        """Verificação defensiva garantindo que a coluna ``id`` existe antes de recriar a view."""
        self.cursor.execute(
            """
            SELECT 1
            FROM information_schema.columns
            WHERE table_schema = %s
              AND table_name = %s
              AND column_name = 'id'
            LIMIT 1;
            """,
            (self.schema, self.tabela_alvo),
        )
        return self.cursor.fetchone() is not None

    def _query_criar_tabela(self) -> sql.Composed:
        if self.discador == "callix":
            return sql.SQL(
                """
                CREATE TABLE IF NOT EXISTS {tabela} (
                    id INTEGER GENERATED ALWAYS AS IDENTITY (
                        START WITH 100000
                        INCREMENT BY 1
                        MINVALUE 100000
                        MAXVALUE 999999
                    ) PRIMARY KEY,
                    equipe TEXT NOT NULL UNIQUE,
                    url TEXT NOT NULL,
                    token TEXT,
                    ativo BOOLEAN NOT NULL DEFAULT TRUE,
                    operadores_contratados INTEGER NOT NULL DEFAULT 0,
                    atualizado_em TIMESTAMPTZ NOT NULL DEFAULT NOW()
                );
                """
            ).format(tabela=self._ident_tabela)

        return sql.SQL(
            """
            CREATE TABLE IF NOT EXISTS {tabela} (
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
        ).format(tabela=self._ident_tabela)

    def _query_criar_view(self) -> sql.Composed:
        if self.discador == "callix":
            return sql.SQL(
                """
                CREATE OR REPLACE VIEW {view} AS
                SELECT id, equipe, url, token, operadores_contratados
                FROM {tabela}
                WHERE ativo = TRUE
                  AND token IS NOT NULL
                  AND BTRIM(token) <> '';
                """
            ).format(view=self._ident_view, tabela=self._ident_tabela)

        return sql.SQL(
            """
            CREATE OR REPLACE VIEW {view} AS
            SELECT id, equipe, nome_fila
            FROM {tabela}
            WHERE ativo = TRUE;
            """
        ).format(view=self._ident_view, tabela=self._ident_tabela)

    def _inicializar_estrutura(self) -> None:
        try:
            self.cursor.execute(
                sql.SQL("CREATE SCHEMA IF NOT EXISTS {schema};").format(schema=self._ident_schema)
            )
            self.cursor.execute(self._query_criar_tabela())
            if not self._coluna_id_existe():
                raise RuntimeError(
                    f"Coluna 'id' ausente em {self.schema}.{self.tabela_alvo}. "
                    f"Execute a migração de bootstrap: "
                    f"ALTER TABLE {self.schema}.{self.tabela_alvo} "
                    f"ADD COLUMN IF NOT EXISTS id INTEGER GENERATED ALWAYS AS IDENTITY;"
                )
            self.cursor.execute(self._query_criar_view())
            self.conexao.commit()
        except Exception as erro:
            self.conexao.rollback()
            self.load_log.registrar_erro_db(f"inicializar_catalogo_{self.discador}", erro)
            raise

    def carregar_mapa_ids(self, apenas_ativos: bool = False) -> dict[str, int]:
        """Retorna mapeamento ``{equipe: id}`` persistido no catálogo do discador."""
        origem = self._ident_view if apenas_ativos else self._ident_tabela
        query = sql.SQL("SELECT equipe, id FROM {origem} ORDER BY equipe;").format(origem=origem)
        try:
            self.cursor.execute(query)
            return {equipe: int(cliente_id) for equipe, cliente_id in self.cursor.fetchall()}
        except Exception as erro:
            self.conexao.rollback()
            self.load_log.registrar_erro_db(f"carregar_mapa_ids_{self.discador}", erro)
            raise

    def garantir_id_cliente(self, equipe: str, nome_fila: Optional[str] = None) -> int:
        """Garante e retorna o ID único e imutável de 6 dígitos (IDENTITY) para ``equipe``."""
        equipe_norm = (equipe or "").strip()
        if not equipe_norm:
            raise ValueError("Campo 'equipe' não pode ser vazio.")

        nome_norm = (nome_fila or "").strip() or None
        query_insert = sql.SQL(
            """
            INSERT INTO {tabela} (equipe, nome_fila, ativo, atualizado_em)
            VALUES (%s, %s, TRUE, NOW())
            ON CONFLICT (equipe) DO NOTHING;
            """
        ).format(tabela=self._ident_tabela)
        query_select = sql.SQL("SELECT id FROM {tabela} WHERE equipe = %s;").format(
            tabela=self._ident_tabela
        )
        try:
            self.cursor.execute(query_insert, (equipe_norm, nome_norm))
            self.cursor.execute(query_select, (equipe_norm,))
            row = self.cursor.fetchone()
            self.conexao.commit()
            if not row:
                raise RuntimeError(
                    f"Não foi possível obter ID IDENTITY para equipe '{equipe_norm}'."
                )
            return int(row[0])
        except Exception as erro:
            self.conexao.rollback()
            self.load_log.registrar_erro_db(
                f"garantir_id_cliente_{self.discador}", erro, cliente=equipe_norm
            )
            raise

    def sincronizar_contas(self, contas: list[dict[str, Any]]) -> None:
        """Insere/atualiza contas do ambiente central (Callix) preservando ``id`` e ``token``."""
        if not contas:
            return
        equipes_atuais = [c["equipe"] for c in contas if c.get("equipe")]
        query_upsert = sql.SQL(
            """
            INSERT INTO {tabela} (
                equipe, url, ativo, operadores_contratados, atualizado_em
            )
            VALUES (%(equipe)s, %(url)s, %(ativo)s, %(operadores_contratados)s, NOW())
            ON CONFLICT (equipe) DO UPDATE SET
                url = EXCLUDED.url,
                ativo = EXCLUDED.ativo,
                operadores_contratados = EXCLUDED.operadores_contratados,
                atualizado_em = NOW();
            """
        ).format(tabela=self._ident_tabela)
        query_desativar = sql.SQL(
            """
            UPDATE {tabela}
            SET ativo = FALSE, atualizado_em = NOW()
            WHERE ativo = TRUE
              AND NOT (equipe = ANY(%s));
            """
        ).format(tabela=self._ident_tabela)
        try:
            self.cursor.executemany(query_upsert, contas)
            if equipes_atuais:
                self.cursor.execute(query_desativar, (equipes_atuais,))
            self.conexao.commit()
        except Exception as erro:
            self.conexao.rollback()
            self.load_log.registrar_erro_db(f"sincronizar_contas_{self.discador}", erro)
            raise

    def consultar_view(self) -> list[dict[str, Any]]:
        """Retorna clientes ativos com URL e token da view do catálogo (Callix)."""
        query = sql.SQL(
            "SELECT id, equipe, url, token, operadores_contratados FROM {view} ORDER BY equipe;"
        ).format(view=self._ident_view)
        try:
            self.cursor.execute(query)
            return [
                {
                    "id": int(cliente_id),
                    "cliente": equipe,
                    "url": url,
                    "token": token,
                    "operadores_contratados": int(operadores_contratados or 0),
                }
                for cliente_id, equipe, url, token, operadores_contratados in self.cursor.fetchall()
            ]
        except Exception as erro:
            self.conexao.rollback()
            self.load_log.registrar_erro_db(f"consultar_view_{self.discador}", erro)
            raise

    def listar_ativos_sem_token(self) -> list[str]:
        """Lista clientes marcados como ativos que ainda não possuem token cadastrado."""
        query = sql.SQL(
            """
            SELECT equipe
            FROM {tabela}
            WHERE ativo = TRUE
              AND (token IS NULL OR BTRIM(token) = '')
            ORDER BY equipe;
            """
        ).format(tabela=self._ident_tabela)
        try:
            self.cursor.execute(query)
            return [row[0] for row in self.cursor.fetchall()]
        except Exception as erro:
            self.conexao.rollback()
            self.load_log.registrar_erro_db(f"listar_ativos_sem_token_{self.discador}", erro)
            raise

    def listar_pendentes_sem_token(self) -> list[dict[str, Any]]:
        """Retorna clientes ativos sem token com metadados seguros (sem expor segredos)."""
        query = sql.SQL(
            """
            SELECT id, equipe, url
            FROM {tabela}
            WHERE ativo = TRUE
              AND (token IS NULL OR BTRIM(token) = '')
            ORDER BY equipe;
            """
        ).format(tabela=self._ident_tabela)
        try:
            self.cursor.execute(query)
            return [
                {
                    "id": int(cliente_id),
                    "equipe": equipe,
                    "url": url,
                    "token_status": "missing",
                }
                for cliente_id, equipe, url in self.cursor.fetchall()
            ]
        except Exception as erro:
            self.conexao.rollback()
            self.load_log.registrar_erro_db(f"listar_pendentes_sem_token_{self.discador}", erro)
            raise

    def obter_cliente_por_equipe(self, equipe: str) -> Optional[dict[str, Any]]:
        """Busca metadados básicos de uma equipe no catálogo (sem retornar o token)."""
        equipe_norm = (equipe or "").strip()
        if not equipe_norm:
            return None
        query = sql.SQL(
            """
            SELECT id, equipe, url, ativo,
                   (token IS NOT NULL AND BTRIM(token) <> '') AS possui_token
            FROM {tabela}
            WHERE equipe = %s;
            """
        ).format(tabela=self._ident_tabela)
        try:
            self.cursor.execute(query, (equipe_norm,))
            row = self.cursor.fetchone()
            if not row:
                return None
            cliente_id, nome_equipe, url, ativo, possui_token = row
            return {
                "id": int(cliente_id),
                "equipe": nome_equipe,
                "url": url,
                "ativo": bool(ativo),
                "token_status": "present" if possui_token else "missing",
            }
        except Exception as erro:
            self.conexao.rollback()
            self.load_log.registrar_erro_db(f"obter_cliente_{self.discador}", erro, cliente=equipe_norm)
            raise

    def atualizar_token_cliente(self, equipe: str, token: str) -> bool:
        """Atualiza o Bearer token de ``equipe`` de forma idempotente."""
        equipe_norm = (equipe or "").strip()
        token_norm = (token or "").strip()
        if not equipe_norm:
            raise ValueError("Campo 'equipe' não pode ser vazio.")
        if not token_norm:
            raise ValueError("Campo 'token' não pode ser vazio.")

        query = sql.SQL(
            """
            UPDATE {tabela}
            SET token = %s, atualizado_em = NOW()
            WHERE equipe = %s
            RETURNING id;
            """
        ).format(tabela=self._ident_tabela)
        try:
            self.cursor.execute(query, (token_norm, equipe_norm))
            row = self.cursor.fetchone()
            self.conexao.commit()
            return row is not None
        except Exception as erro:
            self.conexao.rollback()
            self.load_log.registrar_erro_db(
                f"atualizar_token_{self.discador}", erro, cliente=equipe_norm
            )
            raise

    def fechar(self) -> None:
        if self._possui_conexao:
            self.db.fechar_db(self.cursor, self.conexao)
