# Documentação Técnica do Discador — Vonix

> **Data da análise e consulta real:** `2026-11-30` (amostras consultadas em `2026-11-29` e semana `24/11`–`30/11`)  
> **Pipeline CLI:** `.venv\Scripts\python.exe main.py --pipeline vonix [--data YYYY-MM-DD]`  
> **URL Base Ativa:** `http://contech6.vonixcc.com.br`  
> **Protocolo:** Sessão web autenticada (Ruby on Rails / CSRF `authenticity_token`) + **Scraping HTML** (`BeautifulSoup`)

---

## 1. Visão Geral e Mapeamento de Ativos

O **Vonix** não utiliza API JSON no Rivex: toda a extração ocorre por **navegação HTTP autenticada** no painel administrativo (`contech6.vonixcc.com.br`, HTTP porta 80) mantendo cookie de sessão e token CSRF (`authenticity_token`), seguida de parsing HTML das tabelas e formulários.

### Estado Observado na Consulta Real (`2026-11-30`)
- **Total de filas em `/admin/queues`:** `84`
- **Filas disponíveis após filtro (`filtrar_filas_disponiveis`):** `16` (exclui IDs/nomes começando com `zz` — ex. `ZzDisponivel`, `ZzInativado` — ou contendo `"manual"`)
- **Exemplo de fila ativa (`realpromotora`):**
  - `nome_fila`: `"03 REAL PROMOTORA 01"`
  - `agressividade`: `4.0`
  - `rota`: `"Venditore"`
  - `operadores_ativos` (logados no momento da consulta): `4`
  - `chamadas_automaticas` (`2026-11-29`, domingo): `0`; na sexta (`27/11`) havia `28.440` chamadas automáticas totais na mesma tabela.
- **Tempo de execução CLI (Extract + Raw + Transform até erro no Load):** `28.14s`

---

## 2. Arquivos Envolvidos no Rivex

| Camada | Arquivo | Responsabilidade |
| :--- | :--- | :--- |
| **Config** | `src/rivex/config/settings.py` | `CredenciaisVonix` (`LOGIN_VONIX`, `SENHA_VONIX`) |
| **Extract (Payloads)** | `src/rivex/environments/discadores/vonix/payloads_vonix.py` | Headers `User-Agent` e `payload_de_login` |
| **Extract (Cliente)** | `src/rivex/environments/discadores/vonix/fluxo_coleta.py` | `GerarUrlVonix`, `ConfigVonix`, `GetDadosVonix` |
| **Utils (Parsing)** | `src/rivex/utils/beautiful_soup_utils/login_parser.py` | `get_token_login_vonix` (extrai `authenticity_token`) |
| **Utils (Parsing)** | `src/rivex/utils/beautiful_soup_utils/beautiful_soup_utils.py` | Parsers de filas, inputs, selects, tabela de chamadas automáticas e operadores logados |
| **Transform** | `src/rivex/data_processing/Vonix/limpeza_vonix.py` | `LimpezaVonix` (filtros de fila, extração de métricas e geração do dict silver) |
| **Load (Raw)** | `src/rivex/database/database_raw/raw_data.py` (`raw_vonix`) | `dados_raw.fila_vonix_raw`, `dados_cliente_vonix`, `dados_operador_vonix` |
| **Load (Catálogo)** | `src/rivex/database/database_vonix/database_vonix_clientes.py` | `DatabaseClientesVonix` (`clientes.clientes_vonix` e `vw_clientes_vonix_ativos`) |
| **Load (Operacional)** | `src/rivex/database/database_vonix/database_vonix.py` | `DatabaseVonix` (`dados_discador.chamadas_cliente_vonix` e `dados_discador.lic_vonix`) |
| **Pipeline** | `src/rivex/pipeline/pipeline_discador/pipeline_vonix.py` | `PipelineVonix` |
| **Docs Auxiliares** | `docs/investigacao_vonix/relatorio_vonix.md` e `docs/relatorio_vonix_robustez.md` | Investigações anteriores sobre o portal Vonix |
| **Testes** | *(ausente)* | Não há arquivos de teste para Vonix em `tests/` atualmente |

---

## 3. Arquitetura e Fluxo da Pipeline (`PipelineVonix`)

```mermaid
sequenceDiagram
    participant CLI as main.py
    participant P as PipelineVonix
    participant CFG as ConfigVonix
    participant GD as GetDadosVonix
    participant RAW as raw_vonix
    participant LIMP as LimpezaVonix
    participant DBC as DatabaseClientesVonix
    participant DB as DatabaseVonix

    CLI->>P: executar(data=D-1, persistir_raw=True)
    P->>CFG: GET /login/signin -> extrai CSRF -> POST /login/signin
    P->>CFG: GET /admin/queues -> filas_raw (84 filas)
    P->>LIMP: filtrar_filas_disponiveis() -> 16 equipes
    P->>RAW: UPSERT dados_raw.fila_vonix_raw
    loop Para cada equipe (16x)
        P->>GD: GET /admin/agents/{equipe}
        P->>GD: GET /admin/queue_edit/{equipe}
        P->>GD: POST /login/set_show_queue (queue_id[]=equipe -> /overview/calls)
        P->>RAW: UPSERT dados_cliente_vonix + dados_operador_vonix
    end
    P->>LIMP: gerar_silver() (para todas as 16 equipes)
    P->>DBC: garantir_id_cliente(equipe, nome_fila) (16x)
    P->>DB: montar ClienteRegistro + operadores -> db_vonix() (16x)
```

