from __future__ import annotations

from typing import Any, Iterable, Optional

import psycopg2

from src.rivex.config.settings import DatabaseSettings
from src.rivex.data_processing.administrativo.equipe_tech_matcher import (
    ClienteCadastradoResumo,
    DiscadorNome,
    EquipeDiscadorOrigem,
    VinculoEquipeTech,
    resolver_vinculos_equipe_tech,
)
from src.rivex.database.config_database import ConexaoDatabaseRivex
from src.rivex.utils.logging_config import LoadLogger

_TABELAS_DISCADORES: tuple[tuple[DiscadorNome, str, str], ...] = (
    ("vonix", "dados_discador.chamadas_cliente_vonix", "tech_cliente"),
    ("callix", "dados_discador.chamadas_cliente_callix", "tech"),
    ("ipbox", "dados_discador.chamadas_cliente_ipbox", "tech_cliente"),
)

QUERY_VIEW_RESUMO_CLIENTES = """
CREATE OR REPLACE VIEW resumo.vw_resumo_clientes AS
SELECT
    COALESCE(et.tech, NULLIF(c.tech, 0), 0) AS tech_cliente,
    COALESCE(cc.cliente_nome, btrim(c.equipe)) AS cliente_nome,
    c.data,
    c.chamadas,
    c.completas,
    c.recusadas,
    c.abandonadas,
    c.agressividade
FROM dados_discador.chamadas_cliente_callix c
LEFT JOIN clientes.equipe_tech et
    ON et.discador = 'callix' AND et.equipe = btrim(c.equipe)
LEFT JOIN clientes.clientes_cadastrados cc
    ON cc.tech = et.tech
UNION ALL
SELECT
    COALESCE(et.tech, NULLIF(i.tech_cliente, 0), 0) AS tech_cliente,
    COALESCE(cc.cliente_nome, btrim(i.equipe)) AS cliente_nome,
    i.data,
    i.chamadas,
    i.completas,
    i.recusadas,
    i.abandonadas,
    i.agressividade
FROM dados_discador.chamadas_cliente_ipbox i
LEFT JOIN clientes.equipe_tech et
    ON et.discador = 'ipbox' AND et.equipe = btrim(i.equipe)
LEFT JOIN clientes.clientes_cadastrados cc
    ON cc.tech = et.tech
UNION ALL
SELECT
    COALESCE(et.tech, NULLIF(v.tech_cliente, 0), 0) AS tech_cliente,
    COALESCE(cc.cliente_nome, btrim(v.equipe)) AS cliente_nome,
    v.data,
    v.chamadas,
    v.completas,
    v.recusadas,
    v.abandonadas,
    v.agressividade
FROM dados_discador.chamadas_cliente_vonix v
LEFT JOIN clientes.equipe_tech et
    ON et.discador = 'vonix' AND et.equipe = btrim(v.equipe)
LEFT JOIN clientes.clientes_cadastrados cc
    ON cc.tech = et.tech;
"""

