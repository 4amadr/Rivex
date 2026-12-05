# Rivex

> Plataforma de automação ETL em Python para coleta, higienização, validação (**Pydantic**) e carga idempotente (**PostgreSQL / Supabase**) de indicadores operacionais de **discadores telefônicos**, **operadoras** e **gestão administrativa (Trello)**.

---

## O que é o Rivex?

O **Rivex** automatiza a extração diária de métricas operacionais de telefonia e vínculo de clientes, substituindo coletas manuais por pipelines modulares e resilientes.

Cada pipeline segue o fluxo **Extract → Transform → Load** com contratos estritos via **Pydantic** (`ClienteRegistro`, `OperadorRegistro`, `RegistroVenditore`, `RegistroClienteCadastrado`), camada anti-corrupção HTTP (`HttpRequisitions` + `validar_resposta_http`), persistência opcional em camada **Raw** (`dados_raw`), carga transacional em camada **Silver** (`UPSERT` no PostgreSQL) e registro de desempenho por execução (`indicadores.desempenho_pipeline`).

---

## Sistemas e Pipelines Suportados

### 1. Pipelines principais (`main.py --pipeline`)

| Categoria | Sistema | Flag CLI (`--pipeline`) | Método de Coleta | Destino Principal (PostgreSQL) |
|---|---|---|---|---|
| **Discador** | **Callix** | `callix` | API REST JSON:API v1 (`/api/v1/sub_accounts`, `/campaign_call_summaries`, `/user_performance_reports`) em paralelo (`ThreadPoolExecutor`) | `clientes.clientes_callix`, `dados_discador.chamadas_cliente_callix`, `dados_discador.chamadas_agente_callix` |
| **Discador** | **IPBox** | `ipbox` | Sessão HTTP com cookies + parsing HTML (`BeautifulSoup4`) + API JSON POST (`/ipbox/api/getFilas`, `getTA1`, `getPA1`) | `clientes.clientes_ipbox`, `dados_raw.{html_ipbox,json_ipbox}`, `dados_discador.chamadas_cliente_ipbox`, `dados_discador.chamadas_agente_ipbox` |
| **Discador** | **Vonix** | `vonix` | Login CSRF + scraping HTML/CSV (`/admin/queues`, `/admin/agents/{equipe}`, `/admin/queue_edit/{equipe}`, `/calls`) | `clientes.clientes_vonix`, `dados_raw.{dados_cliente_vonix,dados_operador_vonix,fila_vonix_raw}`, `dados_discador.{chamadas_cliente_vonix,lic_vonix,chamadas_agente_vonix}` |
| **Operadora** | **Venditore** | `venditore` | Login NextRouter em 2 etapas (`/security/validate` + `/security/redirect`) + scraping paginado (`/relatorioAgrupadoLinhas/data`) | `dados_raw.venditore_raw`, `dados_operadora.venditore` |

### 2. Pipeline Administrativo (`PipelineAdm`)

Executado via módulo dedicado (`python -m src.rivex.pipeline.pipeline_administrativo.pipeline_adm`), coleta listas e cards abertos do **Trello** (`https://api.trello.com/1`), extrai códigos `tech` e status de clientes, persiste em `clientes.clientes_cadastrados`, resolve deterministicamente o vínculo `(discador, equipe) → tech` em `clientes.equipe_tech` e atualiza as views consolidadas no schema `resumo`.

---

## Arquitetura e Grafo de Dependências

O código em `src/rivex/` é organizado em camadas topológicas sem ciclos entre módulos:

```mermaid
flowchart TD
    CFG["config/settings.py"] --> UTILS["utils/ (requests, bs4, callix, infra, logging)"]
    DOM["domain/ (registros.py, exceptions.py)"] --> UTILS
    DOM --> DP["data_processing/ (Callix, IPBox, Vonix, venditore, administrativo)"]
    DOM --> DB["database/ (config_database, catalogo_clientes, raw, indicadores, discadores, operadora, administrativo)"]
    CFG --> DB
    CFG --> ENV["environments/ (discadores, operadoras, administrativo)"]
    UTILS --> ENV
    UTILS --> DP
    UTILS --> DB
    DP --> DB_ADM["database_administrativo/database_equipe_tech.py"]
    ENV --> PIP["pipeline/ (callix, ipbox, vonix, venditore, adm)"]
    DP --> PIP
    DB --> PIP
    PIP --> MAIN["main.py"]
    DB_IND["database_indicadores/database_desempenho.py"] --> MAIN
    CFG --> SCRIPTS["scripts/ (manage_callix_tokens.py, migrar_para_supabase.py)"]
    ENV --> SCRIPTS
```

