# Documentação Técnica do Discador — IPBox

> **Data da análise e consulta real:** `2026-11-30` (amostras consultadas em `2026-11-29` e dia útil `2026-11-27`)  
> **Pipeline CLI:** `.venv\Scripts\python.exe main.py --pipeline ipbox [--data YYYY-MM-DD]`  
> **URL Base Ativa:** `https://contech1.ipboxcloud.com.br:8624`  
> **Protocolo Híbrido:** Sessão web autenticada PHP (HTML + `BeautifulSoup`) **+** API REST JSON (`/ipbox/api/*` via `Authorization` token)

---

## 1. Visão Geral e Mapeamento de Ativos

O **IPBox** combina **duas superfícies de integração** no mesmo host (`contech1.ipboxcloud.com.br:8624`):
1. **Painel Web PHP (`/contech/*.php`):** usado para descobrir filas ativas (`listFila.php`), mapear a operação vinculada, agressividade (`overdial`), rota de saída (`canal_dialer`) e operadores contratados (`editFila.php` e `listUsuario.php`).
2. **API JSON (`/ipbox/api/*`):** usada para extrair a lista oficial de filas (`getFilas`), métricas consolidadas de chamadas por operação (`getTA1`) e produtividade diária de todos os agentes (`getPA1`).

### Estado Observado na Consulta Real (`2026-11-30`)
- **Filas brutas em `listFila.php`:** `23`
- **Filas ativas após filtro (`filtrar_filas_ativas`):** `20` (descarta nomes contendo `"teste"` ou iguais a `"disponivel"`)
- **Exemplo de fila ativa:** `id_fila="47"`, `nome_fila="1063#01 - Thiago_236 1"`, `operacao="1063#01 - Thiago_236"`, `agressividade=6.0`, `rota="SIP/venditore/"`, `operadores_html=2`
- **Tempo de execução CLI (Extract + Raw até erro no Load):** `8.46s`

---

## 2. Arquivos Envolvidos no Rivex

| Camada | Arquivo | Responsabilidade |
| :--- | :--- | :--- |
| **Extract (Payloads)** | `src/rivex/environments/discadores/IPBox/payloads_ipbox.py` | Payloads de login, listagens PHP, headers web/API e filtros de período |
| **Extract (Cliente)** | `src/rivex/environments/discadores/IPBox/colect_ipbox.py` | `UrlIpbox`, `IpboxAuthClient`, `ColetaHtmlIpbox`, `ColetaApiIpbox` |
| **Transform** | `src/rivex/data_processing/IPBox/limpeza_ipbox.py` | `LimpezaIpbox`, `limpar_nome_cliente`, `normalizar_nome_comparacao` |
| **Load (Raw)** | `src/rivex/database/database_raw/raw_data.py` (`raw_ipbox`) | Persistência em `dados_raw.html_ipbox` e `dados_raw.json_ipbox` |
| **Load (Catálogo)** | `src/rivex/database/database_ipbox/database_ipbox_clientes.py` | `DatabaseClientesIpbox` (`clientes.clientes_ipbox` e `vw_clientes_ipbox_ativos`) |
| **Load (Operacional)** | `src/rivex/database/database_ipbox/database_ipbox.py` | `DatabaseIpbox` (`dados_discador.chamadas_cliente_ipbox` e `chamadas_agente_ipbox`) |
| **Pipeline** | `src/rivex/pipeline/pipeline_discador/pipeline_ipbox.py` | `PipelineIpbox` (orquestração sequencial Extract → Raw → Transform → Load) |
| **Testes** | *(ausente)* | Não há arquivos de teste para IPBox em `tests/` atualmente |

---

## 3. Arquitetura e Fluxo da Pipeline (`PipelineIpbox`)