QUERY_VIEW_OP_VENDITORE = """
CREATE OR REPLACE VIEW resumo.view_op_venditore AS
WITH clientes_summary AS (
    SELECT
        vw_resumo_clientes.tech_cliente AS tech,
        vw_resumo_clientes.data,
        string_agg(
            DISTINCT btrim(vw_resumo_clientes.cliente_nome),
            ', '::text
            ORDER BY btrim(vw_resumo_clientes.cliente_nome)
        ) AS cliente_nome,
        (sum(COALESCE(vw_resumo_clientes.chamadas, 0)))::integer AS chamadas,
        (sum(COALESCE(vw_resumo_clientes.completas, 0)))::integer AS completas,
        (sum(COALESCE(vw_resumo_clientes.abandonadas, 0)))::integer AS abandonadas,
        avg(NULLIF(vw_resumo_clientes.agressividade, (0)::double precision)) AS agressividade
    FROM resumo.vw_resumo_clientes
    WHERE vw_resumo_clientes.tech_cliente > 0
    GROUP BY vw_resumo_clientes.tech_cliente, vw_resumo_clientes.data
),
agentes_validos_summary AS (
    SELECT
        vw_resumo_agentes.tech,
        vw_resumo_agentes.data,
        count(DISTINCT vw_resumo_agentes.nome_agente) AS agentes_validos
    FROM resumo.vw_resumo_agentes
    WHERE vw_resumo_agentes.nome_agente !~~ '%Gestor%'::text
      AND vw_resumo_agentes.chamadas_agente > 4
    GROUP BY vw_resumo_agentes.tech, vw_resumo_agentes.data
)
SELECT
    o.tech,
    COALESCE(
        CASE WHEN dp.tipo = 'geral' THEN dp.nome_exibicao END,
        cc.cliente_nome,
        dp.nome_exibicao,
        c.cliente_nome
    ) AS cliente_nome,
    o.data,
    COALESCE(o.custo, (0)::numeric) AS custo_total,
    COALESCE(o.minutagem, (0)::numeric) AS minutagem_total,
    COALESCE(c.chamadas, 0) AS chamadas_totais,
    COALESCE(c.completas, 0) AS chamadas_completas,
    COALESCE(c.abandonadas, 0) AS chamadas_abandonadas,
    COALESCE(c.agressividade, (0)::double precision) AS agressividade_configurada,
    COALESCE(a.agentes_validos, (0)::bigint) AS agentes_validos,
    round(((o.custo * 1.0) / NULLIF(o.minutagem, (0)::numeric)), 4) AS custo_por_minuto,
    round(((o.custo * 1.0) / (NULLIF(c.completas, 0))::numeric), 2) AS custo_por_completada,
    round(((o.custo * 1.0) / (NULLIF(a.agentes_validos, 0))::numeric), 2) AS custo_por_agente_valido,
    round(((o.minutagem * 1.0) / (NULLIF(c.chamadas, 0))::numeric), 2) AS duracao_media_por_chamada,
    round((((c.agressividade * (1.0)::double precision) / (NULLIF(a.agentes_validos, 0))::double precision))::numeric, 2) AS agressividade_por_agente_valido,
    round(((((o.custo * 1.0))::double precision / NULLIF(c.agressividade, (0)::double precision)))::numeric, 2) AS custo_por_agressividade,
    round((((o.custo * 1.0) / (NULLIF(c.chamadas, 0))::numeric) * (c.abandonadas)::numeric), 2) AS custo_desperdicado_abandono,
    COALESCE(o.chamadas_tarifadas, 0) AS chamadas_tarifadas
FROM dados_operadora.venditore o
LEFT JOIN clientes.clientes_cadastrados cc
    ON cc.tech = o.tech
LEFT JOIN clientes.de_para_tech dp
    ON dp.tech = o.tech
LEFT JOIN clientes_summary c
    ON o.tech = c.tech AND o.data = c.data
LEFT JOIN agentes_validos_summary a
    ON o.tech = a.tech AND o.data = a.data
WHERE COALESCE(o.custo, (0)::numeric) > (0)::numeric
   OR COALESCE(o.minutagem, (0)::numeric) > (0)::numeric;
"""