*Fluxo de dependência entre as camadas do Rivex: `config` e `domain` na base, seguidos por `utils`, `environments`/`data_processing`/`database`, orquestrados por `pipeline`, `main.py` e `scripts`.*

### Estrutura de Diretórios e Subdiretórios

```text
Rivex_v2.0/
├── main.py                                           # Orquestrador CLI (--pipeline callix|ipbox|vonix|venditore|all --data YYYY-MM-DD)
├── run_rivex.bat                                     # Execução agendada (Windows Task Scheduler): ETL + sync Supabase
├── pyproject.toml                                    # Configuração Pyright (extraPaths = ["."])
├── pytest.ini                                        # Configuração pytest (pythonpath = ., testpaths = tests)
├── requirements.txt                                  # Dependências de produção
├── requirements-dev.txt                              # Dependências de desenvolvimento (inclui pytest)
├── .env.example                                      # Modelo de variáveis de ambiente
├── .github/
│   └── workflows/
│       ├── ci.yml                                    # CI: pytest -v em Python 3.13 (push/PR em main/master)
│       └── rivex-daily.yml                           # Disparo manual (workflow_dispatch) para execução de pipelines
├── docs/
│   ├── design/logging_architecture.md                # Design Doc da arquitetura centralizada de logs e redação
│   └── relatorio_vonix_robustez.md                   # Relatório técnico histórico de diagnóstico da pipeline Vonix
├── scripts/
│   ├── bootstrap_postgres.sql                        # Migração SQL idempotente (schemas, índices únicos, desempenho_pipeline)
│   ├── vincular_equipe_tech.sql                      # Migração SQL de clientes.equipe_tech e views do schema resumo
│   ├── manage_callix_tokens.py                       # CLI para listar, definir e auditar tokens Bearer por cliente Callix
│   └── migrar_para_supabase.py                       # Diagnóstico de tamanho e dump/restore (pg_dump/psql) para Supabase
├── logging_execution/                                # Logs locais gerados em runtime (por categoria e serviço)
│   ├── extract/{callix,ipbox,vonix}/
│   ├── transform/{callix,ipbox,vonix}/
│   ├── load/{callix,ipbox,vonix,database}/
│   ├── pipeline/{executions,errors}/
│   └── system/{database,scheduler}/
├── src/
│   └── rivex/
│       ├── config/
│       │   └── settings.py                           # Dataclasses Settings/DatabaseSettings e credenciais por serviço
│       ├── domain/
│       │   ├── exceptions.py                         # RivexError, ErroConfiguracao, ErroAutenticacao, ErroValidacaoResposta
│       │   └── registros.py                          # Modelos Pydantic e Protocols (Extractor, Transformer, Pipeline)
│       ├── environments/
│       │   ├── administrativo/
│       │   │   └── trello.py                         # Coleta de listas e cards abertos via Trello REST API v1
│       │   ├── discadores/
│       │   │   ├── Callix/
│       │   │   │   ├── callix.py                     # GerarUrlCallix, CallixCentralClient, CallixClienteCollector, validar_token_callix
│       │   │   │   └── token_manager.py              # GerenciadorTokensCallix (listar, cadastrar, auditar tokens)
│       │   │   ├── IPBox/
│       │   │   │   ├── colect_ipbox.py               # UrlIpbox, IpboxAuthClient, ColetaHtmlIpbox, ColetaApiIpbox
│       │   │   │   └── payloads_ipbox.py             # Headers e payloads HTML/API do IPBox
│       │   │   └── vonix/
│       │   │       ├── fluxo_coleta.py               # GerarUrlVonix, ConfigVonix, GetDadosVonix
│       │   │       └── payloads_vonix.py             # Headers e payload de login CSRF Vonix
│       │   └── operadoras/
│       │       ├── venditore/
│       │       │   └── venditore.py                  # Autenticação 2 etapas, paginação e coleta NextRouter Venditore
│       │       └── voros/
│       │           └── votos.py                      # Stub inicial (apenas imports imaplib/email, não integrado)
│       ├── data_processing/
│       │   ├── administrativo/
│       │   │   ├── administrativo_cleaning.py        # AdministrativoCleaning e RegistroClienteCadastrado
│       │   │   └── equipe_tech_matcher.py            # Resolução determinística (discador, equipe) -> tech
│       │   ├── Callix/limpeza_callix.py              # LimpezaCallix (contas, chamadas, operadores)
│       │   ├── IPBox/limpeza_ipbox.py                # LimpezaIpbox e DadosConfigFila
│       │   ├── Vonix/limpeza_vonix.py                # LimpezaVonix (filas, chamadas automáticas, CSV/HTML operadores)
│       │   └── venditore/venditore_cleaning.py       # VenditoreCleaning e RegistroVenditore
│       ├── database/
│       │   ├── config_database.py                    # ConexaoDatabaseRivex, conexao_rivex, DatabaseBase
│       │   ├── catalogo_clientes.py                  # RepositorioCatalogoClientes (IDs 100000..999999 e views ativos)
│       │   ├── database_administrativo/
│       │   │   ├── database_clientes_cadastrados.py  # UPSERT em clientes.clientes_cadastrados
│       │   │   └── database_equipe_tech.py           # UPSERT em clientes.equipe_tech e criação das views em resumo
│       │   ├── database_callix/
│       │   │   ├── database_callix.py                # Carga Silver Callix (chamadas_cliente_callix, chamadas_agente_callix)
│       │   │   └── database_callix_clientes.py       # DatabaseClientesCallix (clientes.clientes_callix / vw_clientes_ativos)
│       │   ├── database_ipbox/
│       │   │   ├── database_ipbox.py                 # Carga Silver IPBox (chamadas_cliente_ipbox, chamadas_agente_ipbox)
│       │   │   └── database_ipbox_clientes.py        # DatabaseClientesIpbox (clientes.clientes_ipbox / vw_clientes_ipbox_ativos)
│       │   ├── database_vonix/
│       │   │   ├── database_vonix.py                 # Carga Silver Vonix (chamadas_cliente_vonix, lic_vonix, chamadas_agente_vonix)
│       │   │   └── database_vonix_clientes.py        # DatabaseClientesVonix (clientes.clientes_vonix / vw_clientes_vonix_ativos)
│       │   ├── database_operadora/
│       │   │   └── database_venditore.py             # Carga Silver Venditore (dados_operadora.venditore)
│       │   ├── database_indicadores/
│       │   │   └── database_desempenho.py            # Métricas de duração e status em indicadores.desempenho_pipeline
│       │   └── database_raw/
│       │       └── raw_data.py                       # Camada Raw (raw_vonix, raw_ipbox, raw_venditore)
│       ├── pipeline/
│       │   ├── pipeline_administrativo/pipeline_adm.py
│       │   ├── pipeline_discador/pipeline_callix.py
│       │   ├── pipeline_discador/pipeline_ipbox.py
│       │   ├── pipeline_discador/pipeline_vonix.py
│       │   └── pipeline_operadora/pipeline_venditore.py
│       └── utils/
│           ├── beautiful_soup_utils/
│           │   ├── beautiful_soup_utils.py           # Parsers HTML/CSV compartilhados
│           │   └── login_parser.py                   # Extração de authenticity_token (Vonix)
│           ├── callix_utils/headers_payloads.py      # Headers e payloads JSON:API Callix
│           ├── infra_utils/
│           │   ├── date_config.py                    # Formatação de datas por discador (D-1 padrão)
│           │   ├── execution_timer.py                # CronometroPipelines e medir_tempo_execucao
│           │   └── parsers.py                        # Parsers seguros (int/float/pt-BR/duração)
│           ├── logging_config/
│           │   ├── logging_config.py                 # Loggers por camada e espelhamento de erros
│           │   └── redaction.py                      # SensitiveDataFilter (mascaramento ***OCULTO***)
│           └── requests_utils/requests.py            # HttpRequisitions (retry 429/5xx, backoff+jitter) e validação HTTP
└── tests/                                            # Suíte pytest (11 módulos de teste + conftest.py)
```

