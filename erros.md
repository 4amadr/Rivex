# Registro de Erros Atuais de Execução — Rivex

> **Data da execução CLI:** `2026-11-30` (data de referência `2026-11-29`, branch `main` @ `56b11a1`)  
> **Resultado geral:** todas as 3 pipelines (`callix`, `ipbox`, `vonix`) falharam com **`EXIT=1`** na camada **Load** (PostgreSQL).

---

## Resumo Executivo

| Pipeline | Comando | Duração | Status | Bloqueador Principal |
| :--- | :--- | :---: | :---: | :--- |
| **Callix** | `.venv\Scripts\python.exe main.py --pipeline callix` | `2.57s` | **FALHA (`EXIT=1`)** | `DependentObjectsStillExist` ao dropar coluna `tech` de `dados_discador.chamadas_cliente_callix` + 6 clientes com HTTP 401 + `TOKEN_CALLIX` ausente |
| **IPBox** | `.venv\Scripts\python.exe main.py --pipeline ipbox` | `8.46s` | **FALHA (`EXIT=1`)** | `DependentObjectsStillExist` ao dropar coluna `tech_cliente` de `dados_discador.chamadas_cliente_ipbox` |
| **Vonix** | `.venv\Scripts\python.exe main.py --pipeline vonix` | `28.14s` | **FALHA (`EXIT=1`)** | `UndefinedColumn: coluna "id" não existe` ao criar view `clientes.vw_clientes_vonix_ativos` |

---

## 1. Erros Críticos Observados na Execução CLI

### 1.1 Callix — Crash no Load por dependências de Views (`DependentObjectsStillExist`)
- **Severidade:** Crítica (impede 100% da carga de chamadas e operadores Callix)
- **Onde ocorre:** `src/rivex/database/database_callix/database_callix.py` (linha 70) → `src/rivex/database/config_database.py` (linha 108, `criar_tabelas`)
- **Log:** `logging_execution/load/callix/log_load_callix_2026-11-30_093354.log`
- **Erro exato:**
  ```text
  psycopg2.errors.DependentObjectsStillExist: ERRO: não é possível remover coluna tech de tabela dados_discador.chamadas_cliente_callix, porque outros objetos dependem dele
  DETAIL: visão resumo.vw_resumo_clientes depende de coluna tech de tabela dados_discador.chamadas_cliente_callix
  visão resumo.vw_indicadores_desempenho depende de visão resumo.vw_resumo_clientes
  visão resumo.vw_resumo_operadora depende de visão resumo.vw_resumo_clientes
  HINT: Use DROP ... CASCADE para remover os objetos dependentes também.
  ```
- **Causa raiz:** `DatabaseCallix.__init__` executa `ALTER TABLE dados_discador.chamadas_cliente_callix DROP COLUMN IF EXISTS tech;` em toda inicialização, mas as views do schema `resumo` (`vw_resumo_clientes`, `vw_indicadores_desempenho`, `vw_resumo_operadora`) ainda referenciam a coluna `tech`.
- **Impacto:** `0` registros persistidos em `dados_discador.chamadas_cliente_callix` e `dados_discador.chamadas_agente_callix`.

---

### 1.2 Callix — Falha de Autenticação (HTTP 401) em 6 de 65 Clientes Ativos
- **Severidade:** Alta (perda parcial de dados na extração)
- **Onde ocorre:** `src/rivex/environments/discadores/Callix/callix.py` (linha 73, `_get_json_com_retry_429`) → `src/rivex/pipeline/pipeline_discador/pipeline_callix.py` (linha 65)
- **Log:** `logging_execution/pipeline/errors/log_pipeline_errors_2026-11-30_093354.log`
- **Erro exato:** `src.rivex.domain.exceptions.ErroAutenticacao: Acesso negado (HTTP 401) em https://<cliente>.callix.com.br/api/v1/campaign_call_summaries: token inválido ou revogado.`
- **Clientes afetados (6/65):**
  1. `credstartcontech`
  2. `dclintermediacaocontech`
  3. `lcrcontech`
  4. `lpgconstrutoracontech`
  5. `mendescontech`
  6. `onasolucoescontech`
