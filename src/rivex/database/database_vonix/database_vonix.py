from __future__ import annotations

from typing import Any, Optional

from src.rivex.config.settings import DatabaseSettings
from src.rivex.database.config_database import ConexaoDatabaseRivex, DatabaseBase
from src.rivex.domain.registros import ClienteRegistro, OperadorRegistro


class DatabaseVonix:
    def __init__(
        self,
        conexao_compartilhada: Optional[ConexaoDatabaseRivex] = None,
        db_settings: Optional[DatabaseSettings] = None,
    ):
        self.query_criar_tabela_chamadas = """
            CREATE TABLE IF NOT EXISTS dados_discador.chamadas_cliente_vonix (
                id INTEGER NOT NULL,
                equipe TEXT NOT NULL,
                data DATE NOT NULL,
                chamadas INTEGER NOT NULL,
                completas INTEGER NOT NULL,
                recusadas INTEGER NOT NULL,
                abandonadas INTEGER NOT NULL,
                agressividade FLOAT NOT NULL,
                rota_cliente TEXT,
                PRIMARY KEY (id, data)
            );
        """
        self.query_criar_tabela_agentes = """
            CREATE TABLE IF NOT EXISTS dados_discador.lic_vonix (
                matricula TEXT NOT NULL,
                id INTEGER NOT NULL,
                nome_operador TEXT NOT NULL,
                fila TEXT NOT NULL,
                data DATE NOT NULL,
                PRIMARY KEY (matricula, data)
            );
        """
        self.query_chamadas = """
            INSERT INTO dados_discador.chamadas_cliente_vonix (
                id, equipe, data, chamadas, completas,
                recusadas, abandonadas, agressividade, rota_cliente
            )
            VALUES (
                %(id)s, %(cliente)s, %(data)s, %(chamadas)s, %(aceitas)s,
                %(recusadas)s, %(abandonadas)s, %(agressividade)s, %(rota_cliente)s
            )
            ON CONFLICT (id, data) DO UPDATE SET
                equipe = EXCLUDED.equipe,
                chamadas = EXCLUDED.chamadas,
                completas = EXCLUDED.completas,
                recusadas = EXCLUDED.recusadas,
                abandonadas = EXCLUDED.abandonadas,
                agressividade = EXCLUDED.agressividade,
                rota_cliente = EXCLUDED.rota_cliente;
        """
        self.query_agentes = """
            INSERT INTO dados_discador.lic_vonix (
                matricula, id, nome_operador, fila, data
            )
            VALUES (
                %(matricula)s, %(id)s, %(nome_operador)s, %(fila)s, %(data)s
            )
            ON CONFLICT (matricula, data) DO UPDATE SET
                id = EXCLUDED.id,
                nome_operador = EXCLUDED.nome_operador,
                fila = EXCLUDED.fila;
        """

        self.db = DatabaseBase(
            query_insert_chamada=self.query_chamadas,
            query_insert_operador=self.query_agentes,
            servico="vonix",
            conexao_compartilhada=conexao_compartilhada,
            db_settings=db_settings,
        )
        self.db.criar_tabelas(
            self.query_criar_tabela_chamadas,
            self.query_criar_tabela_agentes,
        )

    def db_vonix(
        self,
        dados_chamadas: ClienteRegistro,
        agentes: list[dict[str, Any]] | list[OperadorRegistro],
    ) -> None:
        cliente_dict = dados_chamadas.model_dump()
        agentes_dicts: list[dict[str, Any]] = []
        for agente in agentes:
            if isinstance(agente, dict):
                agentes_dicts.append(agente)
            else:
                agentes_dicts.append(
                    {
                        "matricula": agente.operador_id or str(agente.id),
                        "id": dados_chamadas.id,
                        "nome_operador": agente.nome_operador,
                        "fila": agente.cliente,
                        "data": agente.data,
                    }
                )

        try:
            self.db.cursor.execute(self.query_chamadas, cliente_dict)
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

    def fechar_db_vonix(self) -> None:
        self.db.fechar_db()