---

## Como Funciona Cada Pipeline

### 1. Callix (`PipelineCallix`)
1. **Sincronização de contas centrais:** se `TOKEN_CALLIX` (ou `TOKEN_ADMIN`) estiver configurado, `CallixCentralClient` pagina `/api/v1/sub_accounts` e atualiza `clientes.clientes_callix` via `DatabaseClientesCallix.sincronizar_contas`.
2. **Leitura de ativos:** consulta `clientes.vw_clientes_ativos` (clientes ativos com token cadastrado).
3. **Extração paralela:** `coletar_clientes_paralelo` executa `CallixClienteCollector` via `ThreadPoolExecutor` (padrão `max_workers=5`, respeitando `Retry-After` em HTTP `429`), consultando `/api/v1/campaign_call_summaries` e paginando `/api/v1/user_performance_reports` (`page[limit]=2000`).
4. **Transformação e carga:** `LimpezaCallix.transformar` gera `ClienteRegistro` e `OperadorRegistro` (agrupando por `user_id` ou emitindo sentinela `"sem agente"` quando não há operadores), e `DatabaseCallix.db_callix` realiza `UPSERT` atômico em `dados_discador.chamadas_cliente_callix` e `dados_discador.chamadas_agente_callix`.

### 2. IPBox (`PipelineIpbox`)
1. **Autenticação híbrida (`IpboxAuthClient`):** autentica sessão por cookies em `/contech/autenticacao.php` (para scraping HTML) e utiliza o header `Authorization` com `IPBOX_TOKEN` para a API JSON.
2. **Extração:** coleta filas em `listFila.php`, filtra filas ativas (`LimpezaIpbox.filtrar_filas_ativas`, ignorando `"teste"` e `"disponivel"`), coleta `editFila.php`, `listUsuario.php` e os endpoints `/ipbox/api/getFilas`, `getTA1` e `getPA1`.
3. **Raw, transformação e carga:** quando `persistir_raw=True`, salva HTMLs e JSONs em `dados_raw.html_ipbox` e `dados_raw.json_ipbox`. Em seguida garante o ID em `clientes.clientes_ipbox`, transforma em `ClienteRegistro` / `OperadorRegistro` e persiste em `dados_discador.chamadas_cliente_ipbox` e `dados_discador.chamadas_agente_ipbox`.