- **Causa raiz:** tokens cadastrados na tabela `clientes.clientes_callix` estão expirados, inválidos ou revogados nas instâncias desses clientes.

---

### 1.3 Callix — Aviso de Configuração: `TOKEN_CALLIX` Ausente no Ambiente
- **Severidade:** Média (sincronização central desabilitada)
- **Onde ocorre:** `src/rivex/pipeline/pipeline_discador/pipeline_callix.py` (linhas 34–40)
- **Log:** `logging_execution/pipeline/executions/log_pipeline_executions_2026-11-30_093354.log`
- **Mensagem:** `PIPELINE_WARN | pipeline=callix | TOKEN_CALLIX ausente no ambiente; sincronização central ignorada, usando contas do banco`
- **Impacto:** novas contas/subcontas e atualizações de status (`ativo`) ou `operadores_contratados` do ambiente central não são sincronizadas automaticamente.

---

### 1.4 IPBox — Crash no Load por dependências de Views (`DependentObjectsStillExist`)
- **Severidade:** Crítica (impede 100% da carga operacional IPBox)
- **Onde ocorre:** `src/rivex/database/database_ipbox/database_ipbox.py` (linha 48) → `src/rivex/database/config_database.py` (linha 108, `criar_tabelas`)
- **Log:** `logging_execution/load/ipbox/log_load_ipbox_2026-11-30_093407.log`
- **Erro exato:**
  ```text
  psycopg2.errors.DependentObjectsStillExist: ERRO: não é possível remover coluna tech_cliente de tabela dados_discador.chamadas_cliente_ipbox, porque outros objetos dependem dele
  DETAIL: visão resumo.vw_resumo_clientes depende de coluna tech_cliente de tabela dados_discador.chamadas_cliente_ipbox
  visão resumo.vw_indicadores_desempenho depende de visão resumo.vw_resumo_clientes
  visão resumo.vw_resumo_operadora depende de visão resumo.vw_resumo_clientes
  HINT: Use DROP ... CASCADE para remover os objetos dependentes também.
  ```
- **Causa raiz:** `DatabaseIpbox.__init__` executa `ALTER TABLE dados_discador.chamadas_cliente_ipbox DROP COLUMN IF EXISTS tech_cliente;`, bloqueado pelas mesmas views dependentes do schema `resumo`.
- **Impacto:** embora Extract e `dados_raw` (`html_ipbox` e `json_ipbox`) tenham concluído, `0` registros foram gravados em `dados_discador.chamadas_cliente_ipbox` e `dados_discador.chamadas_agente_ipbox`.

---

### 1.5 Vonix — Crash no Load por Schema Desatualizado (`UndefinedColumn`)
- **Severidade:** Crítica (impede 100% da carga operacional Vonix)
- **Onde ocorre:** `src/rivex/database/database_vonix/database_vonix_clientes.py` (linha 72, `self.cursor.execute(self.query_criar_view)`) → `src/rivex/pipeline/pipeline_discador/pipeline_vonix.py` (linha 132)
- **Log:** `logging_execution/load/vonix/log_load_vonix_2026-11-30_093418.log`
- **Erro exato:**
  ```text
  psycopg2.errors.UndefinedColumn: ERRO: coluna "id" não existe
  LINE 4:                 id,
                          ^
  ```
