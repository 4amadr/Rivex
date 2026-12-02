# Documentação Técnica da Operadora — Venditore (NextRouter SoftSwitch)

> **Data da análise e consulta real:** `2026-12-01` (amostra coletada e validada para o dia `01/12/2026`)  
> **Status no Rivex:** **Documentação de engenharia reversa concluída — implementação ainda não iniciada**  
> **URL Base Ativa:** `https://painel3.grupovenditore.com.br` (via `URL_VENDITORE`)  
> **Plataforma:** `NextRouter SoftSwitch` (Apache + PHP/Kohana + jQuery)  
> **Protocolo:** Sessão web autenticada em 2 etapas (cookies `nextbilling_session` + `ctrl_nextbilling_sess`) + **Requisições XHR com Scraping HTML** (`BeautifulSoup`)

---

## 1. Visão Geral do Sistema

A **Venditore** disponibiliza o portal de gestão e bilhetagem **NextRouter SoftSwitch** (`painel3.grupovenditore.com.br`). Diferente de APIs REST modernas, o portal opera como uma aplicação web monolítica que carrega módulos dinamicamente via AJAX (`GET /{module}/{action}`), retornando **fragmentos HTML** injetados no DOM.

Para fins de coleta de consumo e custo por cliente (Tech / Linha IP), o módulo oficial é o **Relatório Agrupado / Linhas IP** (`relatorioAgrupadoLinhas`), que consolida diretamente no servidor do SoftSwitch:
- **Linha IP** (`Tech do cliente`)
- **Total de Chamadas** (`Chamadas tarifadas`)
- **Tempo Total** (`Minutagem`)
- **Valor Total** (`Custo`)
- Quebra adicional por destino: `Fixo Nac.`, `Móvel Nac.` e `Total DDI`.

### Estado Observado na Consulta Real (`01/12/2026`)
- **Conta autenticada:** `contech` (título do painel: `NextRouter vBILLING_VERSION - CONTECH`)
- **Total de Techs (Linhas IP) com tráfego em `01/12/2026`:** `9`
- **Total de chamadas tarifadas no dia:** `128.897`
- **Minutagem total no dia:** `71.896 min 00 seg` (`71.896,00 min`)
- **Custo total no dia:** `R$ 2.300,62`
- **Exportação CSV (`/relatorioAgrupadoLinhas/exportCSV`):** **indisponível no servidor (`HTTP 404`)**, embora exista referência no JS do front-end. Portanto, o **parsing HTML da tabela `#tblMain`** é o único caminho confiável para coleta.

---

## 2. Variáveis de Ambiente e Configuração

As credenciais e a URL base já existem no arquivo `.env` do projeto e **nunca devem ser hardcoded nem expostas em logs**:

| Variável | Descrição | Observação |
| :--- | :--- | :--- |
| `URL_VENDITORE` | URL base do painel Venditore | Ex.: `https://painel3.grupovenditore.com.br/` — aplicar `.strip().rstrip("/")` antes de compor endpoints |
| `LOGIN_VENDITORE` | Usuário de acesso ao portal | Enviado no campo `username` de `/security/validate` |
| `SENHA_VENDITORE` | Senha de acesso ao portal | Enviada no campo `password` de `/security/validate` (deve ser redigida em logs) |

---

## 3. Arquitetura e Fluxo Completo de Coleta

```mermaid
sequenceDiagram
    participant C as Coletor Rivex
    participant V as Venditore (NextRouter)

    Note over C,V: Etapa 1 — Autenticação (2 passos obrigatórios na mesma Session)
    C->>V: POST /security/validate (XHR: action=login, username, password)
    V-->>C: 200 OK JSON {"error": false, "logged": true} + Set-Cookie (nextbilling_session, ctrl_nextbilling_sess)
    C->>V: POST /security/redirect (action=LOGIN)
    V-->>C: 302 -> 200 OK /dashboard/customer/index (ativa permissões da sessão no servidor)

    Note over C,V: Etapa 2 — Coleta Paginada por Período (janela máx. 15 dias)
    loop Para PAGE = 1, 2, ... enquanto houver próxima página em li.page_jump
        C->>V: GET /relatorioAgrupadoLinhas/data?txtDataI=DD/MM/YYYY&txtDataF=DD/MM/YYYY&txtTipo=0&PAGE={n} (Header X-Requested-With: XMLHttpRequest)
        V-->>C: 200 OK HTML (table#tblMain ou .alert-warning / .alert-danger)
        C->>C: Validar corpo não vazio, checar alertas e extrair linhas de #tblMain tbody tr
    end

    Note over C,V: Etapa 3 — Transformação e Encerramento
    C->>C: Converter números pt-BR e Tempo Total ("min/seg" -> segundos e minutos decimais)
    C->>V: GET /security/logout (opcional, recomendado ao final do lote)
```

