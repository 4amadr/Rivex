-- Migração idempotente: tabela ponte clientes.equipe_tech + views de resumo com custos confiáveis
-- Liga clientes.clientes_cadastrados (PK: tech) às equipes de:
--   - dados_discador.chamadas_cliente_vonix
--   - dados_discador.chamadas_cliente_callix
--   - dados_discador.chamadas_cliente_ipbox
--
-- Uso:
--   psql -h <HOST_DB> -U <USER_DB> -d <DATABASE_CONTECH> -f scripts/vincular_equipe_tech.sql

CREATE SCHEMA IF NOT EXISTS clientes;
CREATE SCHEMA IF NOT EXISTS resumo;

-- 1. Tabela ponte (PK: discador + equipe; FK: tech -> clientes.clientes_cadastrados.tech)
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

CREATE INDEX IF NOT EXISTS idx_equipe_tech_tech
    ON clientes.equipe_tech (tech);

CREATE INDEX IF NOT EXISTS idx_equipe_tech_equipe
    ON clientes.equipe_tech (equipe);

-- 2. View unificada de chamadas dos 3 discadores resolvida via clientes.equipe_tech + clientes_cadastrados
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

-- 2b. View unificada de agentes dos 3 discadores resolvida via clientes.equipe_tech + clientes_cadastrados
CREATE OR REPLACE VIEW resumo.vw_resumo_agentes AS
WITH base_unificada AS (
    SELECT
        COALESCE(et.tech, NULLIF(a.tech, 0), 0) AS tech,
        COALESCE(cc.cliente_nome, btrim(a.equipe)) AS cliente_nome,
        a.data,
        a.nome_agente,
        a.chamadas_agente
    FROM dados_discador.chamadas_agente_callix a
    LEFT JOIN clientes.equipe_tech et
        ON et.discador = 'callix' AND et.equipe = btrim(a.equipe)
    LEFT JOIN clientes.clientes_cadastrados cc
        ON cc.tech = et.tech
    UNION ALL
    SELECT
        COALESCE(et.tech, NULLIF(a.tech, 0), 0) AS tech,
        COALESCE(cc.cliente_nome, btrim(a.equipe)) AS cliente_nome,
        a.data,
        a.nome_agente,
        a.chamadas_agente
    FROM dados_discador.chamadas_agente_ipbox a
    LEFT JOIN clientes.equipe_tech et
        ON et.discador = 'ipbox' AND et.equipe = btrim(a.equipe)
    LEFT JOIN clientes.clientes_cadastrados cc
        ON cc.tech = et.tech
    UNION ALL
    SELECT
        COALESCE(et.tech, NULLIF(a.tech, 0), 0) AS tech,
        COALESCE(cc.cliente_nome, btrim(a.equipe)) AS cliente_nome,
        a.data,
        a.nome_agente,
        a.chamadas_agente
    FROM dados_discador.chamadas_agente_vonix a
    LEFT JOIN clientes.equipe_tech et
        ON et.discador = 'vonix' AND et.equipe = btrim(a.equipe)
    LEFT JOIN clientes.clientes_cadastrados cc
        ON cc.tech = et.tech
)
SELECT
    tech,
    cliente_nome,
    data,
    nome_agente,
    chamadas_agente
FROM base_unificada
WHERE nome_agente !~~* '%gestor%'::text
  AND TRIM(BOTH FROM lower(nome_agente)) <> 'sem agentes'::text
  AND chamadas_agente >= 4;

-- 3. View de custos Venditore (nome canônico por tech + métricas consolidadas dos discadores)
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

-- 4. View unificada de custos das Operadoras (Agitel + Venditore) com nome_operadora e custo_pa
DROP VIEW IF EXISTS resumo.vw_resumo_operadora;
CREATE VIEW resumo.vw_resumo_operadora AS
WITH operadoras_unificadas AS (
    SELECT
        'Agitel'::text AS nome_operadora,
        o.tech,
        o.data,
        COALESCE(o.custo, 0::numeric) AS custo,
        COALESCE(o.minutagem, 0::numeric) AS minutagem
    FROM dados_operadora.dados_operadora_agitel o
    WHERE COALESCE(o.custo, 0::numeric) > 0::numeric
       OR COALESCE(o.minutagem, 0::numeric) > 0::numeric
    UNION ALL
    SELECT
        'Venditore'::text AS nome_operadora,
        o.tech,
        o.data,
        COALESCE(o.custo, 0::numeric) AS custo,
        COALESCE(o.minutagem, 0::numeric) AS minutagem
    FROM dados_operadora.venditore o
    WHERE COALESCE(o.custo, 0::numeric) > 0::numeric
       OR COALESCE(o.minutagem, 0::numeric) > 0::numeric
),
techs_dedicadas_operadora_dia AS (
    SELECT DISTINCT
        o.data,
        o.tech
    FROM operadoras_unificadas o
    LEFT JOIN clientes.de_para_tech dp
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
LEFT JOIN clientes.clientes_cadastrados cc
    ON cc.tech = o.tech
LEFT JOIN clientes.de_para_tech dp
    ON dp.tech = o.tech
LEFT JOIN clientes_summary c
    ON o.tech = c.tech AND o.data = c.data
LEFT JOIN agentes_validos_summary a
    ON o.tech = a.tech AND o.data = a.data
LEFT JOIN agentes_sem_tech_operadora ast
    ON o.data = ast.data;