QUERY_VIEW_RESUMO_OPERADORA = """
CREATE OR REPLACE VIEW resumo.vw_resumo_operadora AS
WITH clientes_summary AS (
    SELECT
        vw_resumo_clientes.tech_cliente AS tech,
        vw_resumo_clientes.data,
        string_agg(
            DISTINCT btrim(vw_resumo_clientes.cliente_nome),
            ', '::text
            ORDER BY btrim(vw_resumo_clientes.cliente_nome)
        ) AS cliente_nome,
        (sum(COALESCE(vw_resumo_clientes.chamadas, 0)))::integer AS chamadas,
        (sum(COALESCE(vw_resumo_clientes.completas, 0)))::integer AS completas,
        (sum(COALESCE(vw_resumo_clientes.abandonadas, 0)))::integer AS abandonadas,
        avg(NULLIF(vw_resumo_clientes.agressividade, (0)::double precision)) AS agressividade
    FROM resumo.vw_resumo_clientes
    WHERE vw_resumo_clientes.tech_cliente > 0
    GROUP BY vw_resumo_clientes.tech_cliente, vw_resumo_clientes.data
),
agentes_validos_summary AS (
    SELECT
        vw_resumo_agentes.tech,
        vw_resumo_agentes.data,
        count(DISTINCT vw_resumo_agentes.nome_agente) AS agentes_validos
    FROM resumo.vw_resumo_agentes
    WHERE vw_resumo_agentes.nome_agente !~~ '%Gestor%'::text
      AND vw_resumo_agentes.chamadas_agente > 4
    GROUP BY vw_resumo_agentes.tech, vw_resumo_agentes.data
)
SELECT
    o.tech,
    COALESCE(
        CASE WHEN dp.tipo = 'geral' THEN dp.nome_exibicao END,
        cc.cliente_nome,
        dp.nome_exibicao,
        c.cliente_nome
    ) AS cliente_nome,
    o.data,
    COALESCE(o.custo, (0)::numeric) AS custo_total,
    COALESCE(o.minutagem, (0)::numeric) AS minutagem_total,
    COALESCE(c.chamadas, 0) AS chamadas_totais,
    COALESCE(c.completas, 0) AS chamadas_completas,
    COALESCE(c.abandonadas, 0) AS chamadas_abandonadas,
    COALESCE(c.agressividade, (0)::double precision) AS agressividade_configurada,
    COALESCE(a.agentes_validos, (0)::bigint) AS agentes_validos,
    round(((o.custo * 1.0) / NULLIF(o.minutagem, (0)::numeric)), 4) AS custo_por_minuto,
    round(((o.custo * 1.0) / (NULLIF(c.completas, 0))::numeric), 2) AS custo_por_completada,
    round(((o.custo * 1.0) / (NULLIF(a.agentes_validos, 0))::numeric), 2) AS custo_por_agente_valido,
    round(((o.minutagem * 1.0) / (NULLIF(c.chamadas, 0))::numeric), 2) AS duracao_media_por_chamada,
    round((((c.agressividade * (1.0)::double precision) / (NULLIF(a.agentes_validos, 0))::double precision))::numeric, 2) AS agressividade_por_agente_valido,
    round(((((o.custo * 1.0))::double precision / NULLIF(c.agressividade, (0)::double precision)))::numeric, 2) AS custo_por_agressividade,
    round((((o.custo * 1.0) / (NULLIF(c.chamadas, 0))::numeric) * (c.abandonadas)::numeric), 2) AS custo_desperdicado_abandono
FROM dados_operadora.dados_operadora_agitel o
LEFT JOIN clientes.clientes_cadastrados cc
    ON cc.tech = o.tech
LEFT JOIN clientes.de_para_tech dp
    ON dp.tech = o.tech
LEFT JOIN clientes_summary c
    ON o.tech = c.tech AND o.data = c.data
LEFT JOIN agentes_validos_summary a
    ON o.tech = a.tech AND o.data = a.data
WHERE COALESCE(o.custo, (0)::numeric) > (0)::numeric
   OR COALESCE(o.minutagem, (0)::numeric) > (0)::numeric;
"""