---

## 4. Mapeamento Detalhado de URLs, Autenticação, Headers e Payloads

### 4.1 Ciclo de Vida da Sessão e Cookies

O servidor controla a sessão através de **dois cookies** emitidos em `POST /security/validate`:
- `nextbilling_session`: identificador de sessão PHP (`HttpOnly`, `Secure`, `Max-Age=32400` ≈ **9 horas**, domínio `painel3.grupovenditore.com.br`).
- `ctrl_nextbilling_sess`: token de controle vinculado ao usuário autenticado (formato `<hash>%7E<token>.<usuario>`).

> **Importante:** Todas as requisições do fluxo devem compartilhar o **mesmo objeto `requests.Session()`** para manter os cookies intactos entre autenticação e coleta.

---

### 4.2 Autenticação em 2 Etapas Obrigatórias

O formulário de login em `/security/login` executa um fluxo jQuery em **duas etapas sequenciais**. Testes empíricos confirmaram que:
1. O `GET /security/login` prévio **não é obrigatório** (não há token CSRF no formulário de login).
2. O `POST /security/redirect` **é estritamente obrigatório**: embora `POST /security/validate` já retorne `logged: true` e os cookies, o backend só carrega a matriz de permissões dos módulos na sessão após o `POST /security/redirect`. Sem essa segunda chamada, `/relatorioAgrupadoLinhas/data` retorna erro de permissão negada (*"Você não possui permissões para acessar essa opção"*).

#### Passo 1 — Validação de Credenciais
- **Método e Endpoint:** `POST {URL_VENDITORE}/security/validate`
- **Headers:**
  ```http
  Content-Type: application/x-www-form-urlencoded
  X-Requested-With: XMLHttpRequest
  ```
- **Body (`form-urlencoded`):**
  ```text
  action=login&username={LOGIN_VENDITORE}&password={SENHA_VENDITORE}
  ```
- **Respostas possíveis (`application/json`):**
  - **Sucesso:** `{"error": false, "logged": true}`
  - **Credenciais inválidas / erro:** `{"error": true, "logged": false, "msg": "..."}`
  - **2FA exigido (caso ativado futuramente):** `{"require_2fa": true, "temp_token": "..."}` — o coletor deve detectar essa chave e lançar erro explícito de autenticação em vez de prosseguir.

#### Passo 2 — Efetivação da Sessão e Permissões
- **Método e Endpoint:** `POST {URL_VENDITORE}/security/redirect`
- **Headers:**
  ```http
  Content-Type: application/x-www-form-urlencoded
  ```
- **Body (`form-urlencoded`):**
  ```text
  action=LOGIN
  ```
  *(Testado e confirmado: não é necessário reenviar `username` e `password` nesta etapa, apenas `action=LOGIN` com os cookies da etapa 1.)*
- **Resposta esperada:** Redirecionamento (`302` → `200 OK`) para `/dashboard/customer/index`.

---

### 4.3 Catálogo Completo de Endpoints Mapeados no Portal

O front-end (`/assets/customer/js/app.js`) roteia todos os menus via `/{data-module}/{data-action}`. Abaixo estão os endpoints identificados na engenharia reversa:

