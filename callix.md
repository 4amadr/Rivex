# Documentação Técnica do Discador — Callix

> **Data da análise e consulta real:** `2026-11-30` (amostras consultadas em `2026-11-29` e dia útil `2026-11-27`)  
> **Pipeline CLI:** `.venv\Scripts\python.exe main.py --pipeline callix [--data YYYY-MM-DD]`  
> **Ambiente Central:** `https://contechsystem.callix.com.br`  
> **Protocolo:** API REST v1 no padrão **JSON:API** (`application/vnd.api+json`) com autenticação **Bearer Token**

---

## 1. Visão Geral e Mapeamento de Ativos

O **Callix** opera em arquitetura multi-tenant: existe um **ambiente central** (`contechsystem.callix.com.br`) que lista as subcontas e **instâncias isoladas por cliente** (`https://<subdominio>.callix.com.br`), cada uma com seu próprio Bearer Token.

### Estado Observado no Banco (`clientes.vw_clientes_ativos`)
- **Total de clientes ativos com token:** `65`
- **Total de clientes ativos sem token:** `0`
- **`TOKEN_CALLIX` (ambiente central) no `.env`:** ausente (`False`) — a sincronização central é ignorada com aviso e a pipeline opera diretamente sobre o catálogo já salvo em `clientes.clientes_callix`.
- **Resultado da última execução CLI (`2026-11-29`):**
  - `59` clientes extraídos com sucesso em paralelo (`~2.57s`);
  - `6` clientes retornaram **HTTP 401** (`credstartcontech`, `dclintermediacaocontech`, `lcrcontech`, `lpgconstrutoracontech`, `mendescontech`, `onasolucoescontech`).

---

## 2. Arquivos Envolvidos no Rivex

| Camada | Arquivo | Responsabilidade |
| :--- | :--- | :--- |
| **Config** | `src/rivex/config/settings.py` | `CredenciaisCallix` (`URL_CALLIX` / `URL_CALLIX_GERAL`, `TOKEN_CALLIX`) |
| **Utils** | `src/rivex/utils/callix_utils/headers_payloads.py` | Headers JSON:API e geradores de query params |
| **Extract** | `src/rivex/environments/discadores/Callix/callix.py` | `GerarUrlCallix`, `_get_json_com_retry_429`, `CallixCentralClient`, `CallixClienteCollector` |
| **Transform** | `src/rivex/data_processing/Callix/limpeza_callix.py` | `LimpezaCallix` (contas centrais, chamadas, operadores e empacotamento Pydantic) |
| **Load (Catálogo)** | `src/rivex/database/database_callix/database_callix_clientes.py` | `DatabaseClientesCallix` (`clientes.clientes_callix` e `clientes.vw_clientes_ativos`) |
| **Load (Operacional)** | `src/rivex/database/database_callix/database_callix.py` | `DatabaseCallix` (`dados_discador.chamadas_cliente_callix` e `chamadas_agente_callix`) |
| **Pipeline** | `src/rivex/pipeline/pipeline_discador/pipeline_callix.py` | `PipelineCallix` (orquestração paralela com `ThreadPoolExecutor`) |
| **Testes** | `tests/test_pipeline_callix.py` | 9 testes unitários/mock cobrindo URL, coleta, limpeza, pipeline e view |

---

## 3. Arquitetura e Fluxo da Pipeline (`PipelineCallix`)

