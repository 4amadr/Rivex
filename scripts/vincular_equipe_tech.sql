-- Migração idempotente: tabela ponte core.equipe_tech + views de resumo (Gold) lendo de core.*
-- Liga core.clientes_cadastrados (PK: tech) às equipes de core.chamadas_cliente e core.chamadas_agente.

CREATE SCHEMA IF NOT EXISTS core;
CREATE SCHEMA IF NOT EXISTS resumo;

-- 1. Tabela ponte core.equipe_tech
CREATE TABLE IF NOT EXISTS core.equipe_tech (
    discador TEXT NOT NULL CHECK (discador IN ('vonix', 'callix', 'ipbox')),
    equipe TEXT NOT NULL,
    tech INTEGER REFERENCES core.clientes_cadastrados (tech)
        ON UPDATE CASCADE
        ON DELETE SET NULL,
    origem_vinculo TEXT NOT NULL DEFAULT 'pendente',
    confianca TEXT NOT NULL DEFAULT 'pendente',
    validado BOOLEAN NOT NULL DEFAULT FALSE,
    atualizado_em TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    PRIMARY KEY (discador, equipe)
);

CREATE INDEX IF NOT EXISTS idx_core_equipe_tech_tech ON core.equipe_tech (tech);
CREATE INDEX IF NOT EXISTS idx_core_equipe_tech_equipe ON core.equipe_tech (equipe);

-- 2. View resumo.vw_resumo_clientes lendo de core.chamadas_cliente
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
FROM core.chamadas_cliente c
LEFT JOIN core.equipe_tech et
    ON et.discador = c.discador AND et.equipe = btrim(c.equipe)
LEFT JOIN core.clientes_cadastrados cc
    ON cc.tech = COALESCE(et.tech, NULLIF(c.tech, 0));

-- 2b. View unificada de agentes lendo de core.chamadas_agente
CREATE OR REPLACE VIEW resumo.vw_resumo_agentes AS
SELECT
    COALESCE(et.tech, NULLIF(a.tech, 0), 0) AS tech,
    COALESCE(cc.cliente_nome, btrim(a.equipe)) AS cliente_nome,
    a.data,
    a.nome_agente,
    a.chamadas_agente
FROM core.chamadas_agente a
LEFT JOIN core.equipe_tech et
    ON et.discador = a.discador AND et.equipe = btrim(a.equipe)
LEFT JOIN core.clientes_cadastrados cc
    ON cc.tech = COALESCE(et.tech, NULLIF(a.tech, 0))
WHERE a.nome_agente !~~* '%gestor%'::text
  AND TRIM(BOTH FROM lower(a.nome_agente)) NOT IN ('sem agente', 'sem agentes')
  AND a.chamadas_agente >= 4;

-- 3. View de custos Venditore lendo de core.custos_operadora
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
        avg(NULLIF(vw_resumo_clientes.agressividade, 0::double precision)) AS agressividade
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
    COALESCE(o.custo, 0::numeric) AS custo_total,
    COALESCE(o.minutagem, 0::numeric) AS minutagem_total,
    COALESCE(c.chamadas, 0) AS chamadas_totais,
    COALESCE(c.completas, 0) AS chamadas_completas,
    COALESCE(c.abandonadas, 0) AS chamadas_abandonadas,
    COALESCE(c.agressividade, 0::double precision) AS agressividade_configurada,
    COALESCE(a.agentes_validos, 0::bigint) AS agentes_validos,
    round(((o.custo * 1.0) / NULLIF(o.minutagem, 0::numeric)), 4) AS custo_por_minuto,
    round(((o.custo * 1.0) / (NULLIF(c.completas, 0))::numeric), 2) AS custo_por_completada,
    round(((o.custo * 1.0) / (NULLIF(a.agentes_validos, 0))::numeric), 2) AS custo_por_agente_valido,
    round(((o.minutagem * 1.0) / (NULLIF(c.chamadas, 0))::numeric), 2) AS duracao_media_por_chamada,
    round((((c.agressividade * 1.0::double precision) / (NULLIF(a.agentes_validos, 0))::double precision))::numeric, 2) AS agressividade_por_agente_valido,
    round(((((o.custo * 1.0))::double precision / NULLIF(c.agressividade, 0::double precision)))::numeric, 2) AS custo_por_agressividade,
    round((((o.custo * 1.0) / (NULLIF(c.chamadas, 0))::numeric) * (c.abandonadas)::numeric), 2) AS custo_desperdicado_abandono,
    COALESCE(o.chamadas_tarifadas, 0) AS chamadas_tarifadas
FROM core.custos_operadora o
LEFT JOIN core.clientes_cadastrados cc
    ON cc.tech = o.tech
LEFT JOIN core.de_para_tech dp
    ON dp.tech = o.tech
LEFT JOIN clientes_summary c
    ON o.tech = c.tech AND o.data = c.data
LEFT JOIN agentes_validos_summary a
    ON o.tech = a.tech AND o.data = a.data
WHERE COALESCE(lower(btrim(o.operadora)), 'venditore') = 'venditore'
  AND (
    COALESCE(o.custo, 0::numeric) > 0::numeric
    OR COALESCE(o.minutagem, 0::numeric) > 0::numeric
  );

