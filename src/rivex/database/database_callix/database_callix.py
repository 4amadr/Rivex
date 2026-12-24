from __future__ import annotations

from typing import Optional

from src.rivex.config.settings import DatabaseSettings
from src.rivex.database.config_database import (
    QUERY_CRIAR_TABELA_CHAMADAS_HORA,
    ConexaoDatabaseRivex,
    DatabaseBase,
)
from src.rivex.domain.registros import (
    ChamadaHoraRegistro,
    ClienteRegistro,
    InfoChamadaRegistro,
    OperadorRegistro,
)


class DatabaseCallix:
    def __init__(
        self,
        conexao_compartilhada: Optional[ConexaoDatabaseRivex] = None,
        db_settings: Optional[DatabaseSettings] = None,
    ) -> None:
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
                discador, tech, equipe, data, chamadas, completas, recusadas,
                abandonadas, agressividade, operadores_contratados, valor_cliente, rota_cliente
            )
            VALUES (
                'callix', %(tech)s, %(cliente)s, %(data)s, %(chamadas)s, %(aceitas)s,
                %(recusadas)s, %(abandonadas)s, %(agressividade)s,
                %(operadores_contratados)s, %(lucro_empresa)s, %(rota_cliente)s
            )
            ON CONFLICT (discador, tech, equipe, data) DO UPDATE SET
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
            INSERT INTO core.chamadas_agente (
                discador, tech, equipe, data, nome_agente, chamadas_agente
            )
            VALUES (
                'callix', %(tech)s, %(cliente)s, %(data)s, %(nome_operador)s, %(chamada_aceita)s
            )
            ON CONFLICT (discador, tech, equipe, data, nome_agente) DO UPDATE SET
                chamadas_agente = EXCLUDED.chamadas_agente;
        """
        self.query_criar_tabela_info_chamadas = """
            CREATE TABLE IF NOT EXISTS core.info_chamadas (
                discador TEXT NOT NULL,
                tech INTEGER NOT NULL DEFAULT 0,
                equipe TEXT NOT NULL,
                chamada_id TEXT NOT NULL,
                data DATE NOT NULL,
                iniciada_em TIMESTAMPTZ,
                operador TEXT NOT NULL DEFAULT 'Desconhecido',
                numero TEXT NOT NULL DEFAULT '',
                duracao_total INTEGER,
                duracao_atendimento INTEGER,
                encerramento_codigo INTEGER,
                encerramento_descricao TEXT NOT NULL DEFAULT 'Desconhecido',
                audio_link TEXT,
                atualizado_em TIMESTAMPTZ NOT NULL DEFAULT NOW(),
                PRIMARY KEY (discador, equipe, chamada_id)
            );
        """
        self.query_criar_tabela_chamadas_mudas = """
            CREATE TABLE IF NOT EXISTS core.chamadas_mudas (
                discador TEXT NOT NULL,
                tech INTEGER NOT NULL DEFAULT 0,
                equipe TEXT NOT NULL,
                chamada_id TEXT NOT NULL,
                data DATE NOT NULL,
                iniciada_em TIMESTAMPTZ,
                operador TEXT NOT NULL DEFAULT 'Desconhecido',
                numero TEXT NOT NULL DEFAULT '',
                duracao_total INTEGER,
                duracao_atendimento INTEGER,
                encerramento_codigo INTEGER,
                encerramento_descricao TEXT NOT NULL DEFAULT 'Desconhecido',
                audio_link TEXT,
                atualizado_em TIMESTAMPTZ NOT NULL DEFAULT NOW(),
                PRIMARY KEY (discador, equipe, chamada_id)
            );
        """
        self.query_criar_indices_info_chamadas = [
            "CREATE INDEX IF NOT EXISTS idx_core_info_chamadas_data ON core.info_chamadas (data);",
            "CREATE INDEX IF NOT EXISTS idx_core_info_chamadas_discador_tech_data ON core.info_chamadas (discador, tech, data);",
            "CREATE INDEX IF NOT EXISTS idx_core_chamadas_mudas_data ON core.chamadas_mudas (data);",
            "CREATE INDEX IF NOT EXISTS idx_core_chamadas_mudas_discador_tech_data ON core.chamadas_mudas (discador, tech, data);",
        ]
        self.query_criar_view_trusted = """
            CREATE OR REPLACE VIEW resumo.vw_info_chamadas_trusted AS
            SELECT
                ic.discador,
                COALESCE(et.tech, NULLIF(ic.tech, 0), 0) AS tech,
                COALESCE(cc.cliente_nome, btrim(ic.equipe)) AS cliente_nome,
                ic.equipe,
                ic.chamada_id,
                ic.data,
                ic.iniciada_em,
                ic.operador,
                ic.numero,
                ic.duracao_total,
                ic.duracao_atendimento,
                ic.encerramento_codigo,
                ic.encerramento_descricao,
                ic.audio_link,
                ic.atualizado_em
            FROM core.info_chamadas ic
            LEFT JOIN core.equipe_tech et
                ON et.discador = ic.discador AND et.equipe = btrim(ic.equipe)
            LEFT JOIN core.clientes_cadastrados cc
                ON cc.tech = COALESCE(et.tech, NULLIF(ic.tech, 0))
            WHERE ic.duracao_atendimento > 4;
        """
        self.query_info_chamadas = """
            INSERT INTO core.info_chamadas (
                discador, tech, equipe, chamada_id, data, iniciada_em,
                operador, numero, duracao_total, duracao_atendimento,
                encerramento_codigo, encerramento_descricao,
                audio_link, atualizado_em
            )
            VALUES (
                %(discador)s, %(tech)s, %(equipe)s, %(chamada_id)s, %(data)s, %(iniciada_em)s,
                %(operador)s, %(numero)s, %(duracao_total)s, %(duracao_atendimento)s,
                %(encerramento_codigo)s, %(encerramento_descricao)s,
                %(audio_link)s, NOW()
            )
            ON CONFLICT (discador, equipe, chamada_id) DO UPDATE SET
                tech = EXCLUDED.tech,
                data = EXCLUDED.data,
                iniciada_em = EXCLUDED.iniciada_em,
                operador = EXCLUDED.operador,
                numero = EXCLUDED.numero,
                duracao_total = EXCLUDED.duracao_total,
                duracao_atendimento = EXCLUDED.duracao_atendimento,
                encerramento_codigo = EXCLUDED.encerramento_codigo,
                encerramento_descricao = EXCLUDED.encerramento_descricao,
                audio_link = EXCLUDED.audio_link,
                atualizado_em = NOW();
        """
        self.query_chamadas_mudas = """
            INSERT INTO core.chamadas_mudas (
                discador, tech, equipe, chamada_id, data, iniciada_em,
                operador, numero, duracao_total, duracao_atendimento,
                encerramento_codigo, encerramento_descricao,
                audio_link, atualizado_em
            )
            VALUES (
                %(discador)s, %(tech)s, %(equipe)s, %(chamada_id)s, %(data)s, %(iniciada_em)s,
                %(operador)s, %(numero)s, %(duracao_total)s, %(duracao_atendimento)s,
                %(encerramento_codigo)s, %(encerramento_descricao)s,
                %(audio_link)s, NOW()
            )
            ON CONFLICT (discador, equipe, chamada_id) DO UPDATE SET
                tech = EXCLUDED.tech,
                data = EXCLUDED.data,
                iniciada_em = EXCLUDED.iniciada_em,
                operador = EXCLUDED.operador,
                numero = EXCLUDED.numero,
                duracao_total = EXCLUDED.duracao_total,
                duracao_atendimento = EXCLUDED.duracao_atendimento,
                encerramento_codigo = EXCLUDED.encerramento_codigo,
                encerramento_descricao = EXCLUDED.encerramento_descricao,
                audio_link = EXCLUDED.audio_link,
                atualizado_em = NOW();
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
            migracoes=[QUERY_CRIAR_TABELA_CHAMADAS_HORA],
        )
        self._garantir_estrutura_info_chamadas()

    def _garantir_estrutura_info_chamadas(self) -> None:
        queries = [
            "CREATE SCHEMA IF NOT EXISTS core;",
            "CREATE SCHEMA IF NOT EXISTS resumo;",
            self.query_criar_tabela_info_chamadas,
            self.query_criar_tabela_chamadas_mudas,
            *self.query_criar_indices_info_chamadas,
            self.query_criar_view_trusted,
        ]
        try:
            for query in queries:
                self.db.cursor.execute(query)
            self.db.conexao.commit()
        except Exception:
            self.db.conexao.rollback()
            raise

    def db_callix(
        self,
        dados_chamadas: ClienteRegistro,
        agentes: list[OperadorRegistro],
        chamadas_hora: list[ChamadaHoraRegistro] | None = None,
    ) -> None:
        tem_operador_real = any(a.nome_operador != "sem agente" for a in agentes)
        cliente_dict = dados_chamadas.model_dump()
        tech_resolvida = self.db.resolver_tech_trello(
            cliente_dict.get("cliente", ""),
            int(cliente_dict.get("tech") or 0),
        )
        cliente_dict["tech"] = tech_resolvida
        agentes_dicts = []
        for agente in agentes:
            item = agente.model_dump()
            item["tech"] = self.db.resolver_tech_trello(
                item.get("cliente", ""),
                int(item.get("tech") or tech_resolvida),
            )
            agentes_dicts.append(item)
        try:
            self.db.cursor.execute(self.query_chamadas, cliente_dict)
            if tem_operador_real:
                self.db.cursor.execute(
                    """
                    DELETE FROM core.chamadas_agente
                    WHERE discador = 'callix' AND tech = %s AND equipe = %s AND data = %s AND nome_agente = 'sem agente';
                    """,
                    (tech_resolvida, dados_chamadas.cliente, dados_chamadas.data),
                )
            if agentes_dicts:
                self.db.cursor.executemany(self.query_agentes, agentes_dicts)
            if chamadas_hora:
                self.db.enviar_chamadas_hora(
                    chamadas_hora,
                    tech_fallback=tech_resolvida,
                    commit=False,
                )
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

    def _salvar_lote_chamadas(
        self,
        chamadas: list[InfoChamadaRegistro],
        query: str,
        operacao: str,
    ) -> int:
        if not chamadas:
            return 0

        registros: list[dict] = []
        cache_tech: dict[tuple[str, int], int] = {}
        for chamada in chamadas:
            item = chamada.model_dump()
            chave = (item["equipe"], int(item.get("tech") or 0))
            if chave not in cache_tech:
                cache_tech[chave] = self.db.resolver_tech_trello(chave[0], chave[1])
            item["tech"] = cache_tech[chave]
            registros.append(item)

        try:
            self.db.cursor.executemany(query, registros)
            self.db.conexao.commit()
            self.db.load_log.registrar_envio_db(
                operacao,
                total_chamadas=len(registros),
                cliente=registros[0]["equipe"],
            )
            return len(registros)
        except Exception as erro:
            self.db.conexao.rollback()
            self.db.load_log.registrar_erro_db(
                operacao, erro, cliente=registros[0]["equipe"]
            )
            raise

    def salvar_info_chamadas(self, chamadas: list[InfoChamadaRegistro]) -> int:
        """Persiste chamadas (< 30s com áudio) na tabela Silver ``core.info_chamadas``."""
        return self._salvar_lote_chamadas(
            chamadas,
            query=self.query_info_chamadas,
            operacao="salvar_info_chamadas",
        )

    def salvar_chamadas_mudas(self, chamadas: list[InfoChamadaRegistro]) -> int:
        """Persiste chamadas (< 30s sem áudio) na tabela Silver ``core.chamadas_mudas``."""
        return self._salvar_lote_chamadas(
            chamadas,
            query=self.query_chamadas_mudas,
            operacao="salvar_chamadas_mudas",
        )

    def fechar(self) -> None:
        self.db.fechar_db()
