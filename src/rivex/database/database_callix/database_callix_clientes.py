from __future__ import annotations

from typing import Any, Optional

from src.rivex.config.settings import DatabaseSettings
from src.rivex.database.config_database import ConexaoDatabaseRivex
from src.rivex.utils.logging_config import LoadLogger


class DatabaseClientesCallix:
    """Gerencia contas Callix com ID IDENTITY de 6 dígitos em ``clientes.clientes_callix``."""

    def __init__(
        self,
        conexao_compartilhada: Optional[ConexaoDatabaseRivex] = None,
        db_settings: Optional[DatabaseSettings] = None,
    ) -> None:
        self.load_log = LoadLogger("callix")
        self._possui_conexao = conexao_compartilhada is None
        self.db = conexao_compartilhada or ConexaoDatabaseRivex(db_settings=db_settings)
        self.cursor = self.db.cursor
        self.conexao = self.db.conexao

        self.query_criar_schema = "CREATE SCHEMA IF NOT EXISTS clientes;"
        self.query_criar_tabela = """
            CREATE TABLE IF NOT EXISTS clientes.clientes_callix (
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
        self.query_migrar_tabela = r"""
            DO $$
            DECLARE
                pk_name TEXT;
                pk_def TEXT;
            BEGIN
                IF EXISTS (
                    SELECT 1 FROM information_schema.columns
                    WHERE table_schema = 'clientes' AND table_name = 'clientes_callix' AND column_name = 'cliente'
                ) AND NOT EXISTS (
                    SELECT 1 FROM information_schema.columns
                    WHERE table_schema = 'clientes' AND table_name = 'clientes_callix' AND column_name = 'equipe'
                ) THEN
                    ALTER TABLE clientes.clientes_callix RENAME COLUMN cliente TO equipe;
                END IF;

                IF EXISTS (
                    SELECT 1 FROM information_schema.columns
                    WHERE table_schema = 'clientes' AND table_name = 'clientes_callix' AND column_name = 'cliente_nome'
                ) AND NOT EXISTS (
                    SELECT 1 FROM information_schema.columns
                    WHERE table_schema = 'clientes' AND table_name = 'clientes_callix' AND column_name = 'equipe'
                ) THEN
                    ALTER TABLE clientes.clientes_callix RENAME COLUMN cliente_nome TO equipe;
                END IF;

                IF EXISTS (
                    SELECT 1 FROM information_schema.columns
                    WHERE table_schema = 'clientes' AND table_name = 'clientes_callix' AND column_name = 'cliente_token'
                ) AND NOT EXISTS (
                    SELECT 1 FROM information_schema.columns
                    WHERE table_schema = 'clientes' AND table_name = 'clientes_callix' AND column_name = 'token'
                ) THEN
                    ALTER TABLE clientes.clientes_callix RENAME COLUMN cliente_token TO token;
                END IF;

                ALTER TABLE clientes.clientes_callix ADD COLUMN IF NOT EXISTS url TEXT;
                ALTER TABLE clientes.clientes_callix ADD COLUMN IF NOT EXISTS token TEXT;
                ALTER TABLE clientes.clientes_callix ADD COLUMN IF NOT EXISTS ativo BOOLEAN NOT NULL DEFAULT TRUE;
                ALTER TABLE clientes.clientes_callix ADD COLUMN IF NOT EXISTS operadores_contratados INTEGER NOT NULL DEFAULT 0;
                ALTER TABLE clientes.clientes_callix ADD COLUMN IF NOT EXISTS atualizado_em TIMESTAMPTZ NOT NULL DEFAULT NOW();

                UPDATE clientes.clientes_callix
                SET url = 'https://' || REGEXP_REPLACE(
                    REGEXP_REPLACE(LOWER(TRIM(equipe)), '\.callix\.com\.br$', ''),
                    '\s+',
                    '',
                    'g'
                ) || '.callix.com.br'
                WHERE url IS NULL
                   OR BTRIM(url) = ''
                   OR url LIKE '%.callix.com.br.callix.com.br%'
                   OR url LIKE '% %';

                ALTER TABLE clientes.clientes_callix ALTER COLUMN url SET NOT NULL;

                IF NOT EXISTS (
                    SELECT 1 FROM information_schema.columns
                    WHERE table_schema = 'clientes' AND table_name = 'clientes_callix' AND column_name = 'id'
                ) THEN
                    SELECT conname INTO pk_name
                    FROM pg_constraint
                    WHERE conrelid = 'clientes.clientes_callix'::regclass AND contype = 'p'
                    LIMIT 1;
                    IF pk_name IS NOT NULL THEN
                        EXECUTE format('ALTER TABLE clientes.clientes_callix DROP CONSTRAINT %I', pk_name);
                    END IF;

                    ALTER TABLE clientes.clientes_callix
                        ADD COLUMN id INTEGER GENERATED ALWAYS AS IDENTITY (
                            START WITH 100000
                            INCREMENT BY 1
                            MINVALUE 100000
                            MAXVALUE 999999
                        );
                    ALTER TABLE clientes.clientes_callix ADD PRIMARY KEY (id);
                END IF;

                IF NOT EXISTS (
                    SELECT 1 FROM pg_constraint
                    WHERE conrelid = 'clientes.clientes_callix'::regclass
                      AND contype IN ('u', 'p')
                      AND pg_get_constraintdef(oid) LIKE '%(equipe)%'
                ) THEN
                    ALTER TABLE clientes.clientes_callix ADD CONSTRAINT uq_clientes_callix_equipe UNIQUE (equipe);
                END IF;
            END $$;
        """
        self.query_dropar_view = "DROP VIEW IF EXISTS clientes.vw_clientes_ativos;"
        self.query_criar_view = """
            CREATE OR REPLACE VIEW clientes.vw_clientes_ativos AS
            SELECT
                id,
                equipe,
                url,
                token,
                operadores_contratados
            FROM clientes.clientes_callix
            WHERE ativo = TRUE
              AND token IS NOT NULL
              AND BTRIM(token) <> '';
        """
        self.query_upsert_conta = """
            INSERT INTO clientes.clientes_callix (
                equipe, url, ativo, operadores_contratados, atualizado_em
            )
            VALUES (%(equipe)s, %(url)s, %(ativo)s, %(operadores_contratados)s, NOW())
            ON CONFLICT (equipe) DO UPDATE SET
                url = EXCLUDED.url,
                ativo = EXCLUDED.ativo,
                operadores_contratados = EXCLUDED.operadores_contratados,
                atualizado_em = NOW();
        """
        self.query_consultar_ativos = """
            SELECT id, equipe, url, token, operadores_contratados
            FROM clientes.vw_clientes_ativos
            ORDER BY equipe;
        """
        self.query_ativos_sem_token = """
            SELECT equipe
            FROM clientes.clientes_callix
            WHERE ativo = TRUE
              AND (token IS NULL OR BTRIM(token) = '')
            ORDER BY equipe;
        """

        try:
            self.cursor.execute(self.query_criar_schema)
            self.cursor.execute(self.query_criar_tabela)
            self.cursor.execute(self.query_dropar_view)
            self.cursor.execute(self.query_migrar_tabela)
            self.cursor.execute(self.query_criar_view)
            self.conexao.commit()
        except Exception as erro:
            self.conexao.rollback()
            self.load_log.registrar_erro_db("inicializar_clientes_callix", erro)
            raise

    def sincronizar_contas(self, contas: list[dict[str, Any]]) -> None:
        """Insere/atualiza contas do ambiente central (preservando ``id`` e ``token``) e desativa órfãs."""
        if not contas:
            return
        equipes_atuais = [c["equipe"] for c in contas if c.get("equipe")]
        try:
            self.cursor.executemany(self.query_upsert_conta, contas)
            if equipes_atuais:
                self.cursor.execute(
                    """
                    UPDATE clientes.clientes_callix
                    SET ativo = FALSE, atualizado_em = NOW()
                    WHERE ativo = TRUE
                      AND NOT (equipe = ANY(%s));
                    """,
                    (equipes_atuais,),
                )
            self.conexao.commit()
        except Exception as erro:
            self.conexao.rollback()
            self.load_log.registrar_erro_db("sincronizar_contas_callix", erro)
            raise

    def consultar_view(self) -> list[dict[str, Any]]:
        """Retorna clientes ativos com URL e token da view ``clientes.vw_clientes_ativos``."""
        try:
            self.cursor.execute(self.query_consultar_ativos)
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
            self.load_log.registrar_erro_db("consultar_view_callix", erro)
            raise

    def listar_ativos_sem_token(self) -> list[str]:
        """Lista clientes marcados como ativos que ainda não possuem token cadastrado."""
        try:
            self.cursor.execute(self.query_ativos_sem_token)
            return [row[0] for row in self.cursor.fetchall()]
        except Exception as erro:
            self.conexao.rollback()
            self.load_log.registrar_erro_db("listar_ativos_sem_token_callix", erro)
            raise

    def fechar(self) -> None:
        if self._possui_conexao:
            self.db.fechar_db(self.cursor, self.conexao)