### 3. Vonix (`PipelineVonix`)
1. **Autenticação e filas (`ConfigVonix`, `GetDadosVonix`):** extrai `authenticity_token` CSRF via `get_token_login_vonix`, autentica em `/login/signin` e lista filas em `/admin/queues` (ignorando prefixo `zz` e `manual`).
2. **Coleta com cadência (`TEMPO_VONIX`):** para cada fila, coleta `/admin/agents/{equipe}`, `/admin/queue_edit/{equipe}`, `/calls` (4 filtros: totais, `completed`, `discard`, `abandon`) e `/calls?to_csv=1` (produtividade de operadores), aplicando pausas configuráveis entre requisições e entre filas.
3. **Validação antes da persistência:** `LimpezaVonix` valida e transforma cliente/licenças e chamadas de operadores **antes** de gravar na camada Raw (`raw_vonix`), evitando sobrescrever dados válidos com HTML fora da janela de data.
4. **Carga:** persiste em `dados_discador.chamadas_cliente_vonix`, `dados_discador.lic_vonix` e `dados_discador.chamadas_agente_vonix`.

### 4. Venditore (`PipelineVenditore`)
1. **Autenticação em duas etapas:** `POST /security/validate` (XHR) seguido obrigatoriamente de `POST /security/redirect` (`action="LOGIN"`), detectando bloqueios de 2FA.
2. **Extração paginada:** consulta `/relatorioAgrupadoLinhas/data` (período máximo de 15 dias por coleta, até 50 páginas, com reautenticação automática caso a sessão expire) e grava o HTML bruto em `dados_raw.venditore_raw` (quando `persistir_raw=True`). Encerra sessão via `/security/logout` no bloco `finally`.
3. **Transformação e carga:** `VenditoreCleaning` converte números e durações pt-BR (`"X min Y seg"`) para `RegistroVenditore` e `DatabaseVenditore` grava em `dados_operadora.venditore` (`PK (tech, data)`).