---

## 4. Mapeamento de URLs, Autenticação e Payloads

### 4.1 Autenticação (CSRF + Cookie de Sessão)
1. `GET {URL_BASE_VONIX6}/login/signin` → extrai `<input name="authenticity_token" value="...">` via `get_token_login_vonix`.
2. `POST {URL_BASE_VONIX6}/login/signin` com payload:
   ```json
   {
     "authenticity_token": "<CSRF_TOKEN>",
     "return_to": "",
     "username": "<LOGIN_VONIX>",
     "password": "<SENHA_VONIX>",
     "commit": "Entrar"
   }
   ```
3. `timeout` configurado em `HttpRequisitions`: **`60s`**.

### 4.2 Catálogo Completo de Endpoints

| # | Método & Endpoint | Payload / Headers Especiais | Tamanho Médio HTML | Finalidade |
| :---: | :--- | :--- | :---: | :--- |
| 1 | `GET /login/signin` | `User-Agent` | — | Obter cookie inicial e `authenticity_token` |
| 2 | `POST /login/signin` | Form login + CSRF | — | Autenticar sessão |
| 3 | `GET /admin/queues` | Sessão autenticada | `~150 KB` | Listar todas as filas e renovar CSRF |
| 4 | `GET /admin/agents/{equipe}` | Sessão autenticada | `~187 KB` | Listar operadores da fila e status de login |
| 5 | `GET /admin/queue_edit/{equipe}` | Sessão autenticada | `~45 KB` | Extrair `queue_name`, `dialer_dial_speed` e `queue_lcr_profile_id` |
| 6 | `POST /login/set_show_queue` | `Content-Type: application/x-www-form-urlencoded`, `Referer: .../overview/calls`, `Origin: {url_base}`, body `[("authenticity_token", csrf), ("return_to", "/overview/calls"), ("queue_id[]", equipe)]` | `~47 KB` | Filtrar sessão para a fila e receber HTML redirecionado de `/overview/calls` |

---

## 5. Resultado das Consultas Reais às Requisições

Todas as 4 requisições da fila `realpromotora` retornaram **`200 OK`** com `Content-Type: text/html; charset=utf-8`.

### 5.1 `/admin/queues`
- Contém `<ul id="queues_menu">` com inputs `name="queue_id[]"` (fallback para `<tr id="queue_*">`).
- Retornou **84 filas** totais, reduzidas a **16 filas disponíveis** após remover `zz*` e `*manual*`.

### 5.2 `/admin/queue_edit/{equipe}`
- `input#queue_name` (`value`) → `"03 REAL PROMOTORA 01"`
- `input#dialer_dial_speed` (`value`) → `"4.0"` (agressividade)
- `select#queue_lcr_profile_id` (`option[selected]`) → `"Venditore"` (rota de saída)

### 5.3 `/overview/calls` (via `POST /login/set_show_queue`)
A tabela `table.grid` traz uma janela móvel dos **últimos 7 dias** (`Hoje` + 6 dias anteriores) dividida em dois blocos:
1. **`Parametros de Qualidade - Discadas`** (chamadas manuais — **descartado** pelo Rivex)
2. **`Parametros de Qualidade - Automáticas`** (**extraído** pelo Rivex)

Estrutura real observada nas linhas da tabela (`2026-11-30`):
```text
Cabeçalho: ['', 'Hoje', '29/11 (dom)', '28/11 (sab)', '27/11 (sex)', '26/11 (qui)', '25/11 (qua)', '24/11 (ter)']
Bloco 1:   ['Parametros de Qualidade - Discadas']
           ['Total', '0', '0', '0', '5', ...]
           ['Completadas', '0.00% 0', ...]
           ['Descartadas', '0.00% 0', ...]
           ['Espera Média - Completadas', '0s', ...]
           ['Espera Média - Descartadas', '0s', ...]
           ['Atendimento Médio', '0s', ...]
Bloco 2:   ['Parametros de Qualidade - Automáticas']
           ['Total', '5603', '0', '0', '28440', '18334', '18826', '27084']
           ['Completadas', '<pct>% <qtd>', ...]
           ['Descartadas', '<pct>% <qtd>', ...]
           ['Abandonadas', '<pct>% <qtd>', ...]
```

### 5.4 `/admin/agents/{equipe}`
- Cabeçalhos reais da `table.grid`: `['', 'Nome', 'Matricula', 'Último Login', 'Filas', '']`.
- O parser lê índices fixos (`td[1]=Nome`, `td[2]=Matricula`, `td[3]=Último Login`, `td[4]=Filas`) e mantém apenas linhas com `Último Login == "Logado"`, deduplicadas por `matricula`.