```mermaid
sequenceDiagram
    participant CLI as main.py
    participant P as PipelineCallix
    participant DB_C as DatabaseClientesCallix
    participant CENT as CallixCentralClient
    participant POOL as ThreadPoolExecutor (5 workers)
    participant API as CallixClienteCollector
    participant LIMP as LimpezaCallix
    participant DB as DatabaseCallix

    CLI->>P: executar(data=D-1)
    P->>DB_C: inicializar + migrar clientes.clientes_callix
    alt TOKEN_CALLIX presente
        P->>CENT: GET /api/v1/sub_accounts (paginado)
        CENT-->>P: contas_brutas
        P->>LIMP: limpar_contas_centrais()
        P->>DB_C: sincronizar_contas() (preserva id e token)
    else TOKEN_CALLIX ausente
        P->>P: log.aviso("sincronização central ignorada")
    end
    P->>DB_C: listar_ativos_sem_token() + consultar_view()
    DB_C-->>P: 65 clientes (id, cliente, url, token, operadores_contratados)
    P->>POOL: coletar_clientes_paralelo()
    loop Para cada cliente (max_workers=5)
        POOL->>API: GET /api/v1/campaign_call_summaries
        POOL->>API: GET /api/v1/user_performance_reports (paginado)
        API-->>POOL: {resumo, operadores}
    end
    P->>DB: inicializar + criar_tabelas/migrações
    loop Para cada resultado válido
        P->>LIMP: empacotar_cliente() -> ClienteRegistro + list[OperadorRegistro]
        P->>DB: db_callix() (UPSERT chamadas + operadores)
    end
```

---

## 4. Mapeamento de URLs, Autenticação e Payloads

### 4.1 Normalização de URLs (`GerarUrlCallix`)
- Recebe subdomínio (ex.: `afsilvacontech`, `afsilvacontech.callix.com.br`) ou URL completa (`https://afsilvacontech.callix.com.br/`).
- Se não iniciar com `http://` ou `https://`, normaliza para `https://<subdominio>.callix.com.br`.

### 4.2 Headers Padrão (`headers_callix`)
```http
Accept: application/vnd.api+json
Content-Type: application/vnd.api+json
Authorization: Bearer <TOKEN_CLIENTE_OU_CENTRAL>
```

### 4.3 Endpoints Utilizados

| # | Finalidade | Método & Endpoint | Query Parameters | Paginação |
| :---: | :--- | :--- | :--- | :--- |
| 1 | Listar subcontas (central) | `GET {URL_CALLIX}/api/v1/sub_accounts` | `page[limit]=2000`, `page[offset]={offset}` | Enquanto `links.next` existir e `lote` não vazio (`max_paginas=100`) |
| 2 | Resumo diário de campanhas | `GET {URL_CLIENTE}/api/v1/campaign_call_summaries` | `filter[date]={YYYY-MM-DD}T00:00:00.000Z,{YYYY-MM-DD}T23:59:59.999Z`, `page[limit]=2000` | Requisição única (não paginada) |
| 3 | Performance de operadores | `GET {URL_CLIENTE}/api/v1/user_performance_reports` | `filter[date]={YYYY-MM-DD}T00:00:00.000Z,{YYYY-MM-DD}T23:59:59.999Z`, `include=user`, `page[limit]=2000`, `page[offset]={offset}` | Enquanto `links.next` existir e `lote` não vazio (`max_paginas=100`) |

---

## 5. Resultado das Consultas Reais às Requisições

Consultas executadas diretamente contra a instância ativa `https://afsilvacontech.callix.com.br` (`timeout=30s`).

### 5.1 `GET /api/v1/campaign_call_summaries`
- **URL efetiva:** `https://afsilvacontech.callix.com.br/api/v1/campaign_call_summaries?filter%5Bdate%5D=2026-11-29T00%3A00%3A00.000Z%2C2026-11-29T23%3A59%3A59.999Z&page%5Blimit%5D=2000`
- **Status:** `200 OK`
- **Content-Type:** `application/json; charset=utf-8`
- **Headers de Rate Limit observados:**
  - `x-ratelimit-limit`: `1`
  - `x-ratelimit-remaining`: `9`
  - `x-ratelimit-reset`: `Mon Nov 30 2026 16:37:39 GMT+0000 (Coordinated Universal Time)`
  - `retry-after`: `60`
- **Chaves de topo:** `["data"]` (`links` e `meta` ausentes nesse endpoint)
- **Schema de cada item em `data[]`** (`type: "campaign_call_summaries"`, `keys: ["id", "type", "attributes"]`):