### 5. Administrativo (`PipelineAdm`)
1. **Coleta Trello:** `coletar_dados_trello_administrativo` busca listas e cards abertos do board configurado (`TRELLO_BOARD_ID`).
2. **Higienização e carga:** `AdministrativoCleaning` extrai `tech` (`NNNN#NN`), classifica status (`ativo`, `inativo`, `cancelado`), filtra cancelados com mais de 90 dias (configurável) e persiste em `clientes.clientes_cadastrados`.
3. **Resolução de vínculos e views:** `DatabaseEquipeTech.sincronizar()` aplica o matcher determinístico em 5 níveis (`de_para_tech` → regex na equipe → histórico confiável sem poluição → nome normalizado → `pendente`), grava em `clientes.equipe_tech` (preservando vínculos manuais/validados) e atualiza as views do schema `resumo`.

---

## Modelo de Dados (PostgreSQL)

| Schema | Tabelas / Views | Responsabilidade |
|---|---|---|
| `clientes` | `clientes_callix`, `clientes_ipbox`, `clientes_vonix`, `vw_clientes_ativos`, `vw_clientes_ipbox_ativos`, `vw_clientes_vonix_ativos`, `clientes_cadastrados`, `equipe_tech`, `de_para_tech` | Catálogo de clientes por discador (IDs `100000..999999`), cadastro mestre do Trello e vínculos `equipe → tech` |
| `dados_discador` | `chamadas_cliente_{callix,ipbox,vonix}`, `chamadas_agente_{callix,ipbox,vonix}`, `lic_vonix` | Camada Silver de chamadas por cliente, produtividade por agente e licenças Vonix |
| `dados_operadora` | `venditore` (e `dados_operadora_agitel` referenciada na view consolidada) | Custos e minutagem tarifada por `tech` e `data` |
| `dados_raw` | `dados_cliente_vonix`, `dados_operador_vonix`, `fila_vonix_raw`, `html_ipbox`, `json_ipbox`, `venditore_raw` | Camada Raw com payloads HTML/JSON brutos para reprocessamento e auditoria |
| `indicadores` | `desempenho_pipeline` | Duração em segundos e status (`sucesso`/`falha`) por `(data, pipeline_nome)` |
| `resumo` | `vw_resumo_clientes`, `vw_resumo_agentes`, `view_op_venditore`, `vw_resumo_operadora` | Views analíticas unificando discadores, operadoras e cadastro de clientes |

---

## Configuração do Ambiente

### 1. Pré-requisitos
- **Python 3.13** (alvo do CI em `.github/workflows/ci.yml`; compatível com Python 3.11+)
- **PostgreSQL** (local ou **Supabase** via Session Pooler com `SSLMODE_DB=require`)
- Ferramentas CLI `pg_dump` e `psql` (necessárias apenas para `scripts/migrar_para_supabase.py --executar`)

### 2. Instalação

```bash
python -m venv .venv
.venv\Scripts\activate
pip install -r requirements-dev.txt
```

### 3. Variáveis de Ambiente (`.env`)

Crie um arquivo `.env` na raiz do projeto com base em `.env.example`:

- **Banco principal:** `HOST_DB`, `PORT_DB`, `DATABASE_CONTECH`, `USER_DB`, `SENHA_DB`, `SSLMODE_DB`
- **Callix:** `URL_CALLIX` (ou `URL_CALLIX_GERAL`), `TOKEN_CALLIX` (ou `TOKEN_ADMIN`)
- **IPBox:** `URL_IPBOX`, `IPBOX_LOGIN`, `IPBOX_PASSWORD`, `IPBOX_TOKEN`
- **Vonix:** `URL_BASE_VONIX6`, `LOGIN_VONIX`, `SENHA_VONIX`, `TEMPO_VONIX`
- **Venditore:** `URL_VENDITORE`, `LOGIN_VENDITORE`, `SENHA_VENDITORE`
- **Trello (Administrativo):** `TRELLO_API_KEY`, `TRELLO_TOKEN`, `TRELLO_BOARD_ID`, `URL_TRELLO` (opcional)
- **Execução e logs:** `MAX_FALHAS_PIPELINE`, `RIVEX_LOG_DIR` (opcional)
- **Migração Supabase (`scripts/migrar_para_supabase.py`):** `SUPABASE_HOST`, `SUPABASE_PORT`, `SUPABASE_DB`, `SUPABASE_USER`, `SUPABASE_PASSWORD`

---

## Execução e Operações