class DatabaseEquipeTech:
    """Gerencia a tabela ponte ``clientes.equipe_tech`` e as views de resumo de custos."""

    def __init__(
        self,
        conexao_compartilhada: Optional[ConexaoDatabaseRivex] = None,
        db_settings: Optional[DatabaseSettings] = None,
    ) -> None:
        self._possui_conexao = conexao_compartilhada is None
        self.db = conexao_compartilhada or ConexaoDatabaseRivex(db_settings=db_settings)
        self.cursor = self.db.cursor
        self.conexao = self.db.conexao
        self.load_log = LoadLogger("administrativo")

        self.query_upsert = """
            INSERT INTO clientes.equipe_tech (
                discador,
                equipe,
                tech,
                origem_vinculo,
                confianca,
                validado,
                atualizado_em
            )
            VALUES (
                %(discador)s,
                %(equipe)s,
                %(tech)s,
                %(origem_vinculo)s,
                %(confianca)s,
                FALSE,
                NOW()
            )
            ON CONFLICT (discador, equipe) DO UPDATE SET
                tech = EXCLUDED.tech,
                origem_vinculo = EXCLUDED.origem_vinculo,
                confianca = EXCLUDED.confianca,
                atualizado_em = NOW()
            WHERE clientes.equipe_tech.validado = FALSE
              AND clientes.equipe_tech.origem_vinculo <> 'manual';
        """
        self._criar_estrutura()

    def _criar_estrutura(self) -> None:
        queries = [
            "CREATE SCHEMA IF NOT EXISTS clientes;",
            """
            CREATE TABLE IF NOT EXISTS clientes.equipe_tech (
                discador TEXT NOT NULL CHECK (discador IN ('vonix', 'callix', 'ipbox')),
                equipe TEXT NOT NULL,
                tech INTEGER REFERENCES clientes.clientes_cadastrados (tech)
                    ON UPDATE CASCADE
                    ON DELETE SET NULL,
                origem_vinculo TEXT NOT NULL DEFAULT 'pendente',
                confianca TEXT NOT NULL DEFAULT 'pendente',
                validado BOOLEAN NOT NULL DEFAULT FALSE,
                atualizado_em TIMESTAMPTZ NOT NULL DEFAULT NOW(),
                PRIMARY KEY (discador, equipe)
            );
            """,
            "CREATE INDEX IF NOT EXISTS idx_equipe_tech_tech ON clientes.equipe_tech (tech);",
            "CREATE INDEX IF NOT EXISTS idx_equipe_tech_equipe ON clientes.equipe_tech (equipe);",
        ]
        try:
            for query in queries:
                self.cursor.execute(query)
            self.conexao.commit()
        except psycopg2.Error as erro:
            self.conexao.rollback()
            self.load_log.registrar_erro_db("criar_tabela_equipe_tech", erro)
            raise

    def carregar_clientes_cadastrados(self) -> list[ClienteCadastradoResumo]:
        self.cursor.execute(
            """
            SELECT tech, tech_formatada, cliente_nome, status
            FROM clientes.clientes_cadastrados
            ORDER BY tech;
            """
        )
        return [
            ClienteCadastradoResumo(
                tech=int(tech),
                tech_formatada=str(tech_fmt or ""),
                cliente_nome=str(nome),
                status=str(status or "ativo"),
            )
            for tech, tech_fmt, nome, status in self.cursor.fetchall()
        ]

    def carregar_de_para_equipes(self) -> dict[str, int]:
        self.cursor.execute(
            """
            SELECT 1
            FROM information_schema.tables
            WHERE table_schema = 'clientes' AND table_name = 'de_para_tech'
            LIMIT 1;
            """
        )
        if self.cursor.fetchone() is None:
            return {}
        self.cursor.execute(
            """
            SELECT tech, equipes_discador
            FROM clientes.de_para_tech
            WHERE equipes_discador IS NOT NULL;
            """
        )
        mapa: dict[str, int] = {}
        for tech, equipes in self.cursor.fetchall():
            for eq in equipes or []:
                eq_limpo = str(eq or "").strip().lower()
                if eq_limpo:
                    mapa[eq_limpo] = int(tech)
        return mapa

    def carregar_equipes_discadores(self) -> list[EquipeDiscadorOrigem]:
        equipes: list[EquipeDiscadorOrigem] = []
        for discador, tabela, coluna_tech in _TABELAS_DISCADORES:
            schema_nome, tabela_nome = tabela.split(".", 1)
            self.cursor.execute(
                """
                SELECT 1
                FROM information_schema.tables
                WHERE table_schema = %s AND table_name = %s
                LIMIT 1;
                """,
                (schema_nome, tabela_nome),
            )
            if self.cursor.fetchone() is None:
                continue

            self.cursor.execute(
                """
                SELECT 1
                FROM information_schema.columns
                WHERE table_schema = %s AND table_name = %s AND column_name = %s
                LIMIT 1;
                """,
                (schema_nome, tabela_nome, coluna_tech),
            )
            tem_coluna_tech = self.cursor.fetchone() is not None

            if tem_coluna_tech:
                self.cursor.execute(
                    f"""
                    SELECT
                        btrim(equipe) AS eq,
                        array_agg(DISTINCT {coluna_tech}) FILTER (WHERE {coluna_tech} > 0) AS hist
                    FROM {tabela}
                    WHERE equipe IS NOT NULL AND btrim(equipe) <> ''
                    GROUP BY btrim(equipe)
                    ORDER BY btrim(equipe);
                    """
                )
                for eq, hist in self.cursor.fetchall():
                    equipes.append(
                        EquipeDiscadorOrigem(
                            discador=discador,
                            equipe=eq,
                            techs_historicos=tuple(int(t) for t in (hist or []) if t),
                        )
                    )
            else:
                self.cursor.execute(
                    f"""
                    SELECT DISTINCT btrim(equipe) AS eq
                    FROM {tabela}
                    WHERE equipe IS NOT NULL AND btrim(equipe) <> ''
                    ORDER BY btrim(equipe);
                    """
                )
                for (eq,) in self.cursor.fetchall():
                    equipes.append(
                        EquipeDiscadorOrigem(
                            discador=discador,
                            equipe=eq,
                            techs_historicos=(),
                        )
                    )
        return equipes

    def salvar_vinculos(self, vinculos: Iterable[VinculoEquipeTech | dict[str, Any]]) -> int:
        payloads = [
            v.model_dump() if hasattr(v, "model_dump") else dict(v)
            for v in vinculos
        ]
        if not payloads:
            return 0
        try:
            self.cursor.executemany(self.query_upsert, payloads)
            self.conexao.commit()
            self.load_log.registrar_envio_db(
                "salvar_vinculos_equipe_tech",
                total_agentes=len(payloads),
                cliente="clientes.equipe_tech",
            )
            return len(payloads)
        except Exception as erro:
            self.conexao.rollback()
            self.load_log.registrar_erro_db("salvar_vinculos_equipe_tech", erro)
            raise

    def sincronizar(self) -> dict[str, int]:
        """Lê clientes cadastrados e equipes dos 3 discadores e atualiza ``clientes.equipe_tech``."""
        cadastrados = self.carregar_clientes_cadastrados()
        de_para = self.carregar_de_para_equipes()
        equipes = self.carregar_equipes_discadores()
        vinculos = resolver_vinculos_equipe_tech(
            clientes_cadastrados=cadastrados,
            equipes_discadores=equipes,
            de_para_equipe_tech=de_para,
        )
        persistidos = self.salvar_vinculos(vinculos)
        vinculados = sum(1 for v in vinculos if v.tech is not None)
        pendentes = len(vinculos) - vinculados
        return {
            "total": len(vinculos),
            "persistidos": persistidos,
            "vinculados": vinculados,
            "pendentes": pendentes,
        }

    def atualizar_views_resumo(self) -> None:
        """Atualiza views do schema ``resumo`` para usar ``clientes.equipe_tech`` e ``clientes_cadastrados``."""
        queries = [
            "CREATE SCHEMA IF NOT EXISTS resumo;",
            QUERY_VIEW_RESUMO_CLIENTES,
            QUERY_VIEW_OP_VENDITORE,
            QUERY_VIEW_RESUMO_OPERADORA,
        ]
        try:
            for query in queries:
                self.cursor.execute(query)
            self.conexao.commit()
        except psycopg2.Error as erro:
            self.conexao.rollback()
            self.load_log.registrar_erro_db("atualizar_views_resumo", erro)
            raise

    def fechar(self) -> None:
        if self._possui_conexao:
            self.db.fechar_db(self.cursor, self.conexao)

    def __enter__(self) -> "DatabaseEquipeTech":
        return self

    def __exit__(self, exc_type, exc_val, exc_tb) -> None:
        self.fechar()