```mermaid
sequenceDiagram
    participant CLI as main.py
    participant P as PipelineIpbox
    participant AUTH as IpboxAuthClient
    participant HTML as ColetaHtmlIpbox
    participant API as ColetaApiIpbox
    participant RAW as raw_ipbox
    participant LIMP as LimpezaIpbox
    participant DB as DatabaseClientesIpbox & DatabaseIpbox

    CLI->>P: executar(data=D-1, persistir_raw=True)
    P->>AUTH: POST /contech/autenticacao.php (login/senha)
    P->>AUTH: GET /contech/listFila.php?tipo=A&selectActive=Y
    AUTH-->>P: list_fila_html + filas_brutas (23)
    P->>LIMP: filtrar_filas_ativas() -> 20 filas
    P->>HTML: GET /contech/listUsuario.php (1x) + GET /contech/editFila.php (20x)
    P->>API: POST /ipbox/api/getFilas (1x)
    P->>API: POST /ipbox/api/getPA1 (1x período D-1)
    loop Para cada fila ativa (20x)
        P->>LIMP: extrair_operacao_html(edit_fila_html)
        P->>API: POST /ipbox/api/getTA1 (operacao + período D-1)
    end
    P->>RAW: UPSERT dados_raw.html_ipbox + dados_raw.json_ipbox
    P->>DB: garantir_id_cliente() + empacotar_cliente() + extrair_agentes_json() + db_ipbox()
```

---

## 4. Mapeamento de URLs, Autenticação e Payloads

### 4.1 Autenticação Web (Cookie de Sessão PHP)
- **Endpoint:** `POST {URL_IPBOX}/contech/autenticacao.php`
- **Payload form-urlencoded (`payload_login_ipbox`):**
  ```json
  { "doLogin": "1", "login": "<IPBOX_LOGIN>", "senha": "<IPBOX_PASSWORD>", "Login": "Entrar" }
  ```
- **Validação de login:** verifica se `"autenticacao.php"` está na URL final **e** `"dologin"` está no corpo; caso contrário considera autenticado. Nas requisições HTML seguintes (`req_html`), redirecionamento para `autenticacao.php` dispara `ErroAutenticacao`.

### 4.2 Autenticação API REST
- **Headers (`headers_api_ipbox`):**
  ```http
  Authorization: <IPBOX_TOKEN>
  Content-Type: application/x-www-form-urlencoded
  ```
  *(Nota: o token é enviado diretamente no header `Authorization`, sem prefixo `Bearer`.)*

### 4.3 Catálogo Completo de Endpoints

| # | Camada | Método & Endpoint | Parâmetros / Payload | Frequência por Execução |
| :---: | :--- | :--- | :--- | :--- |
| 1 | Web | `POST /contech/autenticacao.php` | `doLogin=1`, `login`, `senha`, `Login=Entrar` | 1x |
| 2 | Web | `GET /contech/listFila.php` | `tipo=A`, `selectActive=Y` | 1x |
| 3 | Web | `GET /contech/listUsuario.php` | `selectActive=Y` | 1x |
| 4 | Web | `GET /contech/editFila.php` | `act=alter`, `obj_fila_id={id_fila}` | 1x por fila ativa (`20x`) |
| 5 | API | `POST /ipbox/api/getFilas` | `{}` | 1x |
| 6 | API | `POST /ipbox/api/getPA1` | `de={YYYYMMDD}000000`, `ate={YYYYMMDD}235959` | 1x |
| 7 | API | `POST /ipbox/api/getTA1` | `de={YYYYMMDD}000000`, `ate={YYYYMMDD}235959`, `operacao={operacao}` | 1x por fila ativa (`20x`) |

---

## 5. Resultado das Consultas Reais às Requisições

