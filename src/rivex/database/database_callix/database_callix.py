from __future__ import annotations

from typing import Optional

from src.rivex.config.settings import DatabaseSettings
from src.rivex.database.config_database import ConexaoDatabaseRivex, DatabaseBase
from src.rivex.domain.registros import ClienteRegistro, OperadorRegistro


def _migracao_renomear_para_equipe(tabela: str) -> str:
    return f"""
        DO $$
        BEGIN
            IF EXISTS (
                SELECT 1 FROM information_schema.columns
                WHERE table_schema = 'dados_discador'
                  AND table_name = '{tabela}'
                  AND column_name = 'cliente_nome'
            ) AND NOT EXISTS (
                SELECT 1 FROM information_schema.columns
                WHERE table_schema = 'dados_discador'
                  AND table_name = '{tabela}'
                  AND column_name = 'equipe'
            ) THEN
                ALTER TABLE dados_discador.{tabela} RENAME COLUMN cliente_nome TO equipe;
            END IF;
        END $$;
    """


class DatabaseCallix:
    def __init__(
        self,
        conexao_compartilhada: Optional[ConexaoDatabaseRivex] = None,
        db_settings: Optional[DatabaseSettings] = None,
    ) -> None:
        self.query_criar_tabela_chamadas = """
            CREATE TABLE IF NOT EXISTS dados_discador.chamadas_cliente_callix (
                id INTEGER NOT NULL,
                equipe TEXT NOT NULL,
                data DATE NOT NULL,
                chamadas INTEGER NOT NULL,
                completas INTEGER NOT NULL,
                recusadas INTEGER NOT NULL,
                abandonadas INTEGER NOT NULL,
                agressividade FLOAT NOT NULL,
                operadores_contratados INTEGER NOT NULL DEFAULT 0,
                valor_cliente NUMERIC(12, 2) NOT NULL DEFAULT 0.00,
                rota_cliente TEXT,
                PRIMARY KEY (id, data)
            );
        """
        self.query_criar_tabela_agentes = """
            CREATE TABLE IF NOT EXISTS dados_discador.chamadas_agente_callix (
                id INTEGER NOT NULL,
                equipe TEXT NOT NULL,
                data DATE NOT NULL,
                nome_agente TEXT NOT NULL,
                chamadas_agente INTEGER NOT NULL,
                PRIMARY KEY (id, data, nome_agente)
            );
        """
        self.migracoes = [
            _migracao_renomear_para_equipe("chamadas_cliente_callix"),
            _migracao_renomear_para_equipe("chamadas_agente_callix"),
            "ALTER TABLE dados_discador.chamadas_cliente_callix ADD COLUMN IF NOT EXISTS id INTEGER;",
            "ALTER TABLE dados_discador.chamadas_cliente_callix ADD COLUMN IF NOT EXISTS operadores_contratados INTEGER NOT NULL DEFAULT 0;",
            "ALTER TABLE dados_discador.chamadas_cliente_callix ADD COLUMN IF NOT EXISTS valor_cliente NUMERIC(12, 2) NOT NULL DEFAULT 0.00;",
            "ALTER TABLE dados_discador.chamadas_cliente_callix ADD COLUMN IF NOT EXISTS rota_cliente TEXT;",
            "ALTER TABLE dados_discador.chamadas_cliente_callix DROP COLUMN IF EXISTS tech;",
            "ALTER TABLE dados_discador.chamadas_agente_callix ADD COLUMN IF NOT EXISTS id INTEGER;",
            "ALTER TABLE dados_discador.chamadas_agente_callix DROP COLUMN IF EXISTS tech;",
            """
            UPDATE dados_discador.chamadas_cliente_callix t
            SET id = cc.id
            FROM clientes.clientes_callix cc
            WHERE (cc.equipe = t.equipe OR cc.equipe = t.equipe || 'contech')
              AND t.id IS NULL;
            """,
            """
            UPDATE dados_discador.chamadas_agente_callix t
            SET id = cc.id
            FROM clientes.clientes_callix cc
            WHERE (cc.equipe = t.equipe OR cc.equipe = t.equipe || 'contech')
              AND t.id IS NULL;
            """,
            "DELETE FROM dados_discador.chamadas_cliente_callix WHERE id IS NULL;",
            "DELETE FROM dados_discador.chamadas_agente_callix WHERE id IS NULL;",
            "ALTER TABLE dados_discador.chamadas_cliente_callix ALTER COLUMN id SET NOT NULL;",
            "ALTER TABLE dados_discador.chamadas_agente_callix ALTER COLUMN id SET NOT NULL;",
            """
            DO $$
            DECLARE
                pk_name TEXT;
                pk_def TEXT;
            BEGIN
                SELECT conname, pg_get_constraintdef(oid)
                INTO pk_name, pk_def
                FROM pg_constraint
                WHERE conrelid = 'dados_discador.chamadas_cliente_callix'::regclass
                  AND contype = 'p'
                LIMIT 1;

                IF pk_name IS NOT NULL AND pk_def <> 'PRIMARY KEY (id, data)' THEN
                    EXECUTE format(
                        'ALTER TABLE dados_discador.chamadas_cliente_callix DROP CONSTRAINT %I',
                        pk_name
                    );
                    pk_name := NULL;
                END IF;

                IF pk_name IS NULL THEN
                    DELETE FROM dados_discador.chamadas_cliente_callix a
                    USING dados_discador.chamadas_cliente_callix b
                    WHERE a.ctid < b.ctid AND a.id = b.id AND a.data = b.data;
                    ALTER TABLE dados_discador.chamadas_cliente_callix ADD PRIMARY KEY (id, data);
                END IF;
            END $$;
            """,
            """
            DO $$
            DECLARE
                pk_name TEXT;
                pk_def TEXT;
            BEGIN
                SELECT conname, pg_get_constraintdef(oid)
                INTO pk_name, pk_def
                FROM pg_constraint
                WHERE conrelid = 'dados_discador.chamadas_agente_callix'::regclass
                  AND contype = 'p'
                LIMIT 1;

                IF pk_name IS NOT NULL AND pk_def <> 'PRIMARY KEY (id, data, nome_agente)' THEN
                    EXECUTE format(
                        'ALTER TABLE dados_discador.chamadas_agente_callix DROP CONSTRAINT %I',
                        pk_name
                    );
                    pk_name := NULL;
                END IF;

                IF pk_name IS NULL THEN
                    DELETE FROM dados_discador.chamadas_agente_callix a
                    USING dados_discador.chamadas_agente_callix b
                    WHERE a.ctid < b.ctid
                      AND a.id = b.id
                      AND a.data = b.data
                      AND a.nome_agente = b.nome_agente;
                    ALTER TABLE dados_discador.chamadas_agente_callix
                        ADD PRIMARY KEY (id, data, nome_agente);
                END IF;
            END $$;
            """,
        ]
        self.query_chamadas = """
            INSERT INTO dados_discador.chamadas_cliente_callix (
                id, equipe, data, chamadas, completas, recusadas,
                abandonadas, agressividade, operadores_contratados, valor_cliente, rota_cliente
            )
            VALUES (
                %(id)s, %(cliente)s, %(data)s, %(chamadas)s, %(aceitas)s,
                %(recusadas)s, %(abandonadas)s, %(agressividade)s,
                %(operadores_contratados)s, %(lucro_empresa)s, %(rota_cliente)s
            )
            ON CONFLICT (id, data) DO UPDATE SET
                equipe = EXCLUDED.equipe,
                chamadas = EXCLUDED.chamadas,
                completas = EXCLUDED.completas,
                recusadas = EXCLUDED.recusadas,
                abandonadas = EXCLUDED.abandonadas,
                agressividade = EXCLUDED.agressividade,
                operadores_contratados = EXCLUDED.operadores_contratados,
                valor_cliente = EXCLUDED.valor_cliente,
                rota_cliente = EXCLUDED.rota_cliente;
        """
        self.query_agentes = """
            INSERT INTO dados_discador.chamadas_agente_callix (
                id, equipe, data, nome_agente, chamadas_agente
            )
            VALUES (
                %(id)s, %(cliente)s, %(data)s, %(nome_operador)s, %(chamada_aceita)s
            )
            ON CONFLICT (id, data, nome_agente) DO UPDATE SET
                equipe = EXCLUDED.equipe,
                chamadas_agente = EXCLUDED.chamadas_agente;
        """

        self.db = DatabaseBase(
            query_insert_chamada=self.query_chamadas,
            query_insert_operador=self.query_agentes,
            servico="callix",
            conexao_compartilhada=conexao_compartilhada,
            db_settings=db_settings,
        )
        self.db.criar_tabelas(
            query_tabela_chamadas=self.query_criar_tabela_chamadas,
            query_tabela_agentes=self.query_criar_tabela_agentes,
            migracoes=self.migracoes,
        )

    def db_callix(self, dados_chamadas: ClienteRegistro, agentes: list[OperadorRegistro]) -> None:
        tem_operador_real = any(a.nome_operador != "sem agente" for a in agentes)
        cliente_dict = dados_chamadas.model_dump()
        agentes_dicts = [agente.model_dump() for agente in agentes]
        try:
            self.db.cursor.execute(self.query_chamadas, cliente_dict)
            if tem_operador_real:
                self.db.cursor.execute(
                    """
                    DELETE FROM dados_discador.chamadas_agente_callix
                    WHERE id = %s AND data = %s AND nome_agente = 'sem agente';
                    """,
                    (dados_chamadas.id, dados_chamadas.data),
                )
            if agentes_dicts:
                self.db.cursor.executemany(self.query_agentes, agentes_dicts)
            self.db.conexao.commit()
            self.db.load_log.registrar_envio_db(
                "enviar_dados",
                total_agentes=len(agentes_dicts),
                cliente=dados_chamadas.cliente,
            )
        except Exception as erro:
            self.db.conexao.rollback()
            self.db.load_log.registrar_erro_db(
                "enviar_dados", erro, cliente=dados_chamadas.cliente
            )
            raise

    def fechar(self) -> None:
        self.db.fechar_db()