| # | Método & Endpoint | Header XHR? | Status Observado | Finalidade |
| :---: | :--- | :---: | :---: | :--- |
| 1 | `GET /security/login` | Não | `200 OK` | Página HTML de login (opcional no robô; não exige CSRF) |
| 2 | `POST /security/validate` | **Sim** | `200 OK` (JSON) | **Obrigatório (Passo 1):** valida credenciais e gera cookies |
| 3 | `POST /security/redirect` | Não | `302` → `200 OK` | **Obrigatório (Passo 2):** ativa permissões da sessão no servidor |
| 4 | `GET /dashboard/customer/index` | Não | `200 OK` | Painel inicial com menu de módulos |
| 5 | `GET /relatorioAgrupadoLinhas/view` | Sim | `200 OK` | Tela HTML do filtro de Relatório Agrupado / Linhas IP |
| 6 | **`GET /relatorioAgrupadoLinhas/data`** | **Sim (Obrigatório)** | **`200 OK` (HTML)** | **Endpoint principal de coleta por Linha IP (Tech)** |
| 7 | `GET /relatorioAgrupadoLinhas/exportCSV` | Não | **`404 Not Found`** | Referenciado no JS do portal, porém inexistente no servidor |
| 8 | `GET /relatorioLigacoes/view` | Sim | `200 OK` | Módulo de CDRs detalhados (*Ligações Efetuadas*) |
| 9 | `GET /relatorioLigacoesDID/view` | Sim | `200 OK` | Módulo de ligações recebidas (DID) |
| 10 | `GET /relatorioASR/view` | Sim | `200 OK` | Módulo de relatório ASR/ACD |
| 11 | `GET /relatorioCreditos/view` | Sim | `200 OK` | Módulo de extrato de créditos |
| 12 | `GET /manutLinhas/view` / `/data` | Sim | `200 OK` | Cadastro de Linhas IP (retornou alerta de sem registros para esta conta) |
| 13 | `GET /security/logout` | Não | `302` | Encerramento limpo da sessão |

---

### 4.4 Contrato da Requisição Principal (`GET /relatorioAgrupadoLinhas/data`)

- **URL:** `GET {URL_VENDITORE}/relatorioAgrupadoLinhas/data`
- **Header Obrigatório:**
  ```http
  X-Requested-With: XMLHttpRequest
  ```
  > **Atenção crítica:** Sem o header `X-Requested-With: XMLHttpRequest`, o servidor responde `HTTP 200 OK` com **corpo vazio (`0 bytes`)**, sem mensagem de erro.

#### Parâmetros de Query String

| Parâmetro | Obrigatório? | Formato / Valores Aceitos | Comportamento Verificado |
| :--- | :---: | :--- | :--- |
| `txtDataI` | **Sim** | `DD/MM/YYYY` (ex.: `01/12/2026`) | Data inicial da pesquisa (inclusive) |
| `txtDataF` | **Sim** | `DD/MM/YYYY` (ex.: `01/12/2026`) | Data final da pesquisa (inclusive). Diferença máxima permitida: **15 dias** |
| `txtTipo` | **Sim** | `0`, `fn`, `cn`, `fi`, `ci` | **Obrigatório!** Omitir `txtTipo` faz o servidor retornar *"Nenhum registro encontrado!"*. Valores:<br>• `0` = `EXIBIR TUDO` **(usar na coleta padrão)**<br>• `fn` = `FIXO NACIONAL`<br>• `cn` = `MÓVEL NACIONAL`<br>• `fi` = `FIXO DDI`<br>• `ci` = `MÓVEL DDI` |
| `PAGE` | Recomendado | Inteiro `>= 1` (padrão `1`) | Número da página de resultados |
| `txtFiltro` | Opcional | Texto livre (padrão `""`) | Filtra por Linha IP / Origem / Destino (ex.: `4269#` retorna apenas a linha `4269#`) |
| `SORT_TAG` | Opcional | `data_index` (padrão) | Campo de ordenação enviado pelo formulário do portal |
| `SORT_DIRECTION` | Opcional | `DESC` ou `ASC` | Direção da ordenação |
| `SORT_CHANGE` | Opcional | `""` | Controle interno de troca de ordenação do front-end |
| `DATAI_TMP` | Opcional | `DD/MM/YYYY` | Controle interno do front-end para resetar `PAGE=1` |
| `DATAF_TMP` | Opcional | `DD/MM/YYYY` | Controle interno do front-end para resetar `PAGE=1` |