### 5.1 HTML: `listFila.php` e `editFila.php`
- **`listFila.php`:** linhas `tr.linha1` e `tr.linha2`; nome da fila no primeiro `td[nowrap=""]` e ID extraído do query param `obj_fila_id` do primeiro `<a href=...>`.
- **`editFila.php` (`~109 KB` por fila):**
  - **Operação:** `select[name="obj_fila_cc_operacao_id"] > option[selected]` → ex.: `"1063#01 - Thiago_236"`
  - **Agressividade:** `select#obj_fila_valor_overdial > option[selected]` → ex.: `"6.0"`
  - **Rota:** `select#obj_fila_canal_dialer > option[selected]` → ex.: `"SIP/venditore/"`
  - **Operadores contratados:** container `#gridUsuarios` (ou `#intGridUsuarios`) → `table.grid` → `tr.linha1/linha2` onde `td[1].text.lower() == "agente"` (nome em `td[0]`, deduplicado com `dict.fromkeys`).

### 5.2 API: `POST /ipbox/api/getFilas`
- **Status:** `200 OK` | **Content-Type:** `application/vnd.api+json`
- **Estrutura observada:** `{"status": ..., "data": {"filas": [...]}}`
- **Uso atual:** persistido apenas em `dados_raw.json_ipbox` (não consumido pela camada Transform).

### 5.3 API: `POST /ipbox/api/getTA1` (Chamadas por Operação)
- **Status:** `200 OK` | **Content-Type:** `application/vnd.api+json`
- **Chaves de topo:** `["data"]` → `data` possui `["resultado", "codigo_sip"]`
- **Chaves de `data.resultado` observadas:**
  - Dia sem movimento (`2026-11-29`, domingo): apenas `["total"]` (`{"qtd": 0, "percentual": 100}`).
  - Dia útil (`2026-11-27`, sexta): `["CONGESTIONADO", "DESCONHECIDO", "SEM_RESPOSTA", "OCUPADO", "ATENDIDO", "total"]`.
  - Cada chave tem formato `{"qtd": int, "percentual": number}`.
- **Dados extras disponíveis:** `data.codigo_sip` (distribuição por código SIP, hoje salvo apenas no Raw).

### 5.4 API: `POST /ipbox/api/getPA1` (Produtividade de Agentes)
- **Status:** `200 OK` | **Content-Type:** `application/vnd.api+json`
- **Chaves de topo:** `["data"]` (lista; `1` item no domingo `TOTAIS`, `42` itens na sexta `2026-11-27`).
- **Schema de cada item em `data[]` (20 campos):**

| Campo | Tipo (Agente) | Tipo (Linha `TOTAIS`) | Utilizado no Rivex? |
| :--- | :---: | :---: | :--- |
| `agente` | `str` | `"TOTAIS"` | **Sim** → `nome_operador` (ignora `"TOTAIS"`) |
| `times` | `list[str]` | `str` | **Sim** → apenas `times[0]` comparado ao nome do cliente |
| `atendimentos` | `str` (ou `"-"`/`None`) | `str` | **Sim** → `chamada_aceita` (`int`) |
| `abandonadas_no_ramal`, `toque_sem_atendimento` | `str` | `str` | Não |
| `tempo_logado`, `tempo_atendimento`, `tma`, `tmd` | `str` | `str` | Não |
| `tempo_pausa_total`, `pausas` | `str` / `list` | `str` / `list` | Não |
| `tempo_nao_produtivo`, `tempo_disponivel` | `str` | `str` | Não |
| `geradas`, `geradas_atendidas`, `tempo_geradas` | `str` | `str` | Não |
| `tempo_medio_atendidas_geradas`, `tempo_medio_disponivel_geradas` | `str` | `str` | Não |
| `vendas`, `percentual_vendas_atendidas` | `str` | `str` | Não |

---

## 6. Transformação e Regras de Negócio (`LimpezaIpbox`)

1. **Mapeamento de chamadas (`extrair_chamadas_json`):**
   - `chamadas` ← `resultado.total.qtd`
   - `aceitas` ← `resultado.ATENDIDO.qtd`
   - `recusadas` ← `OCUPADO.qtd + SEM_RESPOSTA.qtd + DESCONHECIDO.qtd`
   - `abandonadas` ← `resultado.CONGESTIONADO.qtd`
