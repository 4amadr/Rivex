from __future__ import annotations

from typing import Optional

from src.rivex.config.settings import DatabaseSettings
from src.rivex.database.config_database import ConexaoDatabaseRivex, DatabaseBase
from src.rivex.domain.registros import ClienteRegistro, OperadorRegistro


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