#### Exemplo Mínimo Funcional (Validado)
```http
GET https://painel3.grupovenditore.com.br/relatorioAgrupadoLinhas/data?txtDataI=01/12/2026&txtDataF=01/12/2026&txtTipo=0&PAGE=1 HTTP/1.1
Host: painel3.grupovenditore.com.br
X-Requested-With: XMLHttpRequest
Cookie: nextbilling_session=...; ctrl_nextbilling_sess=...
```

---

## 5. Estrutura do HTML Retornado e Regras de Parsing

### 5.1 Estrutura Real da Tabela (`table#tblMain`)

Quando há registros, `/relatorioAgrupadoLinhas/data` retorna um fragmento HTML contendo a tabela `table#tblMain`:

```html
<table class="table table-calls table-bordered table-striped table-hover" id="tblMain" style="font-size: 12px !important;">
    <thead>
    <tr>
        <th class="text-center">Linha IP</th>
        <th class="text-center">Total de Chamadas</th>
        <th class="text-center">Tempo Total</th>
        <th class="text-center">Fixo Nac.</th>
        <th class="text-center">Móvel Nac.</th>
        <th class="text-center">Total DDI</th>
        <th class="text-center">Valor Total</th>
    </tr>
    </thead>
    <tbody>
        <tr>
            <td class="text-left navy">4269#</td>
            <td class="text-center blue">66.501</td>
            <td class="text-center green">36.723 min 30 seg</td>
            <td class="text-center blue">080</td>
            <td class="text-center blueviolet">66.421</td>
            <td class="text-center muted">000</td>
            <td class="text-center green">1.064,62</td>
        </tr>
    </tbody>
</table>
```

### 5.2 Mapeamento de Colunas → Modelo de Negócio

| Índice `td` | Cabeçalho na Venditore | Campo de Destino (Rivex) | Exemplo Bruto | Valor Normalizado |
| :---: | :--- | :--- | :--- | :--- |
| `0` | **Linha IP** | **Tech do cliente** | `"4269#"` | `"4269#"` *(avaliar regra de manter ou remover `#` no join com discadores)* |
| `1` | **Total de Chamadas** | **Chamadas tarifadas** | `"66.501"` | `66501` (`int`) |
| `2` | **Tempo Total** | **Minutagem** | `"36.723 min 30 seg"` | `2203410` seg / `36723.50` min (`Decimal`/`float`) |
| `3` | Fixo Nac. | *(auxiliar / raw)* | `"080"` | `80` (`int`) |
| `4` | Móvel Nac. | *(auxiliar / raw)* | `"66.421"` | `66421` (`int`) |
| `5` | Total DDI | *(auxiliar / raw)* | `"000"` | `0` (`int`) |
| `6` | **Valor Total** | **Custo** | `"1.064,62"` | `1064.62` (`Decimal` / `NUMERIC(12,2)`) |

### 5.3 Regras de Conversão e Normalização

1. **Inteiros no padrão pt-BR (`Total de Chamadas`, `Fixo Nac.`, `Móvel Nac.`, `Total DDI`):**
   - Remover separador de milhar `.` e espaços: `int(texto.strip().replace(".", ""))`.
   - Atenção a zeros à esquerda nas colunas auxiliares (`"080"` → `80`, `"000"` → `0`).
2. **Tempo Total (`Minutagem`):**
   - Formato observado: `<minutos_pt_br> min <segundos> seg` (ex.: `"36.723 min 30 seg"`, `"204 min 54 seg"`).
   - Regex recomendada (tolerante a eventuais variações de hora/min/seg):
     ```python
     # Padrão principal observado: "36.723 min 30 seg"
     m = re.match(r"^\s*([\d\.]+)\s*min\s*(\d+)\s*seg\s*$", texto)
     total_segundos = int(m.group(1).replace(".", "")) * 60 + int(m.group(2))
     minutagem_decimal = total_segundos / 60  # ou Decimal(total_segundos) / Decimal(60)
     ```
   - **Recomendação:** armazenar ou calcular a partir de `total_segundos` (inteiro exato) antes de converter para minutos decimais, evitando perda de precisão em somatórios (ex.: `36 seg = 0.6 min`, `18 seg = 0.3 min`, `54 seg = 0.9 min` — note que a Venditore tarifou em cadência de 6 segundos em todas as linhas observadas).