---

## 6. Transformação e Regras de Negócio (`LimpezaVonix`)

1. **Mapeamento de chamadas automáticas (`extrair_chamadas_automaticas_html`):**
   - Localiza a coluna onde `titulo.startswith(data_ref.strftime("%d/%m"))` (ou coluna `1` quando `data_ref == date.today()`).
   - Extrai o último token numérico de células como `"5.50% 952"` → `952`.
   - Mapeia: `total` → `totais`, `completadas` → `aceitas`, `descartadas` → `recusadas`, `abandonadas` → `abandonadas`.
2. **Operadores ativos (`extrair_operadores_ativos`):**
   - Filtra os agentes logados cuja lista de filas (`op["fila"].split(",")`) contém `nome_fila` (case-insensitive).
   - **Atenção:** diferente de Callix e IPBox, o Vonix **não** coleta `chamada_aceita` por operador; coleta o **snapshot de operadores logados** (licenças ativas) para `dados_discador.lic_vonix`, e usa `len(operadores)` como `operadores_contratados` em `ClienteRegistro`.
3. **Montagem final:** `gerar_silver_cliente` retorna um `dict` (não um `ClienteRegistro`), e `PipelineVonix.executar` converte para `ClienteRegistro` + `list[dict]` antes de enviar ao banco.

---

## 7. Persistência no PostgreSQL

| Schema.Tabela | Chave Primária / Única | Operação | Observações |
| :--- | :--- | :--- | :--- |
| `dados_raw.fila_vonix_raw` | PK `id`, UNIQUE `(data)` | `UPSERT` | HTML completo de `/admin/queues` |
| `dados_raw.dados_cliente_vonix` | PK `id`, UNIQUE `(equipe, data)` | `UPSERT` | HTML completo de `queue_edit` e `calls` |
| `dados_raw.dados_operador_vonix` | PK `id`, UNIQUE `(equipe, data)` | `UPSERT` | HTML completo de `agents` |
| `clientes.clientes_vonix` | PK `id` (IDENTITY 100000–999999), UNIQUE `equipe` | `INSERT ... ON CONFLICT DO NOTHING` | Garante ID imutável de 6 dígitos (`garantir_id_cliente`) |
| `clientes.vw_clientes_vonix_ativos` | View | `CREATE OR REPLACE VIEW` | `SELECT id, equipe, nome_fila WHERE ativo = TRUE` |
| `dados_discador.chamadas_cliente_vonix` | PK `(id, data)` | `UPSERT` | `id, equipe, data, chamadas, completas, recusadas, abandonadas, agressividade, rota_cliente` (não grava `operadores_contratados`) |
| `dados_discador.lic_vonix` | PK `(matricula, data)` | `UPSERT` | `matricula, id, nome_operador, fila, data` |

---

## 8. Erros Atuais e Pontos de Atenção para Análises Futuras

1. **Bloqueio crítico atual no Load (`UndefinedColumn`):** `clientes.clientes_vonix` já existe no banco sem a coluna `id`, e `DatabaseClientesVonix.__init__` falha ao executar `CREATE OR REPLACE VIEW clientes.vw_clientes_vonix_ativos` por falta de migração `ALTER TABLE`.
2. **Bloqueio secundário iminente:** `DatabaseVonix.__init__` contém `ALTER TABLE dados_discador.chamadas_cliente_vonix DROP COLUMN IF EXISTS tech_cliente;`, sujeito ao mesmo erro `DependentObjectsStillExist` das views do schema `resumo`.
3. **Janela histórica limitada a 7 dias:** `/overview/calls` exibe apenas `Hoje` + 6 dias anteriores. Consultas via `--data` mais antigas que 6 dias não encontrarão a coluna e retornarão **tudo zerado silenciosamente**.
4. **Sem validação de login/sessão:** `ConfigVonix.autenticar()` define `_autenticado = True` sem checar se o login foi aceito; `CredenciaisVonix()` é instanciado no import de `payloads_vonix.py` (risco de `None` se importado antes de `load_dotenv()`).
5. **Múltiplas conexões ao banco:** `PipelineVonix.executar` abre 3 conexões independentes (`raw_vonix`, `DatabaseClientesVonix`, `DatabaseVonix`) ignorando `Settings.db`.
6. **Divergência de data padrão:** `PipelineVonix.executar()` usa `date.today()` como fallback, enquanto `main.py`, Callix e IPBox usam `DateConfig.ontem()`.
7. **Semântica de `operadores_ativos`:** como `/admin/agents` mostra quem está `"Logado"` no instante da execução, executar a pipeline de madrugada ou domingo tende a registrar `0` operadores ativos mesmo para um dia útil anterior (`--data`).
8. **Cobertura de testes zerada:** não existem testes automatizados em `tests/` para o Vonix.