-- 4. View unificada de custos das Operadoras lendo de core.custos_operadora
DROP VIEW IF EXISTS resumo.vw_resumo_operadora;
CREATE VIEW resumo.vw_resumo_operadora AS
WITH operadoras_unificadas AS (
    SELECT
        initcap(COALESCE(NULLIF(btrim(o.operadora), ''), 'venditore'))::text AS nome_operadora,
        o.tech,
        o.data,
        COALESCE(o.custo, 0::numeric) AS custo,
        COALESCE(o.minutagem, 0::numeric) AS minutagem
    FROM core.custos_operadora o
    WHERE COALESCE(o.custo, 0::numeric) > 0::numeric
       OR COALESCE(o.minutagem, 0::numeric) > 0::numeric
),
techs_dedicadas_operadora_dia AS (
    SELECT DISTINCT
        o.data,
        o.tech
    FROM operadoras_unificadas o
    LEFT JOIN core.de_para_tech dp
        ON dp.tech = o.tech
    WHERE COALESCE(dp.tipo, ''::text) <> 'geral'::text
),
clientes_summary AS (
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
        avg(NULLIF(vw_resumo_clientes.agressividade, 0::double precision)) AS agressividade
    FROM resumo.vw_resumo_clientes
    WHERE vw_resumo_clientes.tech_cliente > 0
    GROUP BY vw_resumo_clientes.tech_cliente, vw_resumo_clientes.data
),
agentes_validos_base AS (
    SELECT
        vw_resumo_agentes.tech,
        vw_resumo_agentes.cliente_nome,
        vw_resumo_agentes.data,
        vw_resumo_agentes.nome_agente
    FROM resumo.vw_resumo_agentes
    WHERE vw_resumo_agentes.nome_agente !~~* '%gestor%'::text
      AND vw_resumo_agentes.chamadas_agente > 4
),
agentes_validos_summary AS (
    SELECT
        tech,
        data,
        count(DISTINCT nome_agente) AS agentes_validos
    FROM agentes_validos_base
    GROUP BY tech, data
),
agentes_sem_tech_operadora AS (
    SELECT
        ab.data,
        count(DISTINCT (ab.tech, ab.cliente_nome, ab.nome_agente)) AS agentes_validos_sem_tech
    FROM agentes_validos_base ab
    WHERE NOT EXISTS (
        SELECT 1
        FROM techs_dedicadas_operadora_dia tdo
        WHERE tdo.data = ab.data
          AND tdo.tech = ab.tech
    )
    GROUP BY ab.data
)
SELECT
    o.nome_operadora,
    o.tech,
    COALESCE(
        CASE WHEN dp.tipo = 'geral'::text THEN dp.nome_exibicao END,
        cc.cliente_nome,
        dp.nome_exibicao,
        c.cliente_nome
    ) AS cliente_nome,
    o.data,
    o.custo AS custo_total,
    o.minutagem AS minutagem_total,
    COALESCE(c.chamadas, 0) AS chamadas_totais,
    COALESCE(c.completas, 0) AS chamadas_completas,
    COALESCE(c.abandonadas, 0) AS chamadas_abandonadas,
    ROUND(COALESCE(c.agressividade, 0::double precision)::numeric, 1) AS agressividade_configurada,
    COALESCE(a.agentes_validos, 0::bigint) AS agentes_validos,
    NULLIF(
        ROUND(
            (o.custo * 1.0) / NULLIF(
                CASE
                    WHEN dp.tipo = 'geral'::text THEN ast.agentes_validos_sem_tech
                    ELSE a.agentes_validos
                END,
                0
            )::numeric,
            2
        ),
        0::numeric
    ) AS custo_pa,
    COALESCE(ROUND((o.custo * 1.0) / NULLIF(o.minutagem, 0::numeric), 4), 0::numeric) AS custo_por_minuto,
    COALESCE(ROUND((o.custo * 1.0) / (NULLIF(c.completas, 0))::numeric, 2), 0::numeric) AS custo_por_completada,
    COALESCE(ROUND((o.custo * 1.0) / (NULLIF(a.agentes_validos, 0))::numeric, 2), 0::numeric) AS custo_por_agente_valido,
    COALESCE(ROUND((o.minutagem * 1.0) / (NULLIF(c.chamadas, 0))::numeric, 2), 0::numeric) AS duracao_media_por_chamada,
    COALESCE(ROUND(((c.agressividade * 1.0::double precision) / (NULLIF(a.agentes_validos, 0))::double precision)::numeric, 2), 0::numeric) AS agressividade_por_agente_valido,
    COALESCE(ROUND((((o.custo * 1.0)::double precision) / NULLIF(c.agressividade, 0::double precision))::numeric, 2), 0::numeric) AS custo_por_agressividade,
    COALESCE(ROUND(((o.custo * 1.0) / (NULLIF(c.chamadas, 0))::numeric) * (c.abandonadas)::numeric, 2), 0::numeric) AS custo_desperdicado_abandono
FROM operadoras_unificadas o
LEFT JOIN core.clientes_cadastrados cc
    ON cc.tech = o.tech
LEFT JOIN core.de_para_tech dp
    ON dp.tech = o.tech
LEFT JOIN clientes_summary c
    ON o.tech = c.tech AND o.data = c.data
LEFT JOIN agentes_validos_summary a
    ON o.tech = a.tech AND o.data = a.data
LEFT JOIN agentes_sem_tech_operadora ast
    ON o.data = ast.data;