3. **Valor Total (`Custo`):**
   - Padrão pt-BR sem símbolo de moeda (`"1.064,62"`).
   - Converter removendo `.` e trocando `,` por `.`: `Decimal(texto.strip().replace(".", "").replace(",", "."))`.
   - Evitar `float` em somas financeiras; preferir `Decimal` / `NUMERIC(12,2)`.
4. **Validação de integridade por linha:**
   - Em todos os registros observados, `Total de Chamadas == Fixo Nac. + Móvel Nac. + Total DDI`. Essa invariante pode ser usada como *sanity check* na camada de Transformação.

### 5.4 Paginação

O fragmento HTML inclui dois containers `<div class="widget-footer">` e um listener jQuery no rodapé:
```javascript
$("li.page_jump").click(function() {
    $("#frmSearch #PAGE").val($(this).attr('data-page'));
    $("#frmSearch").submit();
});
```
- Quando todos os registros cabem na página 1 (caso das 9 techs de `01/12/2026`), `.widget-footer` vem vazio (`<!-- // pagination -->`).
- Caso o volume de Linhas IP cresça e gere paginação:
  1. Ler todos os elementos `li.page_jump[data-page]`.
  2. Coletar o conjunto de inteiros `data-page` maiores que a página atual.
  3. Iterar sequencialmente `PAGE = 2, 3, ...` até não existir página seguinte, mantendo um teto de segurança (ex.: `max_pages = 50`) e deduplicando `Linha IP` se necessário.

---

## 6. Cenários de Resposta, Erros e Estados de Exceção

O servidor NextRouter retorna **`HTTP 200 OK`** para quase todos os cenários — inclusive erros de permissão, falta de parâmetros e ausência de dados. **Nunca confie apenas em `response.status_code == 200`**. Use a tabela de assinaturas abaixo para classificar cada resposta:

| Cenário | HTTP | Tamanho Aprox. | Assinatura no Corpo da Resposta | Causa Raiz | Ação Recomendada no Coletor |
| :--- | :---: | :---: | :--- | :--- | :--- |
| **Sucesso com dados** | `200` | `> 1.5 KB` | Contém `table#tblMain` com `tbody tr` | Consulta válida com tráfego no período | Parsear linhas da tabela |
| **Corpo vazio** | `200` | `0 bytes` | `""` | Faltou header `X-Requested-With: XMLHttpRequest` | Garantir header XHR (erro de programação) |
| **Permissão negada / Sessão incompleta** | `200` | `~437 bytes` | `.alert-danger` com `"Você não possui permissões para acessar essa opção"` | Faltou `POST /security/redirect` ou sessão expirou (`> 9h`) | Reautenticar (Passo 1 + Passo 2) uma vez e repetir |
| **Nenhum registro encontrado** | `200` | `~397 bytes` | `.alert-warning` com `"Nenhum registro encontrado!"` | Dia realmente sem tráfego **ou** `txtTipo` omitido | Garantir `txtTipo=0`; se enviado, tratar como lista vazia `[]` |
| **Período acima do limite** | `200` | `~350 bytes` | `.alert-warning` com `"Período máximo de pesquisa: 15 dias!"` | `(txtDataF - txtDataI).days > 15` | Fatiar período em blocos de no máximo 15 dias (ou consultar dia a dia) |
| **Endpoint CSV inexistente** | `404` | `~167 bytes` | `HTTP_Exception_404 [404]` | `/relatorioAgrupadoLinhas/exportCSV` não existe no servidor | Não utilizar `exportCSV`; usar apenas `/data` |
| **Falha de login** | `200` | JSON | `{"error": true, ...}` ou `logged: false` | Usuário/senha incorretos ou conta bloqueada | Abortar com `ErroAutenticacao` (não insistir em loop para evitar bloqueio) |
| **2FA ativado** | `200` | JSON | `{"require_2fa": true, ...}` | Conta passou a exigir OTP | Abortar com `ErroAutenticacao` claro |

---

## 7. Regras Obrigatórias para Respeitar o Processo de Coleta