### Pipelines via CLI (`main.py`)

```bash
# Executar um pipeline específico (data padrão: ontem / D-1)
python main.py --pipeline callix
python main.py --pipeline ipbox
python main.py --pipeline vonix
python main.py --pipeline venditore

# Executar todos os pipelines registrados para uma data específica
python main.py --pipeline all --data 2026-11-17
```

### Pipeline Administrativo (`PipelineAdm`)

```bash
python -m src.rivex.pipeline.pipeline_administrativo.pipeline_adm
# Flags opcionais: --dias-cancelamento 90 --sincronizar-vinculos --atualizar-views
```

### Scripts de Manutenção e Migração (`scripts/`)

```bash
# Gerenciar tokens Bearer por cliente Callix (sem expor segredos no stdout)
python scripts/manage_callix_tokens.py listar
python scripts/manage_callix_tokens.py definir --equipe "<nome_equipe>"
python scripts/manage_callix_tokens.py auditar

# Diagnosticar tamanho dos schemas locais e migrar Silver/Resumo para o Supabase
python scripts/migrar_para_supabase.py --apenas-diagnostico
python scripts/migrar_para_supabase.py --executar --excluir-raw --limpar-dump
```

Scripts SQL manuais idempotentes:
- `scripts/bootstrap_postgres.sql`: prepara schemas, colunas, índices únicos e tabela vertical `indicadores.desempenho_pipeline`.
- `scripts/vincular_equipe_tech.sql`: cria `clientes.equipe_tech` e as views consolidadas em `resumo`.

### Agendamento no Windows (`run_rivex.bat`)

```bat
run_rivex.bat
```

Executa em sequência `main.py --pipeline all` e `scripts\migrar_para_supabase.py --executar --excluir-raw --limpar-dump`, redirecionando a saída para `logging_execution\system\scheduler\rivex_cron.log`.

### GitHub Actions (`.github/workflows/`)
- **`ci.yml`:** executa `pytest -v` em Python 3.13 a cada `push` e `pull_request` nas branches `main` e `master`.
- **`rivex-daily.yml`:** permite disparo manual (`workflow_dispatch`) escolhendo `--pipeline` (`all`, `callix`, `ipbox`, `vonix`, `venditore`) e `--data`, com upload da pasta `logging_execution/` como artefato por 14 dias.

---

## Testes e Observabilidade

### Suíte de Testes (`pytest`)

```bash
.venv\Scripts\python.exe -m pytest -v
```

A suíte em `tests/` conta com 11 módulos de teste (`test_administrativo.py`, `test_callix_token_manager.py`, `test_cloud_config.py`, `test_desempenho_pipeline.py`, `test_load_layer.py`, `test_logging_config.py`, `test_pipeline_callix.py`, `test_refatoracoes_rivex.py`, `test_transform_refatoracoes.py`, `test_venditore.py`, `test_vonix_operadores.py`) e fixture global em `tests/conftest.py` que isola os arquivos de log em diretório temporário.

### Logs e Mascaramento de Segredos

Os logs em produção são gravados sob demanda (`delay=True`) em `logging_execution/` separados por `extract/`, `transform/`, `load/`, `pipeline/` e `system/`, com espelhamento automático de erros em `logging_execution/pipeline/errors/`. O filtro `SensitiveDataFilter` (`src/rivex/utils/logging_config/redaction.py`) mascara tokens, senhas, headers de autorização e credenciais em URLs como `***OCULTO***`.

---

## Tecnologias Utilizadas

- **Python 3.13** — linguagem principal e paralelismo (`ThreadPoolExecutor`)
- **Pydantic (`2.14.3`)** — validação estrita e contratos canônicos de dados
- **Requests (`2.32.5`)** — cliente HTTP com sessão, retry (`429`, `500`, `502`, `503`, `504`), `Retry-After` e backoff com jitter
- **BeautifulSoup4 (`4.14.3`)** — parsing e higienização de relatórios HTML (IPBox, Vonix, Venditore)
- **Psycopg2 (`2.9.11`)** — driver PostgreSQL com transações atômicas e `UPSERT`
- **python-dotenv (`1.2.1`)** — carregamento de variáveis de ambiente
- **Pytest** — testes unitários e de contrato

---

## Autor

**Victor Amador Viegas**  
Desenvolvedor — Projeto Rivex
