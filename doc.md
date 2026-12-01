# Documentação Técnica — Projeto Rivex

> Plataforma ETL em Python para extração automatizada, higienização, validação de contratos (Pydantic) e carga idempotente (`UPSERT`) de indicadores operacionais de **discadores telefônicos** (**Callix**, **IPBox** e **Vonix**) no **PostgreSQL**.

---

## Sumário

1. [Visão Geral e Arquitetura](#1-visão-geral-e-arquitetura)
2. [Estrutura Completa de Diretórios e Subdiretórios](#2-estrutura-completa-de-diretórios-e-subdiretórios)
3. [Ponto de Entrada, CLI e Agendamento](#3-ponto-de-entrada-cli-e-agendamento)
4. [Braço 1 — Configuração (`src/rivex/config`)](#4-braço-1--configuração-srcrivexconfig)
5. [Braço 2 — Domínio e Contratos (`src/rivex/domain`)](#5-braço-2--domínio-e-contratos-srcrivexdomain)
6. [Braço 3 — Pipelines Orquestradoras (`src/rivex/pipeline`)](#6-braço-3--pipelines-orquestradoras-srcrivexpipeline)
7. [Braço 4 — Extração / Environments (`src/rivex/environments`)](#7-braço-4--extração--environments-srcrivexenvironments)
8. [Braço 5 — Transformação e Higienização (`src/rivex/data_processing`)](#8-braço-5--transformação-e-higienização-srcrivexdata_processing)
9. [Braço 6 — Persistência e Banco de Dados (`src/rivex/database`)](#9-braço-6--persistência-e-banco-de-dados-srcrivexdatabase)
10. [Braço 7 — Utilitários, Infraestrutura e Logging (`src/rivex/utils`)](#10-braço-7--utilitários-infraestrutura-e-logging-srcrivexutils)
11. [Braço 8 — Testes, CI/CD e Documentação Auxiliar](#11-braço-8--testes-cicd-e-documentação-auxiliar)
12. [Guia Operacional e Extensão do Sistema](#12-guia-operacional-e-extensão-do-sistema)

---

## 1. Visão Geral e Arquitetura

O **Rivex** automatiza o ciclo diário **ETL (Extract, Transform, Load)** de múltiplos discadores telefônicos para um banco de dados **PostgreSQL** (`contech_data`), consolidando:

- Cadastro e identificação única (ID `IDENTITY` de 6 dígitos) de clientes/filas em `clientes.*`;
- Armazenamento bruto (HTML e JSON) para auditoria e reprocessamento em `dados_raw.*` (IPBox e Vonix);
- Métricas operacionais diárias de chamadas e produtividade/licenças de agentes em `dados_discador.*`;
- Telemetria de tempo de execução das próprias pipelines em `indicadores.desempenho_pipeline`.

### Stack Tecnológica

| Componente | Tecnologia / Biblioteca | Uso no Projeto |
| :--- | :--- | :--- |
| Linguagem | Python 3.13+ (`ci.yml` testa em 3.13) | Núcleo do ETL e paralelismo (`ThreadPoolExecutor`) |
| HTTP | `requests` (`2.32.5`) | Sessões HTTP, chamadas REST JSON:API e scraping autenticado |
| Parsing HTML | `beautifulsoup4` (`4.14.3`) | Extração de tabelas, formulários e tokens CSRF (IPBox e Vonix) |
| Validação | `pydantic` (`2.14.3`) | Contratos imutáveis `ClienteRegistro`, `OperadorRegistro`, `ResumoExecucao` |
| Banco de Dados | `psycopg2-binary` (`2.9.11`) | Conexão PostgreSQL, DDL/migrações e `UPSERT` transacional |
| Configuração | `python-dotenv` (`1.2.1`) | Leitura de variáveis de ambiente a partir de `.env` |
| Testes | `pytest` (`9.0.2`) | Testes unitários e de integração com mocks |

### Fluxo Arquitetural de Alto Nível

```mermaid
flowchart TD
    CLI["main.py (CLI) / run_rivex.bat"] --> CFG["src/rivex/config/settings.py"]
    CLI --> TIMER["CronometroPipelines"]
    CLI --> P_CALLIX["PipelineCallix"]
    CLI --> P_IPBOX["PipelineIpbox"]
    CLI --> P_VONIX["PipelineVonix"]

    subgraph EXTRACT ["Extract (src/rivex/environments)"]
        E_CALLIX["CallixCentralClient & CallixClienteCollector (API REST v1)"]
        E_IPBOX["IpboxAuthClient, ColetaHtmlIpbox & ColetaApiIpbox"]
        E_VONIX["ConfigVonix & GetDadosVonix (CSRF + HTML)"]
    end

    subgraph TRANSFORM ["Transform (src/rivex/data_processing + domain)"]
        T_CALLIX["LimpezaCallix -> ClienteRegistro / OperadorRegistro"]
        T_IPBOX["LimpezaIpbox -> ClienteRegistro / OperadorRegistro"]
        T_VONIX["LimpezaVonix -> Silver Dict -> ClienteRegistro"]
    end

    subgraph LOAD ["Load (src/rivex/database)"]
        DB_RAW["dados_raw.* (IPBox & Vonix)"]
        DB_CLI["clientes.* (Catálogo de IDs & Views)"]
        DB_DISC["dados_discador.* (Chamadas & Agentes/Licenças)"]
        DB_IND["indicadores.desempenho_pipeline"]
    end

    P_CALLIX --> E_CALLIX --> T_CALLIX --> DB_DISC
    P_CALLIX --> DB_CLI

    P_IPBOX --> E_IPBOX --> DB_RAW
    E_IPBOX --> T_IPBOX --> DB_DISC
    P_IPBOX --> DB_CLI

    P_VONIX --> E_VONIX --> DB_RAW
    E_VONIX --> T_VONIX --> DB_DISC
    P_VONIX --> DB_CLI

    TIMER --> DB_IND
```

---

## 2. Estrutura Completa de Diretórios e Subdiretórios

```text
Rivex/
├── main.py                                  # Entrypoint CLI principal (--pipeline, --data)
├── run_rivex.bat                            # Wrapper Windows para execução agendada (Task Scheduler)
├── pyproject.toml                           # Configuração do Pyright (extraPaths = ["."])
├── pytest.ini                               # Configuração do Pytest (testpaths = tests)
├── requirements.txt                         # Dependências de runtime (versões pinadas)
├── requirements-dev.txt                     # Dependências de desenvolvimento (inclui pytest)
├── .env.example                             # Modelo de variáveis de ambiente
├── README.md                                # Apresentação resumida do projeto
├── doc.md                                   # Esta documentação técnica completa
├── .github/
│   └── workflows/
│       └── ci.yml                           # Pipeline de CI no GitHub Actions (pytest em Python 3.13)
├── docs/
│   ├── design/
│   │   └── logging_architecture.md          # Especificação arquitetural do sistema de logging
│   ├── investigacao_vonix/
│   │   └── relatorio_vonix.md               # Investigação técnica do portal Vonix
│   └── relatorio_vonix_robustez.md          # Relatório de robustez da coleta Vonix
├── logging_execution/                       # Logs gerados em runtime (isolados por camada/serviço)
│   ├── extract/{callix,ipbox,vonix}/
│   ├── transform/{callix,ipbox,vonix}/
│   ├── load/{callix,ipbox,vonix,database}/
│   ├── pipeline/{executions,errors}/
│   └── system/{database,scheduler}/
├── Log/                                     # Diretório legado de logs antigos (não usado pelo logging atual)
├── tests/                                   # Suíte de testes automatizados (pytest)
│   ├── conftest.py                          # Fixtures compartilhadas de teste
│   ├── test_desempenho_pipeline.py          # Testes de CronometroPipelines e DatabaseDesempenhoPipeline
│   ├── test_logging_config.py               # Testes de logging, caminhos e redação de segredos
│   ├── test_pipeline_callix.py              # Testes de Extract, Transform, Load e Pipeline do Callix
│   └── e2e/                                 # Diretório reservado para testes end-to-end
└── src/
    └── rivex/
        ├── config/                          # Carregamento de variáveis de ambiente e credenciais
        │   └── settings.py
        ├── domain/                          # Modelos Pydantic, protocolos e exceções de domínio
        │   ├── exceptions.py
        │   └── registros.py
        ├── pipeline/                        # Orquestradores ETL de ponta a ponta
        │   ├── pipeline_discador/
        │   │   ├── pipeline_callix.py
        │   │   ├── pipeline_ipbox.py
        │   │   ├── pipeline_vonix.py
        │   │   └── Log/                     # Logs locais legados (não utilizados em produção)
        │   └── pipeline_operadora/          # Diretório reservado para futuras pipelines de operadoras
        ├── environments/                    # Camada Extract (integração HTTP/API/Scraping)
        │   ├── discadores/
        │   │   ├── Callix/
        │   │   │   └── callix.py
        │   │   ├── IPBox/
        │   │   │   ├── colect_ipbox.py
        │   │   │   └── payloads_ipbox.py
        │   │   └── vonix/
        │   │       ├── fluxo_coleta.py
        │   │       └── payloads_vonix.py
        │   └── operadoras/                  # Diretório reservado para futuras integrações de operadoras
        ├── data_processing/                 # Camada Transform (limpeza, filtros e empacotamento)
        │   ├── Callix/
        │   │   └── limpeza_callix.py
        │   ├── IPBox/
        │   │   └── limpeza_ipbox.py
        │   └── Vonix/
        │       └── limpeza_vonix.py
        ├── database/                        # Camada Load (conexão, DDL, migrações e UPSERT)
        │   ├── config_database.py
        │   ├── database_callix/
        │   │   ├── database_callix.py
        │   │   └── database_callix_clientes.py
        │   ├── database_ipbox/
        │   │   ├── database_ipbox.py
        │   │   └── database_ipbox_clientes.py
        │   ├── database_vonix/
        │   │   ├── database_vonix.py
        │   │   └── database_vonix_clientes.py
        │   ├── database_raw/
        │   │   └── raw_data.py
        │   └── database_indicadores/
        │       └── database_desempenho.py
        └── utils/                           # Bibliotecas transversais (HTTP, BS4, datas, timer, logging)
            ├── beautiful_soup_utils/
            │   ├── beautiful_soup_utils.py
            │   └── login_parser.py
            ├── callix_utils/
            │   ├── __init__.py
            │   └── headers_payloads.py
            ├── infra_utils/
            │   ├── date_config.py
            │   └── execution_timer.py
            ├── logging_config/
            │   ├── __init__.py
            │   ├── logging_config.py
            │   ├── redaction.py
            │   └── request_log/             # Diretório reservado/vazio
            ├── requests_utils/
            │   └── requests.py
            ├── database_utils/              # Diretório reservado/vazio
            ├── environments_utils/          # Diretório reservado/vazio
            └── utils_system/                # Diretório reservado/vazio
```

---

## 3. Ponto de Entrada, CLI e Agendamento

### `main.py`

Arquivo responsável pela interface de linha de comando e orquestração global das execuções:

- **Registro de pipelines (`PIPELINES`):** mapeia `"callix"` → `PipelineCallix`, `"ipbox"` → `PipelineIpbox`, `"vonix"` → `PipelineVonix`.
- **Argumentos CLI (`argparse`):**
  - `--pipeline` *(obrigatório)*: aceita `callix`, `ipbox`, `vonix` ou `all`.
  - `--data` *(opcional)*: data de referência no formato `YYYY-MM-DD`. Quando omitida, assume `DateConfig.ontem()` (D-1).
- **Fluxo de execução (`main()`):**
  1. Carrega configurações via `carregar_settings(args.pipeline)`.
  2. Instancia `CronometroPipelines()` para medir cada pipeline individualmente.
  3. Itera sobre os alvos selecionados. Para cada pipeline:
     - Mede o tempo no bloco `with cronometro.medir_pipeline(nome):`.
     - Executa `_executar_pipeline(...)` chamando `pipeline.executar(data=data_ref)`.
     - Marca `houve_falha_critica = True` se `len(resumo.falhas) > settings.max_falhas_pipeline`, se `resumo.total > 0 and resumo.persistidos == 0`, ou se ocorrer qualquer exceção não tratada (o loop continua para a próxima pipeline).
  4. Consolida os tempos e grava o desempenho em `indicadores.desempenho_pipeline` via `enviar_desempenho_pipeline(...)`, desde que `settings.db` esteja configurado.
  5. Retorna código de saída `0` (sucesso) ou `1` (falha crítica).

### `run_rivex.bat`

Script Windows projetado para o **Task Scheduler**:
- Define o diretório de trabalho na raiz do repositório (`cd /d "%~dp0"`).
- Garante a existência de `logging_execution\system\scheduler`.
- Executa `".venv\Scripts\python.exe" "main.py" --pipeline all` anexando `stdout` e `stderr` em `logging_execution\system\scheduler\rivex_cron.log`.
- Propaga o `%ERRORLEVEL%` retornado por `main.py`.

---

## 4. Braço 1 — Configuração (`src/rivex/config`)

Concentrado em `src/rivex/config/settings.py`:

- **`DatabaseSettings` (dataclass imutável):** `host`, `port`, `database`, `user`, `password`.
- **`Settings` (dataclass imutável):** agrega `db: Optional[DatabaseSettings]`, `max_falhas_pipeline: int` e slots opcionais `callix`, `ipbox`, `vonix`.
- **`carregar_settings(pipeline)`:** carrega `.env` via `load_dotenv()`, monta `DatabaseSettings` (quando `HOST_DB`, `DATABASE_CONTECH`, `USER_DB` e `SENHA_DB` estão presentes) e lê `MAX_FALHAS_PIPELINE` (padrão `0`).
- **`CredenciaisCallix`:** recarrega `.env` (`override=True`), normaliza `URL_CALLIX` (ou `URL_CALLIX_GERAL`, fallback `https://contechsystem.callix.com.br`) e `TOKEN_CALLIX`.
- **`CredenciaisVonix`:** lê `LOGIN_VONIX` e `SENHA_VONIX`.

### Tabela de Variáveis de Ambiente

| Variável | Uso | Onde é lida |
| :--- | :--- | :--- |
| `HOST_DB`, `PORT_DB`, `DATABASE_CONTECH`, `USER_DB`, `SENHA_DB` | Conexão PostgreSQL (`PORT_DB` padrão `5432`) | `settings.py`, `config_database.py`, `raw_data.py` |
| `MAX_FALHAS_PIPELINE` | Limite tolerado de falhas por pipeline antes de `EXIT=1` (padrão `0`) | `settings.py` → `main.py` |
| `URL_CALLIX` / `URL_CALLIX_GERAL` | URL do ambiente central Callix | `settings.py` (`CredenciaisCallix`) |
| `TOKEN_CALLIX` | Bearer token do ambiente central Callix (subcontas) | `settings.py` (`CredenciaisCallix`) |
| `URL_IPBOX`, `IPBOX_LOGIN`, `IPBOX_PASSWORD`, `IPBOX_TOKEN` | URL base, login web e token API do IPBox | `pipeline_ipbox.py` |
| `URL_BASE_VONIX6`, `LOGIN_VONIX`, `SENHA_VONIX` | URL base e credenciais do portal Vonix | `pipeline_vonix.py`, `settings.py` |
| `RIVEX_LOG_DIR` | Sobrescreve o diretório raiz de logs (padrão `<repo>/logging_execution`) | `logging_config.py` |

---

## 5. Braço 2 — Domínio e Contratos (`src/rivex/domain`)

Define a linguagem ubíqua e os contratos validados entre Transform e Load.

### `src/rivex/domain/registros.py`

- **`gerar_id_cliente() -> int`:** gera inteiro randômico entre `10000` e `99999` como fallback quando um `id` não é fornecido.
- **`ClienteRegistro` (`BaseModel`, `frozen=True`):** contrato canônico de métricas diárias por cliente/fila:
  - `id` (`1..999999`), `discador` (`"Callix" | "IPBox" | "Vonix"`), `tech` (`>= 0`), `cliente` (string não vazia), `data` (`date`).
  - Métricas: `chamadas`, `aceitas`, `recusadas`, `abandonadas` (todos `int >= 0`), `agressividade` (`float >= 0.0`), `operadores_contratados` (`int >= 0`), `lucro_empresa` (`Decimal >= 0`, quantizado com 2 casas), `rota_cliente` (`Optional[str]`).
  - Validadores: normalizam espaços de `cliente`, convertem `tech` vazio/`None` para `0`, quantizam `lucro_empresa` e garantem `tech = id` quando `discador == "Callix"` e `tech == 0`.
- **`OperadorRegistro` (`BaseModel`, `frozen=True`):** contrato canônico de produtividade por operador:
  - `id` (`1..999999`), `discador`, `tech`, `cliente`, `data`, `nome_operador` (não vazio), `chamada_aceita` (`int >= 0`).
- **`ResumoExecucao` (`BaseModel`):** retorno padrão de toda pipeline (`pipeline`, `total`, `persistidos`, `falhas`, `erro_fatal` e propriedade `teve_falha`).
- **`PipelineProtocol` (`Protocol`, `@runtime_checkable`):** exige atributo `nome: str` e método `executar(self, data: date) -> ResumoExecucao`.

### `src/rivex/domain/exceptions.py`

Hierarquia de exceções tipadas:
- `RivexError(Exception)` — base do domínio.
- `ErroConfiguracao(RivexError)` — variáveis ou parâmetros obrigatórios ausentes.
- `ErroAutenticacao(RivexError)` — falha de login, sessão expirada ou HTTP 401/403.

---

## 6. Braço 3 — Pipelines Orquestradoras (`src/rivex/pipeline`)

Localizadas em `src/rivex/pipeline/pipeline_discador/`, cada classe implementa `PipelineProtocol` e coordena Extract → Transform → Load.

### 6.1 `PipelineCallix` (`pipeline_callix.py`)
1. Abre conexão compartilhada (`conexao_rivex`) e inicializa `DatabaseClientesCallix`.
2. **Sincronização central (`_sincronizar_ambiente_central`):** se `TOKEN_CALLIX` existir no ambiente, consulta `/api/v1/sub_accounts` via `CallixCentralClient`, higieniza com `LimpezaCallix.limpar_contas_centrais` e sincroniza `clientes.clientes_callix` (preservando `id` e `token`, desativando contas órfãs). Caso contrário, loga aviso e segue com o cadastro existente no banco.
3. Loga aviso para clientes ativos sem token (`listar_ativos_sem_token`) e consulta `clientes.vw_clientes_ativos` (`consultar_view`), fechando a conexão antes da fase HTTP.
4. **Extração paralela (`coletar_clientes_paralelo`):** executa até `max_workers` (padrão `5`) threads via `ThreadPoolExecutor`, criando uma `CallixClienteCollector` (com sessão própria) por cliente. Erros por cliente são isolados na lista `falhas`.
5. **Transform + Load:** abre nova conexão (`DatabaseCallix`), empacota cada cliente via `LimpezaCallix.empacotar_cliente` e persiste com `db_callix.db_callix(cliente_reg, agentes_reg)`.

### 6.2 `PipelineIpbox` (`pipeline_ipbox.py`)
1. Inicia `IpboxAuthClient` com credenciais de `Settings.ipbox` ou `.env`.
2. **Extração:**
   - Autentica no painel PHP e coleta `listFila.php` (`coletar_ids_filas`).
   - Filtra filas ativas via `LimpezaIpbox.filtrar_filas_ativas`.
   - Coleta HTML de `listUsuario.php` e `editFila.php` de cada fila (`ColetaHtmlIpbox.coletar_por_ids`).
   - Coleta via API JSON: `getFilas` (lista de filas), `getPA1` (agentes do período) e, para cada fila, extrai o nome da `operacao` do HTML e chama `getTA1` (`coletar_chamadas`).
3. **Carga Raw (opcional, `persistir_raw=True`):** persiste HTMLs em `dados_raw.html_ipbox` e JSONs em `dados_raw.json_ipbox` via `raw_ipbox`.
4. **Transform + Load:** abre `conexao_rivex`, inicializa `DatabaseClientesIpbox` e `DatabaseIpbox`, garante o ID `IDENTITY` de cada fila (`garantir_id_cliente`), empacota `ClienteRegistro` e `list[OperadorRegistro]`, registra logs de transformação e executa `db_ipbox.db_ipbox(...)`.

### 6.3 `PipelineVonix` (`pipeline_vonix.py`)
1. Instancia `GetDadosVonix(base)` (com `URL_BASE_VONIX6`) e `LimpezaVonix`.
2. **Extração + Carga Raw:**
   - Coleta `/admin/queues` (`get_filas_raw`) e filtra filas disponíveis (`filtrar_filas_disponiveis`).
   - Se `persistir_raw=True`, abre `raw_vonix`, grava `fila_vonix_raw` e, para cada fila, coleta `agents`, `queue_edit` e `calls` (`coletar`) e grava em `dados_cliente_vonix` e `dados_operador_vonix`.
3. **Transform (`gerar_silver`):** transforma o HTML coletado de cada fila em dicionário silver (`chamadas_automaticas`, `agressividade`, `operadores_ativos`, `rota`, `nome_fila`).
4. **Catálogo de Clientes:** abre `DatabaseClientesVonix` e resolve `mapa_ids[equipe]` via `garantir_id_cliente(equipe, nome_fila)`.
5. **Load:** abre `DatabaseVonix`, constrói `ClienteRegistro` e lista de dicionários de operadores (`matricula`, `id`, `nome_operador`, `fila`, `data`) e persiste via `db.db_vonix(...)`.

---

## 7. Braço 4 — Extração / Environments (`src/rivex/environments`)

### 7.1 Callix (`src/rivex/environments/discadores/Callix/callix.py`)
- **`GerarUrlCallix`:** normaliza subdomínios ou URLs completas e gera endpoints da API REST v1:
  - `/api/v1/sub_accounts` (central)
  - `/api/v1/campaign_call_summaries` (resumo de chamadas de campanha)
  - `/api/v1/user_performance_reports` (performance de operadores com `include=user`)
- **`_get_json_com_retry_429`:** executa GET via `HttpRequisitions` com tratamento de `HTTP 429` (respeita `Retry-After` numérico ou espera padrão de `60s`, até `5` tentativas), levanta `ErroAutenticacao` em `401`/`403` e `RuntimeError` em demais `>= 400`.
- **`CallixCentralClient`:** pagina `/api/v1/sub_accounts` (`limit=2000`, até `max_paginas=100`).
- **`CallixClienteCollector`:** coleta `campaign_call_summaries` e pagina `user_performance_reports` para a data solicitada.

### 7.2 IPBox (`src/rivex/environments/discadores/IPBox/`)
- **`colect_ipbox.py`:**
  - `UrlIpbox`: constrói URLs PHP (`/contech/autenticacao.php`, `listFila.php`, `editFila.php`, `listUsuario.php`) e endpoints API (`/ipbox/api/getFilas`, `getTA1`, `getPA1`).
  - `IpboxAuthClient`: gerencia login por formulário (`doLogin=1`), detecta falha/expiração de sessão via redirecionamento para `autenticacao.php`, expõe `req_html`, `req_api` (header `Authorization`) e `coletar_ids_filas` (parseando `tr.linha1`/`linha2`).
  - `ColetaHtmlIpbox`: coleta `listUsuario.php` uma vez e `editFila.php` por `obj_fila_id`.
  - `ColetaApiIpbox`: consulta `getFilas`, `getTA1` (por operação e período `YYYYMMDD000000`–`YYYYMMDD235959`) e `getPA1`.
- **`payloads_ipbox.py`:** centraliza headers web/API e payloads de login, filas, usuários e período.

### 7.3 Vonix (`src/rivex/environments/discadores/vonix/`)
- **`fluxo_coleta.py`:**
  - `GerarUrlVonix`: URLs de login (`/login/signin`), troca de filtro de fila (`/login/set_show_queue`), listagem de filas (`/admin/queues`), agentes (`/admin/agents/{equipe}`), edição de fila (`/admin/queue_edit/{equipe}`) e resumo de chamadas (`/overview/calls`).
  - `ConfigVonix`: obtém o `authenticity_token` CSRF do formulário de login (via `get_token_login_vonix`), realiza POST de autenticação e mantém sessão + CSRF atualizado ao navegar em `/admin/queues`.
  - `GetDadosVonix`: coleta `agents`, `queue_edit` e `calls` (enviando POST `application/x-www-form-urlencoded` em `/login/set_show_queue` com `queue_id[]=equipe` e `return_to=/overview/calls`).
- **`payloads_vonix.py`:** monta headers (`user-agent`) e payload de login usando `CredenciaisVonix`.

---

## 8. Braço 5 — Transformação e Higienização (`src/rivex/data_processing`)

### 8.1 `LimpezaCallix` (`Callix/limpeza_callix.py`)
- **`limpar_contas_centrais`:** normaliza `subdomain`, constrói URL `https://{equipe}.callix.com.br`, interpreta `status` (`"active"` ou código `3`) e extrai `max_simultaneous_web_access` como `operadores_contratados`.
- **`limpar_chamadas`:** soma os contadores de `campaign_call_summaries`:
  - `chamadas` ← `outgoing_count`
  - `aceitas` ← `outgoing_completed_count`
  - `abandonadas` ← `outgoing_missed_agents_count`
  - `recusadas` ← `max(0, outgoing_missed_count - abandonadas)`
- **`limpar_operadores`:** cruza `data` com `included` (`type == "users"`), usa `campaign_calls` (fallback `answered_count`) e agrega por `nome_operador`.
- **`empacotar_cliente`:** remove sufixo `"contech"` do nome da equipe, valida em `ClienteRegistro` e `OperadorRegistro` (inserindo placeholder `"sem agente"` com `chamada_aceita=0` quando não há operadores) e registra logs em `TransformLogger`.

### 8.2 `LimpezaIpbox` (`IPBox/limpeza_ipbox.py`)
- **Helpers de texto:** `limpar_nome_cliente` (faz `html.unescape` e corta no primeiro `" - "`) e `normalizar_nome_comparacao` (remove acentos via NFD, normaliza espaços e converte para minúsculas).
- **`filtrar_filas_ativas`:** descarta filas vazias, contendo `"teste"` ou iguais a `"disponivel"`.
- **Extração HTML (`edit_fila_html`):** extrai `operacao` (`select[name=obj_fila_cc_operacao_id]`), `agressividade` (`obj_fila_valor_overdial`), `rota` (`obj_fila_canal_dialer`) e lista deduplicada de operadores (`gridUsuarios` / `intGridUsuarios` com papel `"agente"`).
- **`extrair_chamadas_json`:** mapeia `total` → `totais`, `ATENDIDO` → `aceitas`, `OCUPADO + SEM_RESPOSTA + DESCONHECIDO` → `recusadas`, `CONGESTIONADO` → `abandonadas`.
- **`extrair_agentes_json`:** filtra `getPA1` ignorando `"TOTAIS"`, comparando `times[0]` normalizado com o nome do cliente, e gera `list[OperadorRegistro]`.
- **`empacotar_cliente`:** retorna `ClienteRegistro` com `operadores_contratados = len(operadores)`.

### 8.3 `LimpezaVonix` (`Vonix/limpeza_vonix.py`)
- **`listar_filas` / `filtrar_filas_disponiveis`:** extrai filas de `/admin/queues` e exclui filas cujo ID ou nome comece com `zz` (ex.: `ZzDisponivel`, `ZzInativado`) ou contenha `manual`.
- **Extração de `queue_edit`:** `extrair_nome_fila` (`input#queue_name`), `extrair_agressividade` (`input#dialer_dial_speed`), `extrair_rota` (`select#queue_lcr_profile_id`).
- **`extrair_chamadas_automaticas`:** delega para `extrair_chamadas_automaticas_html`, isolando apenas o bloco "Parâmetros de qualidade" de chamadas automáticas para a coluna correspondente à `data_ref`.
- **`extrair_operadores_ativos`:** filtra operadores com `Último Login == "Logado"` e opcionalmente filtra pela fila alvo.
- **`gerar_silver_cliente`:** consolida o dicionário silver do cliente.

---

## 9. Braço 6 — Persistência e Banco de Dados (`src/rivex/database`)

### 9.1 Conexão e Classe Base (`config_database.py`)
- **`ConexaoDatabaseRivex`:** abre conexão `psycopg2` (via `DatabaseSettings` ou `.env`), implementa context manager (`__enter__`/`__exit__`) e registra eventos em `SystemLogger("database")`.
- **`conexao_rivex(db_settings)`:** context manager utilitário que garante o fechamento da conexão ao sair do bloco `with`.
- **`DatabaseBase`:** aceita conexão compartilhada ou cria própria; implementa `criar_tabelas` (executa DDL + lista de migrações com commit/rollback) e `enviar_dados` (executa `query_insert_chamada` e `executemany` em `query_insert_operador` em transação única).

### 9.2 Mapa de Schemas e Tabelas no PostgreSQL

| Schema | Tabela / View | Chave Primária / Única | Módulo Responsável | Finalidade |
| :--- | :--- | :--- | :--- | :--- |
| `clientes` | `clientes_callix` | PK `id` (IDENTITY 100000–999999), UNIQUE `equipe` | `database_callix_clientes.py` | Cadastro de contas Callix, URL, token, status e operadores contratados |
| `clientes` | `vw_clientes_ativos` *(view)* | — | `database_callix_clientes.py` | Filtra contas Callix ativas com `token` preenchido |
| `clientes` | `clientes_ipbox` | PK `id` (IDENTITY 100000–999999), UNIQUE `equipe` | `database_ipbox_clientes.py` | Cadastro de filas IPBox com ID único imutável |
| `clientes` | `vw_clientes_ipbox_ativos` *(view)* | — | `database_ipbox_clientes.py` | Filtra filas IPBox ativas |
| `clientes` | `clientes_vonix` | PK `id` (IDENTITY 100000–999999), UNIQUE `equipe` | `database_vonix_clientes.py` | Cadastro de filas Vonix com ID único imutável |
| `clientes` | `vw_clientes_vonix_ativos` *(view)* | — | `database_vonix_clientes.py` | Filtra filas Vonix ativas |
| `dados_raw` | `dados_cliente_vonix` | PK `id`, UNIQUE `(equipe, data)` | `database_raw/raw_data.py` (`raw_vonix`) | HTML bruto de `queue_edit` e `calls` |
| `dados_raw` | `dados_operador_vonix` | PK `id`, UNIQUE `(equipe, data)` | `database_raw/raw_data.py` (`raw_vonix`) | HTML bruto de `agents` |
| `dados_raw` | `fila_vonix_raw` | PK `id`, UNIQUE `(data)` | `database_raw/raw_data.py` (`raw_vonix`) | HTML bruto de `/admin/queues` |
| `dados_raw` | `html_ipbox` | PK `id`, UNIQUE `(equipe, data)` | `database_raw/raw_data.py` (`raw_ipbox`) | HTML bruto de `listFila`, `editFila` e `listUsuario` |
| `dados_raw` | `json_ipbox` | PK `id`, UNIQUE `(equipe, data)` | `database_raw/raw_data.py` (`raw_ipbox`) | JSONB bruto de `getFilas`, `getTA1` e `getPA1` |
| `dados_discador` | `chamadas_cliente_callix` | PK `(id, data)` | `database_callix.py` | Métricas diárias de chamadas Callix (`UPSERT`) |
| `dados_discador` | `chamadas_agente_callix` | PK `(id, data, nome_agente)` | `database_callix.py` | Produtividade diária por operador Callix (remove `"sem agente"` quando há operadores reais) |
| `dados_discador` | `chamadas_cliente_ipbox` | PK `(id, data)` | `database_ipbox.py` | Métricas diárias de chamadas IPBox (`UPSERT`) |
| `dados_discador` | `chamadas_agente_ipbox` | PK `(id, data, nome_agente)` | `database_ipbox.py` | Produtividade diária por operador IPBox (`UPSERT`) |
| `dados_discador` | `chamadas_cliente_vonix` | PK `(id, data)` | `database_vonix.py` | Métricas diárias de chamadas automáticas Vonix (`UPSERT`) |
| `dados_discador` | `lic_vonix` | PK `(matricula, data)` | `database_vonix.py` | Operadores logados/licenciados por fila no Vonix (`UPSERT`) |
| `indicadores` | `desempenho_pipeline` | PK `data` | `database_desempenho.py` | Duração em segundos por pipeline (colunas adicionadas dinamicamente via `ALTER TABLE`) + `total` recalculado |

---

## 10. Braço 7 — Utilitários, Infraestrutura e Logging (`src/rivex/utils`)

### 10.1 Cliente HTTP (`requests_utils/requests.py`)
- **`HttpRequisitions`:** encapsula `requests.Session` com `timeout` configurável; roteia `payload` para `params` em requisições `GET` e para `data` nos demais métodos (`POST`, etc.) via `req_get` e `req_post`.

### 10.2 Parsing HTML (`beautiful_soup_utils/`)
- **`beautiful_soup_utils.py`:** funções puras compartilhadas entre IPBox e Vonix:
  - `parsear_html`: aceita `requests.Response` ou `str` e retorna `BeautifulSoup`.
  - `extrair_filas_html`: lê `#queues_menu` ou linhas `tr[id^=queue_]`.
  - `extrair_valor_input_html` e `extrair_opcao_selecionada_html`: leitura de campos de formulário por `id`.
  - `extrair_chamadas_automaticas_html`: localiza coluna da data na tabela `grid` e extrai `total`, `completadas`, `descartadas` e `abandonadas` do bloco automático.
  - `extrair_operadores_ativos_html`: lê tabela de agentes e filtra `Último Login == "Logado"`, deduplicando por `matricula`.
- **`login_parser.py`:** `get_token_login_vonix(login)` extrai o `authenticity_token` da página de login do Vonix.

### 10.3 Helpers Callix (`callix_utils/headers_payloads.py`)
- `headers_callix(token)` (headers `application/vnd.api+json` + `Bearer`), `payload_sub_accounts`, `payload_resumo_campanha` e `payload_performance_operadores`.

### 10.4 Datas e Cronometragem (`infra_utils/`)
- **`DateConfig` (`date_config.py`):** fornece `ontem()`, `data_selecionadas` (`dd/mm/YYYY`), `data_callix` (`YYYY-MM-DD`), `data_ipbox` (`YYYYMMDD`) e `data_ipbox_payload` (`de`/`ate`).
- **`CronometroPipelines` e `medir_tempo_execucao` (`execution_timer.py`):** mede duração de cada pipeline com `time.perf_counter`, mantendo registro mesmo quando ocorre exceção, e calcula `tempo_total`.

### 10.5 Sistema de Logging e Redação (`logging_config/`)
- **`logging_config.py`:**
  - Gera arquivos no padrão `<RIVEX_LOG_DIR>/<categoria>/<servico>/log_<categoria>_<servico>_<YYYY-MM-DD>_<HHMMSS>.log`.
  - Isola loggers (`propagate = False`) e espelha automaticamente qualquer evento `ERROR` para `pipeline/errors/`.
  - Classes especializadas: `LoggingConfig`, `ExtractLogger`, `TransformLogger`, `LoadLogger`, `PipelineLogger`, `SystemLogger`.
- **`redaction.py`:**
  - `SensitiveDataFilter`, `redact_text`, `redact_url` e `redact_value` mascaram automaticamente tokens, headers `Authorization`, senhas, cookies e credenciais em URIs com `***OCULTO***` antes de gravar qualquer log em disco.

---

## 11. Braço 8 — Testes, CI/CD e Documentação Auxiliar

### Suíte de Testes (`tests/`)
Executada via `.venv\Scripts\python.exe -m pytest -v`:
- `tests/test_desempenho_pipeline.py` (6 testes): cronômetro, normalização de nomes de colunas SQL, expansão dinâmica de colunas e upsert em `DatabaseDesempenhoPipeline`, integração com `main.py`.
- `tests/test_logging_config.py` (4 testes): formato de caminhos de log, redação recursiva de chaves sensíveis, redação de URLs/texto e isolamento + espelhamento de erros.
- `tests/test_pipeline_callix.py` (9 testes): `GerarUrlCallix`, `CallixCentralClient`, `CallixClienteCollector` (paginação e HTTP 401), `LimpezaCallix`, `PipelineCallix.executar` mockado e `DatabaseClientesCallix.consultar_view`.

### Integração Contínua (`.github/workflows/ci.yml`)
Acionada em `push` e `pull_request` nas branches `main` e `master`: instala `requirements-dev.txt` em Python `3.13` (`ubuntu-latest`) e executa `pytest -v`.

### Documentação Auxiliar (`docs/`)
- `docs/design/logging_architecture.md`: especificação do padrão de logs por camada/serviço.
- `docs/investigacao_vonix/relatorio_vonix.md` e `docs/relatorio_vonix_robustez.md`: levantamentos técnicos sobre o funcionamento e robustez da coleta no Vonix.

---

## 12. Guia Operacional e Extensão do Sistema

### Instalação Local

```bash
python -m venv .venv
.venv\Scripts\activate
pip install -r requirements-dev.txt
```

Configure o arquivo `.env` na raiz com base em `.env.example` (adicionando `URL_CALLIX` e `TOKEN_CALLIX` caso utilize a sincronização central do Callix).

### Comandos de Execução

```bash
# Executar uma pipeline específica (data padrão: ontem)
.venv\Scripts\python.exe main.py --pipeline callix
.venv\Scripts\python.exe main.py --pipeline ipbox
.venv\Scripts\python.exe main.py --pipeline vonix

# Executar todas as pipelines para uma data específica
.venv\Scripts\python.exe main.py --pipeline all --data 2026-11-29

# Executar suíte de testes
.venv\Scripts\python.exe -m pytest -v
```

### Como Adicionar um Novo Discador

1. **Extract:** crie `src/rivex/environments/discadores/<NovoDiscador>/` com o cliente HTTP (usando `HttpRequisitions`) e payloads.
2. **Transform:** crie `src/rivex/data_processing/<NovoDiscador>/limpeza_<novo>.py` retornando `ClienteRegistro` e `list[OperadorRegistro]`.
3. **Domain:** adicione o literal do novo discador em `ClienteRegistro.discador` e `OperadorRegistro.discador` (`src/rivex/domain/registros.py`).
4. **Load:** crie `src/rivex/database/database_<novo>/` com o catálogo de clientes (`clientes.clientes_<novo>`) e o repositório operacional herdando/compondo `DatabaseBase`.
5. **Pipeline:** implemente `Pipeline<Novo>` em `src/rivex/pipeline/pipeline_discador/` seguindo `PipelineProtocol` (`nome` e `executar(data) -> ResumoExecucao`).
6. **CLI e Telemetria:** registre a classe no dicionário `PIPELINES` em `main.py` — `CronometroPipelines` e `DatabaseDesempenhoPipeline` criarão automaticamente a nova coluna em `indicadores.desempenho_pipeline`.
7. **Logging e Testes:** adicione o serviço em `SERVICE_DIRECTORIES` (`logging_config.py`) e crie os testes correspondentes em `tests/`.