Para operar de forma estável, respeitosa ao SoftSwitch e sem gerar carga desnecessária ou bloqueios de conta:

1. **Uma única sessão autenticada por execução:**
   - Autenticar uma única vez (`POST /security/validate` → `POST /security/redirect`) e reutilizar a mesma `requests.Session()` para todas as consultas da execução.
   - Em caso de expiração de sessão (alerta `.alert-danger`), permitir no máximo **1 reautenticação** antes de falhar.
2. **Respeitar o limite de janela de 15 dias (preferir granularidade diária):**
   - Na rotina diária do Rivex (`D-1`), sempre consultar um único dia (`txtDataI == txtDataF`, ex.: `01/12/2026` a `01/12/2026`). Isso garante granularidade diária exata no banco e consultas rápidas no SoftSwitch.
   - Em eventual backfill de múltiplos dias, iterar **dia a dia** (1 requisição por dia), nunca enviando janelas maiores que 15 dias.
3. **Execução sequencial e timeouts adequados:**
   - Como `/relatorioAgrupadoLinhas/data` agrega centenas de milhares de CDRs em tempo real no servidor Apache/DB do SoftSwitch, **evitar paralelismo agressivo** (fazer requisições sequenciais com pequeno intervalo se houver múltiplas páginas/dias, ex.: `0.5s–1.0s`).
   - Configurar `timeout` generoso (ex.: `30s` a `60s`) e `retry` exponencial apenas para falhas transitórias de rede/`5xx` (nunca fazer retry em falha de credencial).
4. **Respeitar sempre os contratos obrigatórios do portal:**
   - Enviar sempre `X-Requested-With: XMLHttpRequest` nas rotas AJAX (`/security/validate` e `/relatorioAgrupadoLinhas/data`).
   - Enviar sempre `txtTipo=0` para coleta completa (sem risco de falso retorno vazio).
   - Enviar `User-Agent` padrão de navegador.
5. **Segurança e auditoria:**
   - Ler `URL_VENDITORE`, `LOGIN_VENDITORE` e `SENHA_VENDITORE` apenas de variáveis de ambiente (`.env`), nunca versionar valores reais.
   - Nunca registrar `SENHA_VENDITORE`, `nextbilling_session` ou `ctrl_nextbilling_sess` em arquivos de log (`logging_execution/`).
   - Chamar `GET /security/logout` ao final da coleta para liberar a sessão PHP no servidor da Venditore.
6. **Persistência da camada Raw antes da Transformação:**
   - Seguir o padrão do Rivex: salvar o HTML bruto retornado por `/relatorioAgrupadoLinhas/data` (por data e página) antes de parsear/transformar, permitindo reprocessamento offline caso alguma regra de parsing mude.

---

## 8. Resultado da Consulta Real Validada (`01/12/2026`)

### 8.1 Coleta Completa (`txtTipo=0`, `PAGE=1`)

| Tech do cliente (`Linha IP`) | Chamadas tarifadas (`Total de Chamadas`) | Tempo Total (bruto) | Minutagem (min decimal) | Fixo Nac. | Móvel Nac. | Total DDI | Custo (`Valor Total`) |
| :--- | ---: | :--- | ---: | ---: | ---: | ---: | ---: |
| `4269#` | 66.501 | `36.723 min 30 seg` | 36.723,50 | 80 | 66.421 | 0 | R$ 1.064,62 |
| `140401#` | 16.811 | `8.805 min 36 seg` | 8.805,60 | 0 | 16.811 | 0 | R$ 343,42 |
| `252001#` | 15.028 | `9.140 min 54 seg` | 9.140,90 | 7 | 15.021 | 0 | R$ 265,05 |
| `123403#` | 11.552 | `6.443 min 18 seg` | 6.443,30 | 0 | 11.552 | 0 | R$ 251,29 |
| `4270#` | 7.701 | `4.371 min 18 seg` | 4.371,30 | 0 | 7.701 | 0 | R$ 170,48 |
| `103001#` | 4.087 | `2.234 min 36 seg` | 2.234,60 | 0 | 4.087 | 0 | R$ 64,80 |
| `105201#` | 3.785 | `2.007 min 18 seg` | 2.007,30 | 0 | 3.785 | 0 | R$ 78,28 |
| `107201#` | 3.250 | `1.964 min 36 seg` | 1.964,60 | 0 | 3.250 | 0 | R$ 56,97 |
| `6014#` | 182 | `204 min 54 seg` | 204,90 | 3 | 179 | 0 | R$ 5,71 |
| **TOTAL (9 techs)** | **128.897** | **`71.896 min 00 seg`** | **71.896,00** | **90** | **128.807** | **0** | **R$ 2.300,62** |

