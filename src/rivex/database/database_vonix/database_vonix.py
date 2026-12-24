from __future__ import annotations

from typing import Any, Optional

from src.rivex.config.settings import DatabaseSettings
from src.rivex.database.config_database import (
    QUERY_CRIAR_TABELA_CHAMADAS_HORA,
    ConexaoDatabaseRivex,
    DatabaseBase,
)
from src.rivex.domain.registros import ChamadaHoraRegistro, ClienteRegistro, OperadorRegistro


class DatabaseVonix:
    def __init__(
        self,
        conexao_compartilhada: Optional[ConexaoDatabaseRivex] = None,
        db_settings: Optional[DatabaseSettings] = None,
    ):
        self.query_criar_tabela_chamadas = """
            CREATE TABLE IF NOT EXISTS core.chamadas_cliente (
                discador TEXT NOT NULL,
                tech INTEGER NOT NULL DEFAULT 0,
                equipe TEXT NOT NULL,
                data DATE NOT NULL,
                chamadas INTEGER NOT NULL,
                completas INTEGER NOT NULL,
                recusadas INTEGER NOT NULL,
                abandonadas INTEGER NOT NULL,
                agressividade DOUBLE PRECISION NOT NULL DEFAULT 0,
                operadores_contratados INTEGER NOT NULL DEFAULT 0,
                valor_cliente NUMERIC(12, 2) NOT NULL DEFAULT 0.00,
                rota_cliente TEXT,
                PRIMARY KEY (discador, tech, equipe, data)
            );
        """
        self.query_criar_tabela_agentes = """
            CREATE TABLE IF NOT EXISTS core.lic_clientes (
                discador TEXT NOT NULL,
                matricula TEXT NOT NULL DEFAULT '',
                id INTEGER,
                tech INTEGER NOT NULL DEFAULT 0,
                equipe TEXT NOT NULL,
                nome_operador TEXT NOT NULL,
                data DATE NOT NULL,
                ativo BOOLEAN NOT NULL DEFAULT TRUE,
                atualizado_em TIMESTAMPTZ NOT NULL DEFAULT NOW(),
                PRIMARY KEY (discador, equipe, matricula, nome_operador, data)
            );
        """
        self.query_criar_tabela_chamadas_agentes = """
            CREATE TABLE IF NOT EXISTS core.chamadas_agente (
                discador TEXT NOT NULL,
                tech INTEGER NOT NULL DEFAULT 0,
                equipe TEXT NOT NULL,
                data DATE NOT NULL,
                nome_agente TEXT NOT NULL,
                chamadas_agente INTEGER NOT NULL,
                PRIMARY KEY (discador, tech, equipe, data, nome_agente)
            );
        """
        self.query_chamadas = """
            INSERT INTO core.chamadas_cliente (
                discador, tech, equipe, data, chamadas, completas,
                recusadas, abandonadas, agressividade, rota_cliente
            )
            VALUES (
                'vonix', %(tech)s, %(cliente)s, %(data)s, %(chamadas)s, %(aceitas)s,
                %(recusadas)s, %(abandonadas)s, %(agressividade)s, %(rota_cliente)s
            )
            ON CONFLICT (discador, tech, equipe, data) DO UPDATE SET
                chamadas = EXCLUDED.chamadas,
                completas = EXCLUDED.completas,
                recusadas = EXCLUDED.recusadas,
                abandonadas = EXCLUDED.abandonadas,
                agressividade = EXCLUDED.agressividade,
                rota_cliente = EXCLUDED.rota_cliente;
        """
        self.query_agentes = """
            INSERT INTO core.lic_clientes (
                discador, matricula, id, tech, equipe, nome_operador, data
            )
            VALUES (
                'vonix', %(matricula)s, %(id)s, %(tech)s, %(fila)s, %(nome_operador)s, %(data)s
            )
            ON CONFLICT (discador, equipe, matricula, nome_operador, data) DO UPDATE SET
                id = EXCLUDED.id,
                tech = EXCLUDED.tech,
                atualizado_em = NOW();
        """
        self.query_chamadas_agentes = """
            INSERT INTO core.chamadas_agente (
                discador, tech, equipe, data, nome_agente, chamadas_agente
            )
            VALUES (
                'vonix', %(tech)s, %(equipe)s, %(data)s, %(nome_agente)s, %(chamadas_agente)s
            )
            ON CONFLICT (discador, tech, equipe, data, nome_agente) DO UPDATE SET
                chamadas_agente = EXCLUDED.chamadas_agente;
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
            migracoes=[
                self.query_criar_tabela_chamadas_agentes,
                QUERY_CRIAR_TABELA_CHAMADAS_HORA,
            ],
        )

    def db_vonix(
        self,
        dados_chamadas: ClienteRegistro,
        agentes: list[dict[str, Any]] | list[OperadorRegistro],
        chamadas_agentes: list[dict[str, Any]] | list[OperadorRegistro] | None = None,
        chamadas_hora: list[ChamadaHoraRegistro] | None = None,
    ) -> None:
        cliente_dict = dados_chamadas.model_dump()
        tech_trello = self.db.resolver_tech_trello(
            cliente_dict.get("cliente", ""),
            int(cliente_dict.get("tech") or 0),
        )
        cliente_dict["tech"] = tech_trello
        agentes_dicts: list[dict[str, Any]] = []
        for agente in agentes:
            if isinstance(agente, dict):
                item_ag = dict(agente)
                item_ag["tech"] = self.db.resolver_tech_trello(
                    str(item_ag.get("fila") or cliente_dict.get("cliente") or ""),
                    int(item_ag.get("tech") or tech_trello),
                )
                agentes_dicts.append(item_ag)
            else:
                agentes_dicts.append(
                    {
                        "matricula": agente.operador_id or f"{dados_chamadas.id}:{agente.nome_operador.strip().lower()}",
                        "id": dados_chamadas.id,
                        "tech": self.db.resolver_tech_trello(
                            agente.cliente,
                            int(agente.tech or tech_trello),
                        ),
                        "nome_operador": agente.nome_operador,
                        "fila": agente.cliente,
                        "data": agente.data,
                    }
                )

        chamadas_agentes_dicts: list[dict[str, Any]] = []
        for agente in chamadas_agentes or []:
            if isinstance(agente, dict):
                item_ca = dict(agente)
                item_ca["tech"] = self.db.resolver_tech_trello(
                    str(item_ca.get("equipe") or cliente_dict.get("cliente") or ""),
                    int(item_ca.get("tech") or tech_trello),
                )
                chamadas_agentes_dicts.append(item_ca)
            else:
                chamadas_agentes_dicts.append(
                    {
                        "tech": self.db.resolver_tech_trello(
                            agente.cliente,
                            int(agente.tech or tech_trello),
                        ),
                        "equipe": agente.cliente,
                        "data": agente.data,
                        "nome_agente": agente.nome_operador,
                        "chamadas_agente": agente.chamada_aceita,
                        "id": agente.id,
                    }
                )

        try:
            self.db.cursor.execute(self.query_chamadas, cliente_dict)
            if agentes_dicts:
                self.db.cursor.executemany(self.query_agentes, agentes_dicts)
            if chamadas_agentes_dicts:
                self.db.cursor.executemany(self.query_chamadas_agentes, chamadas_agentes_dicts)
            if chamadas_hora:
                self.db.enviar_chamadas_hora(
                    chamadas_hora,
                    tech_fallback=tech_trello,
                    commit=False,
                )
            self.db.conexao.commit()
            self.db.load_log.registrar_envio_db(
                "enviar_dados",
                total_agentes=len(chamadas_agentes_dicts) or len(agentes_dicts),
                cliente=dados_chamadas.cliente,
            )
        except Exception as erro:
            self.db.conexao.rollback()
            self.db.load_log.registrar_erro_db(
                "enviar_dados", erro, cliente=dados_chamadas.cliente
            )
            raise