| Atributo (`attributes.*`) | Tipo | Utilizado no Rivex? |
| :--- | :---: | :--- |
| `outgoing_count` | `int` | **Sim** → `chamadas` |
| `outgoing_completed_count` | `int` | **Sim** → `aceitas` |
| `outgoing_missed_count` | `int` | **Sim** → base de cálculo para `recusadas` |
| `outgoing_missed_agents_count` | `int` | **Sim** → `abandonadas` (e subtraído de `outgoing_missed_count`) |
| `outgoing_missed_amd_count` | `int` | Não (disponível para análises futuras de AMD/secretária eletrônica) |
| `outgoing_missed_number_does_not_exist_count` | `int` | Não |
| `outgoing_missed_no_answer_count` | `int` | Não |
| `outgoing_missed_abandonment_contact_count` | `int` | Não |
| `outgoing_missed_incorrect_ivr_option_count` | `int` | Não |
| `outgoing_missed_another_count` | `int` | Não |
| `outgoing_ratio` | `int` | Não |
| `date` | `str` | Não |

### 5.2 `GET /api/v1/user_performance_reports`
- **URL efetiva (dia útil `2026-11-27`):** `https://afsilvacontech.callix.com.br/api/v1/user_performance_reports?filter%5Bdate%5D=2026-11-27T00%3A00%3A00.000Z%2C2026-11-27T23%3A59%3A59.999Z&include=user&page%5Blimit%5D=2000&page%5Boffset%5D=0`
- **Status:** `200 OK`
- **Content-Type:** `application/json; charset=utf-8`
- **Chaves de topo:** `["meta", "links", "data", "included"]` (`included` só aparece quando `data` não está vazio; no domingo `2026-11-29` retornou `meta: {"count": 0}` e `data: []`; na sexta `2026-11-27` retornou `data: 3` e `included: 3`).
- **Schema de `data[].attributes`:**
  - Contadores de chamadas: `campaign_calls` (`int`, **usado**), `answered_count` (`int`, **fallback**), `manual_calls` (`int`), `inbound_calls` (`int`), `droped_session_count` (`int`), `reject_count` (`int`), `total` (`int`).
  - Tempos (segundos): `available_time`, `in_call_time`, `manual_call_time`, `transfer_time`, `after_call_time`, `in_break_time`, `preview_time`, `internal_call_time`, `manual_call_time_in_seconds`, `inbound_call_time_in_seconds`, `campaign_call_time_in_seconds`, `average_service_time`, `idle_time` (todos `int`), `break_times` (`list`).
  - Metadados: `date` (`str`), `first_available` (`str`), `last_offline` (`str`).
- **Relacionamento (`data[].relationships`):** `user.data.id` aponta para `included[]` com `type == "users"`.
- **Schema de `included[].attributes` (`type: "users"`):** `name`, `login`, `email`, `is_blocked`.

---

## 6. Transformação e Regras de Negócio (`LimpezaCallix`)

1. **Normalização de equipe:** remove o sufixo `"contech"` ao montar `ClienteRegistro.cliente` (`equipe.removesuffix("contech").strip()`).
2. **Consolidação de chamadas (`limpar_chamadas`):** soma todos os itens de `resumo["data"]`:
   - `chamadas = sum(outgoing_count)`
   - `aceitas = sum(outgoing_completed_count)`
   - `abandonadas = sum(outgoing_missed_agents_count)`
   - `recusadas = max(0, sum(outgoing_missed_count) - abandonadas)`
3. **Consolidação de operadores (`limpar_operadores`):**
   - Constrói `mapa_usuarios[user_id] = name` a partir de `included` (`type == "users"`).
   - Usa `campaign_calls` (para manter paridade com `campaign_call_summaries`), com fallback para `answered_count`.
   - Soma `atendidas` agrupando por `nome` (`totais_por_operador[nome]`).
   - Se a lista final for vazia, gera 1 registro placeholder: `OperadorRegistro(..., nome_operador="sem agente", chamada_aceita=0)`.
4. **Valores fixos/default no empacotamento:**
   - `agressividade = 0.0` (a API v1 atual não coleta agressividade);
   - `rota_cliente = None`;
   - `lucro_empresa = Decimal("0.00")`;
   - `operadores_contratados`: vem do banco (`clientes.vw_clientes_ativos`), originalmente preenchido via `max_simultaneous_web_access` de `/api/v1/sub_accounts`;
   - `tech`: `LimpezaCallix` envia `0`, mas o validador de `ClienteRegistro`/`OperadorRegistro` sobrescreve `tech = id` quando `discador == "Callix"`.

