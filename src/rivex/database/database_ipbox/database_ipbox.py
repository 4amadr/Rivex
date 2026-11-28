from __future__ import annotations

from typing import Optional

from src.rivex.config.settings import DatabaseSettings
from src.rivex.database.config_database import ConexaoDatabaseRivex, DatabaseBase
from src.rivex.database.database_callix.database_callix import _migracao_renomear_para_equipe
from src.rivex.domain.registros import ClienteRegistro, OperadorRegistro


class DatabaseIpbox:
    def __init__(
        self,
        conexao_compartilhada: Optional[ConexaoDatabaseRivex] = None,
        db_settings: Optional[DatabaseSettings] = None,
    ):
        self.query_criar_tabela_chamadas = """
            CREATE TABLE IF NOT EXISTS dados_discador.chamadas_cliente_ipbox (
                id INTEGER NOT NULL,
                equipe TEXT NOT NULL,
                data DATE NOT NULL,
                chamadas INTEGER NOT NULL,
                completas INTEGER NOT NULL,
                recusadas INTEGER NOT NULL,
                abandonadas INTEGER NOT NULL,
                agressividade FLOAT NOT NULL,
                operadores_contratados INTEGER NOT NULL DEFAULT 0,
                rota_cliente TEXT,
                PRIMARY KEY (id, data)
            );
        """
        self.query_criar_tabela_agentes = """
            CREATE TABLE IF NOT EXISTS dados_discador.chamadas_agente_ipbox (
                id INTEGER NOT NULL,
                equipe TEXT NOT NULL,
                data DATE NOT NULL,
                nome_agente TEXT NOT NULL,
                chamadas_agente INTEGER NOT NULL,
                PRIMARY KEY (id, data, nome_agente)
            );
        """
        self.migracoes = [
            _migracao_renomear_para_equipe("chamadas_cliente_ipbox"),
            _migracao_renomear_para_equipe("chamadas_agente_ipbox"),
            "ALTER TABLE dados_discador.chamadas_cliente_ipbox ADD COLUMN IF NOT EXISTS id INTEGER;",
            "ALTER TABLE dados_discador.chamadas_cliente_ipbox ADD COLUMN IF NOT EXISTS operadores_contratados INTEGER NOT NULL DEFAULT 0;",
            "ALTER TABLE dados_discador.chamadas_cliente_ipbox ADD COLUMN IF NOT EXISTS rota_cliente TEXT;",
            "ALTER TABLE dados_discador.chamadas_cliente_ipbox DROP COLUMN IF EXISTS tech_cliente;",
            "DELETE FROM dados_discador.chamadas_cliente_ipbox WHERE id IS NULL;",
            "ALTER TABLE dados_discador.chamadas_cliente_ipbox ALTER COLUMN id SET NOT NULL;",
            """
            DO $$
            DECLARE
                pk_name TEXT;
                pk_def TEXT;
            BEGIN
                SELECT conname, pg_get_constraintdef(oid)
                INTO pk_name, pk_def
                FROM pg_constraint
                WHERE conrelid = 'dados_discador.chamadas_cliente_ipbox'::regclass
                  AND contype = 'p'
                LIMIT 1;

                IF pk_name IS NOT NULL AND pk_def <> 'PRIMARY KEY (id, data)' THEN
                    EXECUTE format(
                        'ALTER TABLE dados_discador.chamadas_cliente_ipbox DROP CONSTRAINT %I',
                        pk_name
                    );
                    pk_name := NULL;
                END IF;

                IF pk_name IS NULL THEN
                    DELETE FROM dados_discador.chamadas_cliente_ipbox a
                    USING dados_discador.chamadas_cliente_ipbox b
                    WHERE a.ctid < b.ctid
                      AND a.id = b.id
                      AND a.data = b.data;
                    ALTER TABLE dados_discador.chamadas_cliente_ipbox
                        ADD PRIMARY KEY (id, data);
                END IF;
            END $$;
            """,
            "ALTER TABLE dados_discador.chamadas_agente_ipbox ADD COLUMN IF NOT EXISTS id INTEGER;",
            "ALTER TABLE dados_discador.chamadas_agente_ipbox DROP COLUMN IF EXISTS tech;",
            "DELETE FROM dados_discador.chamadas_agente_ipbox WHERE id IS NULL;",
            "ALTER TABLE dados_discador.chamadas_agente_ipbox ALTER COLUMN id SET NOT NULL;",
            """
            DO $$
            DECLARE
                pk_name TEXT;
                pk_def TEXT;
            BEGIN
                SELECT conname, pg_get_constraintdef(oid)
                INTO pk_name, pk_def
                FROM pg_constraint
                WHERE conrelid = 'dados_discador.chamadas_agente_ipbox'::regclass
                  AND contype = 'p'
                LIMIT 1;

                IF pk_name IS NOT NULL AND pk_def <> 'PRIMARY KEY (id, data, nome_agente)' THEN
                    EXECUTE format(
                        'ALTER TABLE dados_discador.chamadas_agente_ipbox DROP CONSTRAINT %I',
                        pk_name
                    );
                    pk_name := NULL;
                END IF;

                IF pk_name IS NULL THEN
                    DELETE FROM dados_discador.chamadas_agente_ipbox a
                    USING dados_discador.chamadas_agente_ipbox b
                    WHERE a.ctid < b.ctid
                      AND a.id = b.id
                      AND a.data = b.data
                      AND a.nome_agente = b.nome_agente;
                    ALTER TABLE dados_discador.chamadas_agente_ipbox
                        ADD PRIMARY KEY (id, data, nome_agente);
                END IF;
            END $$;
            """,
        ]
        self.query_chamadas = """
            INSERT INTO dados_discador.chamadas_cliente_ipbox (
                id, equipe, data, chamadas, completas,
                recusadas, abandonadas, agressividade, operadores_contratados, rota_cliente
            )
            VALUES (
                %(id)s, %(cliente)s, %(data)s, %(chamadas)s, %(aceitas)s,
                %(recusadas)s, %(abandonadas)s, %(agressividade)s, %(operadores_contratados)s, %(rota_cliente)s
            )
            ON CONFLICT (id, data) DO UPDATE SET
                equipe = EXCLUDED.equipe,
                chamadas = EXCLUDED.chamadas,
                completas = EXCLUDED.completas,
                recusadas = EXCLUDED.recusadas,
                abandonadas = EXCLUDED.abandonadas,
                agressividade = EXCLUDED.agressividade,
                operadores_contratados = EXCLUDED.operadores_contratados,
                rota_cliente = EXCLUDED.rota_cliente;
        """
        self.query_agentes = """
            INSERT INTO dados_discador.chamadas_agente_ipbox (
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
            servico="ipbox",
            conexao_compartilhada=conexao_compartilhada,
            db_settings=db_settings,
        )
        self.db.criar_tabelas(
            query_tabela_chamadas=self.query_criar_tabela_chamadas,
            query_tabela_agentes=self.query_criar_tabela_agentes,
            migracoes=self.migracoes,
        )

    def db_ipbox(self, dados_chamadas: ClienteRegistro, agentes: list[OperadorRegistro]) -> None:
        self.db.enviar_dados(dados_chamadas, agentes)

    def fechar_db_ipbox(self) -> None:
        self.db.fechar_db()