### 8.2 Matriz de Testes de Filtragem Executados (`01/12/2026`)

| Teste | Parâmetros Enviados | Resultado Observado |
| :--- | :--- | :--- |
| Sem `txtTipo` | `txtDataI=01/12/2026&txtDataF=01/12/2026` | `200 OK` (`397 bytes`) — Alerta *"Nenhum registro encontrado!"* |
| Tudo (`txtTipo=0`) | `txtDataI=01/12/2026&txtDataF=01/12/2026&txtTipo=0` | `200 OK` (`6.077 bytes`) — **9 linhas** |
| Fixo Nacional (`txtTipo=fn`) | `...&txtTipo=fn` | `200 OK` (`2.837 bytes`) — **3 linhas** (`4269#`, `252001#`, `6014#`) |
| Móvel Nacional (`txtTipo=cn`) | `...&txtTipo=cn` | `200 OK` (`6.080 bytes`) — **9 linhas** |
| Fixo DDI (`txtTipo=fi`) | `...&txtTipo=fi` | `200 OK` (`397 bytes`) — **0 linhas** |
| Móvel DDI (`txtTipo=ci`) | `...&txtTipo=ci` | `200 OK` (`397 bytes`) — **0 linhas** |
| Filtro por Tech (`txtFiltro=4269#`) | `...&txtTipo=0&txtFiltro=4269#` | `200 OK` (`1.824 bytes`) — **1 linha** (`4269#`) |
| Janela > 15 dias | `txtDataI=01/11/2026&txtDataF=01/12/2026&txtTipo=0` | `200 OK` — Alerta *"Período máximo de pesquisa: 15 dias!"* |

---

## 9. Diretrizes para Futura Implementação no Rivex

*(Nenhuma alteração de código foi realizada nesta etapa. Estrutura sugerida para alinhar com Callix, IPBox e Vonix quando a implementação for autorizada:)*

| Camada | Caminho Sugerido | Responsabilidade |
| :--- | :--- | :--- |
| **Config** | `src/rivex/config/settings.py` | Classe `CredenciaisVenditore` lendo `URL_VENDITORE`, `LOGIN_VENDITORE`, `SENHA_VENDITORE` |
| **Extract (Payloads)** | `src/rivex/environments/operadoras/venditore/payloads_venditore.py` | Headers XHR, payloads de `validate`/`redirect` e builder de params (`txtDataI`, `txtDataF`, `txtTipo=0`, `PAGE`) |
| **Extract (Cliente)** | `src/rivex/environments/operadoras/venditore/colect_venditore.py` | Sessão HTTP, autenticação em 2 passos, validação de alertas, paginação automática e logout |
| **Transform** | `src/rivex/data_processing/Venditore/limpeza_venditore.py` | Parser `BeautifulSoup` de `#tblMain`, conversão pt-BR (`int`, `Decimal`, `min/seg` → segundos/minutos) e checagem de integridade |
| **Load (Raw & Silver)** | `src/rivex/database/database_raw/raw_data.py` e `database_venditore/` | Persistência do HTML bruto (`dados_raw`) e upsert dos indicadores por `(tech_cliente, data)` |
| **Pipeline** | `src/rivex/pipeline/pipeline_operadora/pipeline_venditore.py` | Orquestração Extract → Raw → Transform → Load com suporte a `--data YYYY-MM-DD` (padrão `D-1`) |
| **Testes** | `tests/test_venditore.py` | Testes unitários com fixtures HTML reais (tabela cheia, alerta sem registros, alerta permissão negada, alerta > 15 dias, paginação e conversão de `min/seg`) |