---

## 7. Persistência no PostgreSQL

### 7.1 Catálogo (`clientes.clientes_callix` e `clientes.vw_clientes_ativos`)
- **Chave primária:** `id INTEGER GENERATED ALWAYS AS IDENTITY (100000..999999)`
- **Chave única:** `equipe TEXT NOT NULL UNIQUE`
- **Colunas:** `id`, `equipe`, `url`, `token`, `ativo`, `operadores_contratados`, `atualizado_em`.
- **View `clientes.vw_clientes_ativos`:** filtra `ativo = TRUE AND token IS NOT NULL AND BTRIM(token) <> ''`.
- **Sincronização (`sincronizar_contas`):** `ON CONFLICT (equipe) DO UPDATE` atualiza `url`, `ativo`, `operadores_contratados` preservando `id` e `token`; marca como `ativo = FALSE` equipes que sumiram da listagem central.

### 7.2 Operacional (`dados_discador`)
- **`dados_discador.chamadas_cliente_callix`:** PK `(id, data)`. Colunas: `id, equipe, data, chamadas, completas, recusadas, abandonadas, agressividade, operadores_contratados, valor_cliente, rota_cliente`. Upsert por `(id, data)`.
- **`dados_discador.chamadas_agente_callix`:** PK `(id, data, nome_agente)`. Colunas: `id, equipe, data, nome_agente, chamadas_agente`.
  - Regra especial em `DatabaseCallix.db_callix`: se houver operador real (`nome_operador != "sem agente"`), executa `DELETE ... WHERE id = %s AND data = %s AND nome_agente = 'sem agente'` antes do `executemany` de upsert.
- **Camada `dados_raw`:** o Callix **não** persiste em `dados_raw` (diferente de IPBox e Vonix).

---

## 8. Resiliência, Erros Atuais e Pontos de Atenção para Análises Futuras

1. **Bloqueio crítico atual no Load (`DependentObjectsStillExist`):** `DatabaseCallix.__init__` tenta executar `ALTER TABLE dados_discador.chamadas_cliente_callix DROP COLUMN IF EXISTS tech;`, mas as views `resumo.vw_resumo_clientes`, `resumo.vw_indicadores_desempenho` e `resumo.vw_resumo_operadora` dependem dessa coluna.
2. **Tokens inválidos em produção (HTTP 401):** 6 clientes ativos (`credstartcontech`, `dclintermediacaocontech`, `lcrcontech`, `lpgconstrutoracontech`, `mendescontech`, `onasolucoescontech`) falham na extração e precisam de rotação de token ou inativação em `clientes.clientes_callix`.
3. **Rate Limit (`HTTP 429`):** `_get_json_com_retry_429` faz `time.sleep` (padrão `60s`, até `5` tentativas). Como a API retorna `x-ratelimit-limit: 1` e `retry-after: 60`, aumentar `max_workers` além de `5` por instância pode disparar 429; além disso, `Retry-After` no formato HTTP-date não é parseado (usa `isdigit()`).
4. **Agregação de operadores por nome:** operadores homônimos (ou dois registros sem match em `included`, ambos `"Desconhecido"`) têm suas chamadas somadas em `limpar_operadores`.
5. **Divergência de nomenclatura de `equipe`:** `clientes.clientes_callix` mantém o sufixo `contech` (ex.: `afsilvacontech`), enquanto `chamadas_cliente_callix` remove `contech` (`afsilva`).
6. **Dados ricos ainda não explorados na API:** `campaign_call_summaries` já devolve quebra detalhada de não atendidas (`amd`, `number_does_not_exist`, `no_answer`, `abandonment_contact`, `incorrect_ivr_option`), e `user_performance_reports` devolve tempos de pausa, ociosidade, TMA (`average_service_time`) e horário de login/logoff (`first_available`/`last_offline`).