2. **Vínculo de agentes (`extrair_agentes_json`):**
   - Aplica `limpar_nome_cliente` (`unescape` + `split(" - ", 1)[0]`) e `normalizar_nome_comparacao` (remove acentos NFD, espaços múltiplos e converte para minúsculas) em `cliente_reg.cliente` e em `times[0]`.
   - Exemplo: `"1063#01 - Thiago_236 1"` → `"1063#01"`.
   - Converte `atendimentos` para `0` se `None` ou `"-"`, caso contrário `int(atendimentos)`.
3. **Empacotamento (`empacotar_cliente`):**
   - Retorna `ClienteRegistro` com `discador="IPBox"`, `agressividade`, `operadores_contratados = len(extrair_operadores_html)`, `rota_cliente`.

---

## 7. Persistência no PostgreSQL

| Schema.Tabela | Chave Primária / Única | Operação | Observações |
| :--- | :--- | :--- | :--- |
| `dados_raw.html_ipbox` | PK `id`, UNIQUE `(equipe, data)` | `UPSERT` | Grava `list_fila_html`, `edit_fila_html`, `list_usuario_html` |
| `dados_raw.json_ipbox` | PK `id`, UNIQUE `(equipe, data)` | `UPSERT` | Grava `get_filas_json`, `get_ta1_json`, `get_pa1_json` como `JSONB` |
| `clientes.clientes_ipbox` | PK `id` (IDENTITY 100000–999999), UNIQUE `equipe` | `INSERT ... ON CONFLICT DO NOTHING` | Garante ID imutável de 6 dígitos (`garantir_id_cliente`) |
| `clientes.vw_clientes_ipbox_ativos` | View | `CREATE OR REPLACE VIEW` | `SELECT id, equipe, nome_fila WHERE ativo = TRUE` |
| `dados_discador.chamadas_cliente_ipbox` | PK `(id, data)` | `UPSERT` | `id, equipe, data, chamadas, completas, recusadas, abandonadas, agressividade, operadores_contratados, rota_cliente` |
| `dados_discador.chamadas_agente_ipbox` | PK `(id, data, nome_agente)` | `UPSERT` | `id, equipe, data, nome_agente, chamadas_agente` |

---

## 8. Erros Atuais e Pontos de Atenção para Análises Futuras

1. **Bloqueio crítico atual no Load (`DependentObjectsStillExist`):** `DatabaseIpbox.__init__` tenta executar `ALTER TABLE dados_discador.chamadas_cliente_ipbox DROP COLUMN IF EXISTS tech_cliente;`, bloqueado pelas views `resumo.vw_resumo_clientes`, `resumo.vw_indicadores_desempenho` e `resumo.vw_resumo_operadora`.
2. **Falha em `getTA1` sobrescreve dados com zeros:** em `pipeline_ipbox.py:82-86`, se `coletar_chamadas` falhar, atribui `{}` em `ta1_por_equipe[equipe]`, que no Load vira `chamadas=0, aceitas=0, recusadas=0, abandonadas=0`.
3. **Agentes multi-fila ignorados:** `extrair_agentes_json` verifica apenas `times[0]`, descartando vínculos nas demais filas do array `times`.
4. **Ausência de validação HTTP na API:** `ColetaApiIpbox` chama `.json()` diretamente sem verificar `status_code` ou `Content-Type`.
5. **Re-parsing repetido de HTML:** `edit_fila_html` (~109 KB) é parseado 4 vezes por fila com `BeautifulSoup` durante a mesma execução.
6. **Cobertura de testes zerada:** não há testes automatizados para `colect_ipbox.py`, `limpeza_ipbox.py` ou `pipeline_ipbox.py`.
7. **Sem migração em `DatabaseClientesIpbox`:** usa apenas `CREATE TABLE IF NOT EXISTS`; se a tabela já existir sem a coluna `id`, a criação da view falhará.
