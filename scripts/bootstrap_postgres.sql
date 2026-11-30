-- Script de bootstrap / migração manual única e não-destrutiva do PostgreSQL
-- (executado fora do ciclo diário do robô ETL)
-- Uso: psql -h <HOST_DB> -U <USER_DB> -d <DATABASE_CONTECH> -f scripts/bootstrap_postgres.sql

CREATE SCHEMA IF NOT EXISTS clientes;
CREATE SCHEMA IF NOT EXISTS dados_discador;
CREATE SCHEMA IF NOT EXISTS dados_raw;
CREATE SCHEMA IF NOT EXISTS indicadores;

-- 1. Catálogo Vonix: garante coluna id IDENTITY, nome_fila e relaxa tech legado
ALTER TABLE IF EXISTS clientes.clientes_vonix
    ADD COLUMN IF NOT EXISTS id INTEGER GENERATED ALWAYS AS IDENTITY (
        START WITH 100000
        INCREMENT BY 1
        MINVALUE 100000
        MAXVALUE 999999
    );
ALTER TABLE IF EXISTS clientes.clientes_vonix
    ADD COLUMN IF NOT EXISTS nome_fila TEXT;
DO $$
BEGIN
    IF EXISTS (
        SELECT 1 FROM information_schema.columns
        WHERE table_schema = 'clientes' AND table_name = 'clientes_vonix' AND column_name = 'tech'
    ) THEN
        ALTER TABLE clientes.clientes_vonix ALTER COLUMN tech DROP NOT NULL;
    END IF;
END $$;
DROP VIEW IF EXISTS clientes.vw_clientes_vonix_ativos;
CREATE OR REPLACE VIEW clientes.vw_clientes_vonix_ativos AS
SELECT id, equipe, nome_fila
FROM clientes.clientes_vonix
WHERE ativo = TRUE;

-- 2. Colunas novas nas tabelas operacionais (IPBox e Vonix)
ALTER TABLE IF EXISTS dados_discador.chamadas_cliente_ipbox
    ADD COLUMN IF NOT EXISTS rota_cliente TEXT;
ALTER TABLE IF EXISTS dados_discador.chamadas_cliente_vonix
    ADD COLUMN IF NOT EXISTS rota_cliente TEXT;

-- 3. Colunas legadas tech / tech_cliente com DEFAULT 0 para permitir inserts pelo contrato novo sem perda histórica
DO $$
BEGIN
    IF EXISTS (SELECT 1 FROM information_schema.columns WHERE table_schema = 'dados_discador' AND table_name = 'chamadas_cliente_callix' AND column_name = 'tech') THEN
        ALTER TABLE dados_discador.chamadas_cliente_callix ALTER COLUMN tech SET DEFAULT 0;
    END IF;
    IF EXISTS (SELECT 1 FROM information_schema.columns WHERE table_schema = 'dados_discador' AND table_name = 'chamadas_agente_callix' AND column_name = 'tech') THEN
        ALTER TABLE dados_discador.chamadas_agente_callix ALTER COLUMN tech SET DEFAULT 0;
    END IF;
    IF EXISTS (SELECT 1 FROM information_schema.columns WHERE table_schema = 'dados_discador' AND table_name = 'chamadas_cliente_ipbox' AND column_name = 'tech_cliente') THEN
        ALTER TABLE dados_discador.chamadas_cliente_ipbox ALTER COLUMN tech_cliente SET DEFAULT 0;
    END IF;
    IF EXISTS (SELECT 1 FROM information_schema.columns WHERE table_schema = 'dados_discador' AND table_name = 'chamadas_agente_ipbox' AND column_name = 'tech') THEN
        ALTER TABLE dados_discador.chamadas_agente_ipbox ALTER COLUMN tech SET DEFAULT 0;
    END IF;
    IF EXISTS (SELECT 1 FROM information_schema.columns WHERE table_schema = 'dados_discador' AND table_name = 'chamadas_cliente_vonix' AND column_name = 'tech_cliente') THEN
        ALTER TABLE dados_discador.chamadas_cliente_vonix ALTER COLUMN tech_cliente SET DEFAULT 0;
    END IF;
END $$;

-- 4. Deduplica apenas eventuais pares (id, data) duplicados com id NOT NULL e garante índices únicos para ON CONFLICT
DELETE FROM dados_discador.chamadas_cliente_ipbox a
USING dados_discador.chamadas_cliente_ipbox b
WHERE a.ctid < b.ctid AND a.id IS NOT NULL AND a.id = b.id AND a.data = b.data;

CREATE UNIQUE INDEX IF NOT EXISTS ux_chamadas_cliente_callix_id_data
    ON dados_discador.chamadas_cliente_callix (id, data);
CREATE UNIQUE INDEX IF NOT EXISTS ux_chamadas_agente_callix_id_data_agente
    ON dados_discador.chamadas_agente_callix (id, data, nome_agente);
CREATE UNIQUE INDEX IF NOT EXISTS ux_chamadas_cliente_ipbox_id_data
    ON dados_discador.chamadas_cliente_ipbox (id, data);
CREATE UNIQUE INDEX IF NOT EXISTS ux_chamadas_agente_ipbox_id_data_agente
    ON dados_discador.chamadas_agente_ipbox (id, data, nome_agente);
CREATE UNIQUE INDEX IF NOT EXISTS ux_chamadas_cliente_vonix_id_data
    ON dados_discador.chamadas_cliente_vonix (id, data);

-- 5. Migração não-destrutiva de indicadores.desempenho_pipeline para modelagem vertical
DO $$
BEGIN
    IF EXISTS (
        SELECT 1 FROM information_schema.columns
        WHERE table_schema = 'indicadores'
          AND table_name = 'desempenho_pipeline'
          AND column_name = 'total'
    ) AND NOT EXISTS (
        SELECT 1 FROM information_schema.columns
        WHERE table_schema = 'indicadores'
          AND table_name = 'desempenho_pipeline'
          AND column_name = 'pipeline_nome'
    ) THEN
        ALTER TABLE indicadores.desempenho_pipeline RENAME TO desempenho_pipeline_legado;

        CREATE TABLE indicadores.desempenho_pipeline (
            data DATE NOT NULL,
            pipeline_nome TEXT NOT NULL,
            duracao_segundos DOUBLE PRECISION NOT NULL,
            status TEXT NOT NULL DEFAULT 'sucesso',
            criado_em TIMESTAMPTZ NOT NULL DEFAULT NOW(),
            PRIMARY KEY (data, pipeline_nome)
        );

        INSERT INTO indicadores.desempenho_pipeline (data, pipeline_nome, duracao_segundos, status)
        SELECT data, 'callix', callix, 'sucesso'
        FROM indicadores.desempenho_pipeline_legado
        WHERE callix IS NOT NULL
        ON CONFLICT (data, pipeline_nome) DO NOTHING;

        INSERT INTO indicadores.desempenho_pipeline (data, pipeline_nome, duracao_segundos, status)
        SELECT data, 'ipbox', ipbox, 'sucesso'
        FROM indicadores.desempenho_pipeline_legado
        WHERE ipbox IS NOT NULL
        ON CONFLICT (data, pipeline_nome) DO NOTHING;

        INSERT INTO indicadores.desempenho_pipeline (data, pipeline_nome, duracao_segundos, status)
        SELECT data, 'vonix', vonix, 'sucesso'
        FROM indicadores.desempenho_pipeline_legado
        WHERE vonix IS NOT NULL
        ON CONFLICT (data, pipeline_nome) DO NOTHING;
    END IF;
END $$;