- **Causa raiz:** a tabela `clientes.clientes_vonix` já existe no banco com um schema antigo (sem coluna `id`). `CREATE TABLE IF NOT EXISTS` não altera tabelas existentes, e `DatabaseClientesVonix` não possui bloco de migração `ALTER TABLE` antes de executar `CREATE OR REPLACE VIEW clientes.vw_clientes_vonix_ativos SELECT id, equipe, nome_fila ...`.
- **Bloqueio secundário iminente:** após corrigir `clientes.clientes_vonix`, `DatabaseVonix.__init__` (`src/rivex/database/database_vonix/database_vonix.py`, linha 45) executará `ALTER TABLE dados_discador.chamadas_cliente_vonix DROP COLUMN IF EXISTS tech_cliente;`, sujeito ao mesmo erro `DependentObjectsStillExist` se `resumo.vw_resumo_clientes` depender dessa coluna.

---

## 2. Erros Invisíveis, Silenciosos e Fragilidades Identificadas no Código

Além das falhas que derrubaram a CLI, a auditoria identificou erros silenciosos que podem corromper dados ou mascarar falhas assim que os bloqueios de banco forem resolvidos:

| Camada | Sistema | Arquivo / Local | Problema |
| :--- | :--- | :--- | :--- |
| **Extract** | Callix | `environments/discadores/Callix/callix.py` (`_get_json_com_retry_429`, `_paginar_operadores`) | `Retry-After` em formato HTTP-date é ignorado (`isdigit()`); exaustão de `429` levanta `RuntimeError` genérico; truncamento ao atingir `max_paginas=100` não emite aviso. |
| **Extract** | IPBox | `environments/discadores/IPBox/colect_ipbox.py` + `pipeline_ipbox.py:82-86` | `.json()` chamado sem validar `status_code` nem `Content-Type` em `getFilas`/`getPA1`/`getTA1`. Quando `getTA1` falha, grava `{}` e o Load sobrescreve o banco com **métricas zeradas**. |
| **Extract** | Vonix | `environments/discadores/vonix/fluxo_coleta.py` + `payloads_vonix.py:3` | `ConfigVonix.autenticar()` marca `_autenticado = True` sem verificar se o login funcionou; `CredenciaisVonix()` é instanciado no import de `payloads_vonix.py` (pode ficar `None` antes do `load_dotenv()`); sem validação de `status_code` ou expiração de sessão. |
| **Transform** | Callix | `data_processing/Callix/limpeza_callix.py:86-97` | Operadores são agregados por `nome` em vez de `user_id` (homônimos ou `"Desconhecido"` são somados juntos). |
| **Transform** | IPBox | `data_processing/IPBox/limpeza_ipbox.py:102-109` | Vincula agente apenas a `times[0]` (ignora agentes presentes em múltiplas filas); `int(atendimentos)` quebra se vier string vazia ou decimal. |
| **Transform** | Vonix | `utils/beautiful_soup_utils/beautiful_soup_utils.py:92-122` + `limpeza_vonix.py:94` | Se o cabeçalho da tabela `grid` não bater com `"hoje"` / `dd/mm`, retorna tudo `0` silenciosamente; `op["fila"].split(",")` quebra nomes de fila com vírgula; `PipelineVonix.carregar()` tem assinatura incompatível com `gerar_silver()`. |
| **Load** | Callix / IPBox / Vonix | `database_callix.py:87-88`, `database_ipbox_clientes.py`, `database_vonix.py` | Migrações destrutivas (`DROP COLUMN`, `DELETE WHERE id IS NULL`) rodam em toda execução; `DatabaseClientesIpbox` também não tem migração `ALTER TABLE` caso a tabela exista sem `id`; `PipelineVonix` abre 3 conexões separadas ignorando `Settings.db`. |
| **Logging** | Geral | `utils/logging_config/redaction.py:33-35` | Regex `_AUTH_HEADER_RE` (`token\s+[A-Za-z0-9...]+`) corrompe a frase em português `"token inválido"` para `"token ***OCULTO***álido"` nos logs de erro 401. |
| **Testes** | IPBox / Vonix | `tests/` | Cobertura zero para **IPBox** e **Vonix** na suíte `pytest` (apenas Callix, Logging e Desempenho possuem testes). |
