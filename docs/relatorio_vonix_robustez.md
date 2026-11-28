# Relatório de robustez e performance: pipeline Vonix

- **Data:** 27/11/2026
- **Commit analisado:** `d9a75d4` ("refatorando o vonix + add camada raw"), mais as alterações não commitadas em `settings.py`, `exceptions.py` e `pipeline_vonix.py`
- **Escopo:** `pipeline_vonix.py`, `fluxo_coleta.py`, `payloads_vonix.py`, `limpeza_vonix.py`, `raw_data.py`, `database_vonix*.py`, `config_database.py`, `main.py` e os testes

## Como os testes foram feitos

| Etapa | O que foi feito | Efeito colateral |
|---|---|---|
| Linha de base | `pytest` e import de `main.py` e das 3 pipelines | nenhum |
| Ataque offline | Servidor Vonix falso local, 24 cenários (login inválido, sessão expirando, HTTP 500/403/404, timeout, servidor fora do ar, encoding, filas malformadas, contrato com `main.py`) | nenhum (banco substituído por fake) |
| Sondagem ao vivo | Login real com o `.env`, `/admin/queues`, coleta de 2 equipes pelo próprio `PipelineVonix.coletar()`, sessão anônima, fila inexistente, fluxo `set_show_queue` + `/calls` | cerca de 20 requisições de leitura, sem gravar no banco |
| Banco | `raw_vonix` contra o Postgres real, com `commit` desativado e `rollback` no fim | nada foi persistido (conferido: 0 resíduos) |

Os scripts usados estão em `<appData>/brain/48fff922-.../scratch/` (`ataque_offline.py`, `sonda_live.py`, `ataque_db_rollback.py`, `check_db.py`) e podem virar testes do projeto.

> [!IMPORTANT]
> **Resumo:** hoje o Vonix **não carrega nada** na camada silver. `dados_discador.chamadas_cliente_vonix` tem **0 linhas nos últimos 7 dias**. Além disso, `main.py` **não inicia**, e isso derruba **as três pipelines** (Callix, IPBox e Vonix), não só o Vonix.

---

## Prioridade e visão geral

| # | Prioridade | Problema | Situação |
|---|---|---|---|
| 1 | P0 | `main.py`, Callix e IPBox não importam (`Settings` removido) | Reproduzido |
| 2 | P0 | Contrato de `PipelineVonix` incompatível com `main.py` | Reproduzido |
| 3 | P0 | Camada silver (limpeza e carga) não existe | Reproduzido + banco |
| 4 | P0 | Endpoint de chamadas errado: dados do dia atual, sem filtro de fila | Confirmado ao vivo |
| 5 | P0 | Login e sessão nunca validados: falha vira "sucesso" | Reproduzido + ao vivo |
| 6 | P0 | Status HTTP ignorado: páginas 500/404 gravadas como dado | Reproduzido + ao vivo |
| 7 | P1 | Erro em uma equipe aborta todas as demais | Reproduzido |
| 8 | P1 | Sem retry, backoff ou timeout por fase | Reproduzido |
| 9 | P1 | Variáveis de ambiente não validadas e lidas no import | Reproduzido |
| 10 | P1 | Data de referência ignorada (`date.today()` no raw) | Reproduzido |
| 11 | P1 | Upsert do raw sobrescreve dado bom com vazio | Reproduzido no banco |
| 12 | P1 | Erro de conexão ao banco mascarado como `UnicodeDecodeError` | Reproduzido |
| 13 | P2 | Byte NUL no HTML derruba a gravação | Reproduzido no banco |
| 14 | P2 | `_extrair_html` grava `bytes` como `"b'...'"` e `None` como `''` | Reproduzido no banco |
| 15 | P2 | Filtro de filas: duplicatas, heurística frágil, URL sem escape | Reproduzido |
| 16 | P2 | `TEMPO_VONIX` não é usado (sem ritmo entre requisições) | Confirmado |
| 17 | P2 | Suíte de testes quebrada (3 de 6 módulos) e CI vermelho | Reproduzido |
| 18 | P3 | README, scripts de diagnóstico e nomes de variáveis desatualizados | Confirmado |

As estratégias de performance vêm logo depois, na seção [Estratégias de performance e robustez](#estratégias-de-performance-e-robustez).

---

## 1. `main.py`, Callix e IPBox não importam (`Settings` removido)

**Problema.** O commit `f240ff5` reduziu `src/rivex/config/settings.py` a `DatabaseSettings` e `CredenciaisVonix`. Mas `main.py`, `pipeline_callix.py` e `pipeline_ipbox.py` ainda fazem `from src.rivex.config.settings import Settings, carregar_settings`.

**Evidência.**
```
ImportError: cannot import name 'Settings' from 'src.rivex.config.settings'
```
Isso acontece em `import main`, `import pipeline_callix` e `import pipeline_ipbox`.

**Impacto.** O `run_rivex.bat`, agendado no Task Scheduler, termina com código 1 todos os dias, e **nenhuma** pipeline roda.

**Como corrigir.** Restaure `Settings`, `VonixSettings`, `CallixSettings`, `IpboxSettings`, `_exigir_variaveis` e `carregar_settings` da versão anterior (`git show 2f8915a:src/rivex/config/settings.py`). Mantenha `CredenciaisVonix` só se ainda for necessária, lendo de `Settings`. A validação de variáveis por alvo já existia e resolve também o item 9.

**Teste.** `test_main_importa()`: `importlib.import_module("main")` e `carregar_settings("vonix")` com um `.env` fake via `monkeypatch.setenv`.

---

## 2. Contrato de `PipelineVonix` incompatível com `main.py`

**Problema.** `main.py` chama `pipeline_cls(settings=settings)` e depois `pipeline.executar(data=data_ref)`, e espera um `ResumoExecucao` (`resumo.total`, `resumo.falhas`). O `PipelineVonix` atual:
- não aceita `settings`;
- `executar(persistir_raw=True)` não aceita `data`;
- retorna `dict[str, dict[str, Response]]`;
- não tem o atributo `nome` exigido por `PipelineProtocol`.

**Evidência (cenários 12 a 14).**
```
TypeError: PipelineVonix.__init__() got an unexpected keyword argument 'settings'
TypeError: PipelineVonix.executar() got an unexpected keyword argument 'data'
type(retorno) = dict ; hasattr(PipelineVonix, 'nome') = False
```

**Como corrigir.**
```python
class PipelineVonix:
    nome = "vonix"

    def __init__(self, settings: Settings | None = None, session: requests.Session | None = None):
        cfg = settings.vonix if settings else None
        if cfg is None:
            raise ErroConfiguracao("Configuração do Vonix ausente.")
        self.settings = settings
        self.get_dados = GetDadosVonix(cfg.url, session=session)
        ...

    def executar(self, data: date | None = None, persistir_raw: bool = True) -> ResumoExecucao:
        data_ref = data or DateConfig.ontem()
        ...
        return ResumoExecucao(pipeline=self.nome, total=len(filas), persistidos=persistidos, falhas=falhas)
```

**Teste.** `assert isinstance(PipelineVonix(settings=fake), PipelineProtocol)` e `executar(data=date(...))` com uma sessão fake retornando `ResumoExecucao`.

---

## 3. Camada silver (limpeza e carga) não existe

**Problema.** A refatoração removeu `cleaning_vonix.py` (`limpar_chamadas`, `dict_agentes`, `get_agressividade`, `resolver_tech_vonix`) e `fluxo_limpeza.py`. `carregar()` espera `dados_silver["cliente_registro"]` e `["operadores_registro"]`, mas nada produz essas chaves, e `executar()` nunca chama `carregar()`.

**Evidência.**
- Cenário 15: `KeyError: 'cliente_registro'`.
- Banco: `chamadas_cliente_vonix` com **0 linhas** desde 20/11.

**Impacto.** O raw é gravado, mas os indicadores nunca chegam ao destino.

**Como corrigir.** Separe o fluxo em três etapas explícitas e testáveis:
1. **Extract:** `coletar(equipe, data_ref) -> ColetaVonix`, um dataclass com as respostas já validadas (ver itens 5 e 6).
2. **Transform:** `LimpezaVonix.transformar(coleta, mapa_techs) -> (ClienteRegistro, list[OperadorRegistro])`, reaproveitando a lógica de `git show 2f8915a:src/rivex/data_processing/Vonix/cleaning_vonix.py`, incluindo a regra de tech imutável via `DatabaseClientesVonix`.
3. **Load:** `DatabaseVonix(conexao_compartilhada=conn).db_vonix(...)` dentro de um único `conexao_rivex()`.

Transform deve ler **do raw já gravado** (ou do objeto em memória). Assim dá para reprocessar a silver sem voltar ao Vonix, que é a principal vantagem da camada raw que você criou.

**Teste.** Gere fixtures HTML a partir das páginas reais (anonimizadas) e verifique `transformar()` contra valores conhecidos (total, completas, abandonadas, recusadas, agressividade e agentes).

---

## 4. Endpoint de chamadas errado: dados do dia atual, sem filtro de fila

**Problema.** `_get_chamadas()` faz `GET /overview/calls` **sem parâmetros**. A sondagem ao vivo mostrou que essa página é o **painel ao vivo do dia corrente**: ela contém `27/11/2026` (hoje) e não contém `26/11/2026` (a data de referência). Ela também não depende da equipe (mesmo tamanho, 48.792 bytes, para equipes diferentes; só os contadores ao vivo mudam). O fluxo correto, usado pela versão anterior e validado ao vivo, é:

```
POST /login/set_show_queue  (queue_id[]=<equipe>)  →  GET /calls?interval[start_date]=DD/MM/AAAA&...&status[select]=<''|completed|abandon|discard>
```

**Evidência (sondagem ao vivo, seção 6).**
```
/calls realpromotora   bytes=440479  box-title='Período: 26/11/2026 00:00:00 até 26/11/2026 23:59:59 ...'
/calls realpromotora2  bytes=67543   box-title='Período: 26/11/2026 00:00:00 até 26/11/2026 23:59:59 ...'
```
Com o filtro, o conteúdo muda por equipe e respeita a data.

**Impacto.** Mesmo com a silver pronta, os números seriam do dia errado e não por cliente.

**Como corrigir.**
```python
def selecionar_fila(self, equipe: str) -> None:
    self.http.req_post(self.url._url_set_show_queue(),
                       payload={"authenticity_token": self._csrf, "return_to": "/overview", "queue_id[]": equipe})

def get_chamadas(self, data_ref: date, status: str = "") -> requests.Response:
    return self.http.req_get(self.url._url_calls(), payload=payload_calls(data_ref, status))

def get_dados(self, equipe: str, data_ref: date) -> dict[str, requests.Response]:
    self.selecionar_fila(equipe)
    return {
        "queue_edit": self._get_desempenho(equipe),
        "calls_total": self.get_chamadas(data_ref),
        "calls_completed": self.get_chamadas(data_ref, "completed"),
        "calls_abandon": self.get_chamadas(data_ref, "abandon"),
        "calls_discard": self.get_chamadas(data_ref, "discard"),
    }
```
Adicione as colunas correspondentes em `dados_raw.dados_cliente_vonix` (ou uma tabela `chamadas_raw` com coluna `status`). Para os agentes, use `/agents/calls_overview` com intervalo de datas: `/admin/agents` é o cadastro de agentes, não produtividade do dia.

**Teste.** Com uma sessão fake, verifique que `set_show_queue` é chamado **antes** de `/calls`, com a equipe correta, e que os parâmetros de `/calls` contêm a data de referência.

---

## 5. Login e sessão nunca validados: falha vira "sucesso"

**Problema.** `autenticar()` ignora a resposta do POST e marca `_autenticado = True` sempre. O Vonix responde **HTTP 200 com o formulário de login** quando a senha está errada ou a sessão expira; ao vivo, uma sessão anônima recebe `302 → /login/signin`, depois `200`. Nada no fluxo detecta isso.

**Evidência.**

| Cenário | Resultado |
|---|---|
| 03: credenciais ausentes | retorna `{}` sem erro (o `requests` **omite** campos `None`, então o POST vai sem `username`/`password`) |
| 04: senha errada | retorna `{}` com `_autenticado=True`; o HTML da **página de login** é gravado em `fila_vonix_raw` |
| 07: sessão expira no meio da coleta | sem erro; equipes `beta`, `alpha` e `a/b c` gravadas com o HTML do login |
| 10b: 403 em `/admin/queues` | vira "zero filas"; execução "ok" |
| Ao vivo, sessão anônima | `status=200 url_final='login/signin?return_to=...' login_form=True` |

**Impacto.** Falhas silenciosas: o agendador mostra sucesso, o raw fica contaminado e ninguém é alertado.

**Como corrigir.**
```python
def _pagina_de_login(resp: requests.Response) -> bool:
    return "/login/signin" in resp.url or 'type="password"' in resp.text[:20000]

def autenticar(self) -> None:
    ...
    resp = self.http.req_post(self.url._url_login(), payload=payload_de_login(token))
    if _pagina_de_login(resp):
        raise ErroAutenticacao("Login no Vonix recusado (credenciais inválidas ou bloqueio).")
    self._autenticado = True

def _get_validado(self, url, **kw) -> requests.Response:
    resp = self.http.req_get(url, **kw)
    if _pagina_de_login(resp):          # sessão expirou: tenta 1 re-login
        self._autenticado = False
        self.autenticar()
        resp = self.http.req_get(url, **kw)
        if _pagina_de_login(resp):
            raise ErroAutenticacao("Sessão Vonix perdida após re-login.")
    return resp
```
Em `executar()`, trate **lista de filas vazia** como erro (`ErroAutenticacao`/`RivexError`), como fazia a versão anterior.

**Teste.** Os cenários 03, 04, 07 e 10b viram testes que exigem `pytest.raises(ErroAutenticacao)` ou um re-login bem-sucedido.

---

## 6. Status HTTP ignorado: páginas 500/404 gravadas como dado

**Problema.** `HttpRequisitions.requisicao()` não verifica `status_code`. Páginas de erro passam como resposta válida.

**Evidência.**
- Cenário 06: com `500` em `queue_edit`, o raw gravado é `'<h1>Internal Server Error</h1>'`.
- Ao vivo: `queue_edit` de fila inexistente → `status=404`, sem `dialer_dial_speed`, sem exceção.

**Como corrigir.** Depois de cada requisição, chame `resp.raise_for_status()` (ou o `ErroHttpDiscador.analisar_erros` já existente, que hoje não é usado no Vonix). Transforme em `ErroHttpVonix(status, url)` e deixe o item 7 isolar a equipe. Valide também o **conteúdo mínimo esperado**: por exemplo, `queue_edit` precisa ter `input#dialer_dial_speed` e `/calls` precisa ter `#maincontent .box-title`. Se faltar, é falha de coleta, não dado.

**Teste.** Respostas fake 404/500/HTML sem o marcador devem gerar `falhas` no `ResumoExecucao` e **nenhuma** gravação no raw daquela equipe.

---

## 7. Erro em uma equipe aborta todas as demais

**Problema.** O laço `for equipe in lista_filas` em `executar()` não tem `try/except`. Qualquer exceção (timeout, conexão, parsing) encerra a execução inteira. As equipes anteriores já tiveram o raw commitado, e as seguintes nunca são coletadas.

**Evidência.**
- Cenário 19: falha simulada em `beta` → `RuntimeError` propagado; só `alpha` foi gravada.
- Cenário 08: um `ReadTimeout` em `/overview/calls` derruba tudo, com 1 gravação já commitada.

**Como corrigir.** Use o mesmo padrão do Callix:
```python
for idx, equipe in enumerate(filas):
    try:
        coleta = self.coletar(equipe, data_ref)
        self.carregar_raw(...)
        registros.append(self.transformar(coleta))
    except ErroAutenticacao:
        raise                       # sessão morta: não adianta seguir
    except Exception as erro:
        falhas.append(f"{equipe}: {erro}")
        self.log.erro("Falha na equipe Vonix", erro=erro, cliente=equipe)
        consecutivas += 1
        if consecutivas >= self.max_falhas_consecutivas:   # circuit breaker
            falhas.append("abortado: Vonix instável")
            break
    else:
        consecutivas = 0
    finally:
        if idx < len(filas) - 1:
            time.sleep(self.backoff_erro if falhou else self.delay)
```

**Teste.** Uma equipe com falha e as outras OK → `persistidos == total - 1`, `len(falhas) == 1`.

---

## 8. Sem retry, backoff ou timeout por fase

**Problema.** A sessão usa o adaptador padrão (`Retry(total=0)`) com `timeout=20` fixo, igual para conexão e leitura. Ao vivo, o **POST de login levou 10,01 s**, metade do timeout. Um servidor fora do ar (cenário 09) falha com `ConnectionError` sem nenhuma nova tentativa.

**Como corrigir.**
```python
from requests.adapters import HTTPAdapter
from urllib3.util.retry import Retry

retry = Retry(total=3, connect=3, read=2, backoff_factor=1.5,
              status_forcelist=(429, 500, 502, 503, 504),
              allowed_methods=frozenset({"GET"}),     # POST de login/set_show_queue: sem retry automático
              respect_retry_after_header=True)
adapter = HTTPAdapter(max_retries=retry, pool_connections=4, pool_maxsize=4)
session.mount("http://", adapter); session.mount("https://", adapter)
# timeout (conexão, leitura) – valores de settings
TIMEOUT = (5, 30)
```
O diagnóstico de `output/vonix_diag/relatorio_20261027_001133.md` mostra P95 de `/calls` ≤ 2,3 s com concorrência 3. Um timeout de leitura de 30 s dá folga grande sem travar a execução.

**Teste.** Um servidor fake que responde `503` duas vezes e depois `200` → sucesso; `503` sempre → falha registrada após 3 tentativas.

---

## 9. Variáveis de ambiente não validadas e lidas no import

**Problema.**
- `payloads_vonix.py` instancia `CredenciaisVonix()` **no import do módulo**. Mudanças no ambiente depois do import são ignoradas, e os testes não conseguem injetar credenciais sem mexer no objeto global.
- `PipelineVonix.__init__` chama `load_dotenv()` e cai em `""` se `URL_BASE_VONIX6` faltar, o que só explode na primeira requisição: `MissingSchema: Invalid URL '/login/signin'`.
- Credenciais `None` não geram erro (ver item 5, cenário 03).

**Como corrigir.** Centralize tudo em `carregar_settings("vonix")` (item 1), com `_exigir_variaveis(["URL_BASE_VONIX6", "LOGIN_VONIX", "SENHA_VONIX"])`, validação de esquema `http(s)://` e conversão de `TEMPO_VONIX` para `float`. `payload_de_login(token, login, senha)` deve receber as credenciais por parâmetro. Remova os `load_dotenv()` espalhados (`pipeline_vonix`, `raw_data`, `config_database`, `settings`): carregue uma vez, no `main`, com caminho explícito (`load_dotenv(ROOT / ".env")`).

> [!NOTE]
> Durante os testes, `load_dotenv()` sem caminho procurou o `.env` a partir da pasta do script chamador, e não da raiz do projeto. Rodar módulos a partir de outro diretório (ou pelo Task Scheduler com outro *cwd*) pode carregar o `.env` errado ou nenhum.

**Teste.** `monkeypatch.delenv("SENHA_VONIX")` → `carregar_settings("vonix")` levanta `ErroConfiguracao` com o nome da variável.

---

## 10. Data de referência ignorada (`date.today()` no raw)

**Problema.** `main.py` usa `data_ref = ontem` (ou `--data`), mas o Vonix não recebe a data: as tabelas raw usam `data_coleta or date.today()`. O reprocessamento com `--data 2026-11-20` também é impossível.

**Evidência.** Cenário 22: `executar(self, persistir_raw=True)`, raw com `date.today()=2026-11-27` contra `main` com `2026-11-26`. No banco, as linhas raw de hoje estão com `data=2026-11-27`.

**Como corrigir.** Propague `data_ref` por toda a cadeia (`executar → coletar → payload_calls → enviar_*_raw(data_coleta=data_ref)`). Se quiser rastrear quando a coleta foi feita, use uma coluna separada `coletado_em TIMESTAMPTZ DEFAULT NOW()` (já existe `atualizado_em`). Separe "data do dado" de "data da coleta".

---

## 11. Upsert do raw sobrescreve dado bom com vazio

**Problema.** `ON CONFLICT (equipe, data) DO UPDATE SET queue_edit_html = EXCLUDED.queue_edit_html, calls_html = EXCLUDED.calls_html`, e `_extrair_html(None)` devolve `''`. Uma reexecução no mesmo dia com falha parcial **apaga** o HTML bom gravado antes.

**Evidência (banco, com rollback).** Depois de `insert ('<p>a</p>', '<p>b</p>')` e de `upsert ('<p>NOVO</p>', None)`, o resultado foi `[('<p>NOVO</p>', '')]`: o `calls_html` válido foi perdido.

**Como corrigir.**
- Grave `NULL` quando não houver conteúdo (item 14) e use `calls_html = COALESCE(EXCLUDED.calls_html, dados_raw.dados_cliente_vonix.calls_html)`.
- Melhor ainda, grave no raw **somente coletas validadas** (itens 5 e 6).
- Opcional: torne o raw *append-only* com `execucao_id` (UUID por execução). Assim você mantém histórico e consegue auditar quando o Vonix mudou o HTML.

---

## 12. Erro de conexão ao banco mascarado como `UnicodeDecodeError`

**Problema.** Quando o `psycopg2` falha ao conectar no Windows em pt-BR, a mensagem do libpq vem em cp1252, e o Python levanta `UnicodeDecodeError` em vez de `OperationalError`. `ConexaoDatabaseRivex.abrir_banco()` registra isso como *"Erro de decode nas variáveis de ambiente do banco"*, o que é enganoso. A causa real, nos testes, eram **variáveis ausentes**: o libpq tentou o usuário do Windows e a autenticação falhou.

**Evidência.** `ConexaoDatabaseRivex()` sem `HOST_DB`/`USER_DB` → `UnicodeDecodeError 'utf-8' codec can't decode byte 0xe3 in position 83`. Com as variáveis corretas, a conexão funciona.

**Como corrigir.**
1. Valide as variáveis antes de conectar (item 9). Isso elimina a causa mais comum.
2. Passe `connect_timeout=10` (hoje uma rede lenta pode travar indefinidamente) e `application_name="rivex-vonix"` para facilitar o diagnóstico em `pg_stat_activity`.
3. No `except UnicodeDecodeError`, relance como `ErroConfiguracao("Falha ao conectar no Postgres (mensagem do servidor em encoding não-UTF8). Verifique host/usuário/senha/porta.")`.
4. `raw_vonix` duplica a lógica de conexão; ele deve usar `ConexaoDatabaseRivex`/`conexao_rivex()`.

---

## 13. Byte NUL no HTML derruba a gravação

**Problema.** O Postgres não aceita `\x00` em `TEXT`. Um HTML com NUL (anexos, campos corrompidos ou nomes copiados de outros sistemas) levanta `ValueError` e, com o item 7 ainda aberto, aborta a execução.

**Evidência (banco, com rollback).** `ValueError: A string literal cannot contain NUL (0x00) characters.`

**Como corrigir.** Em `_extrair_html`, faça `texto.replace("\x00", "")`, e registre um aviso quando isso acontecer.

---

## 14. `_extrair_html` grava `bytes` como `"b'...'"` e `None` como `''`

**Problema.** `str(b"<p>x</p>")` gera a string literal `"b'<p>x</p>'"`, e é isso que fica gravado. `None` vira `''`, e aí não dá para distinguir "não coletado" de "página vazia" (o que agrava o item 11).

**Evidência (banco).** `agents_html = "b'<p>x</p>'"`.

**Como corrigir.**
```python
@staticmethod
def _extrair_html(conteudo: Any) -> str | None:
    if conteudo is None:
        return None
    if isinstance(conteudo, requests.Response):
        conteudo.encoding = conteudo.encoding or conteudo.apparent_encoding
        conteudo = conteudo.text
    elif isinstance(conteudo, (bytes, bytearray)):
        conteudo = conteudo.decode("utf-8", errors="replace")
    elif not isinstance(conteudo, str):
        raise TypeError(f"Conteúdo raw inesperado: {type(conteudo).__name__}")
    return conteudo.replace("\x00", "")
```
O cenário 11 mostrou que uma resposta sem `charset` é lida como ISO-8859-1 (`'AÃ§Ã£o PromoÃ§Ã£o'`). Hoje o Vonix envia `charset=utf-8`, então isso não acontece, mas a linha `apparent_encoding` acima protege contra uma mudança no servidor ou num proxy.

---

## 15. Filtro de filas: duplicatas, heurística frágil, URL sem escape

**Problema.**
- Filas repetidas no HTML são coletadas duas vezes (cenário 16: `['alpha', 'beta', 'alpha', 'a/b c']`), com o dobro de requisições e o upsert sobrescrevendo.
- O descarte por substring `"manual"`/prefixo `"zz"` no **id ou no nome** pode excluir clientes legítimos (por exemplo, um nome contendo "manual" no meio).
- A equipe entra crua na URL (`/admin/queue_edit/a/b%20c`, cenário 17). Um `/` no id muda o caminho.

**Ao vivo.** São 84 filas, 17 aproveitadas, sem duplicatas ou caracteres especiais hoje. O risco é futuro.

**Como corrigir.**
```python
vistos: set[str] = set()
for fila in filas:
    qid = fila["id"].strip()
    if not qid or qid in vistos:
        continue
    if re.match(r"(?i)^zz", qid) or re.search(r"(?i)\bmanual\b", fila["nome"]) or qid.lower().endswith("manual"):
        continue
    vistos.add(qid); disponiveis.append(qid)
```
Na URL, use `urllib.parse.quote(equipe, safe="")`. O ideal é ter a lista de filas **ativas** em `clientes.clientes_vonix` (já existe a coluna `ativo`) e cruzar com o Vonix, em vez de depender só de convenção de nome.

---

## 16. `TEMPO_VONIX` não é usado (sem ritmo entre requisições)

**Problema.** `.env` define `TEMPO_VONIX=2` e a versão anterior tinha `delay_segundos` e `backoff_erro_segundos`, mas o código atual não tem nenhum `sleep`. Hoje as requisições saem em rajada. O seu próprio diagnóstico mostra degradação com concorrência 4 (`timeout_leitura`).

**Como corrigir.** Volte a usar `VonixSettings.delay_segundos` entre equipes e `backoff_erro_segundos` depois de uma falha (ver o código do item 7). Com retry/backoff (item 8) e paralelismo controlado (estratégia S4), esse delay pode ficar pequeno.

---

## 17. Suíte de testes quebrada (3 de 6 módulos) e CI vermelho

**Evidência.**
```
tests/test_operadores_vonix.py    -> No module named '...Vonix.fluxo_limpeza'
tests/test_pipeline_callix.py     -> cannot import name 'Settings'
tests/test_rivex_architecture.py  -> No module named '...Vonix.cleaning_vonix' / ExecucaoVonix
3 errors during collection
```
O `pytest` é interrompido na coleta, então **nenhum** teste roda, nem os que estariam OK. O workflow `.github/workflows/ci.yml` falha em todo push.

**Como corrigir.**
1. Corrija o item 1. Isso recupera `test_pipeline_callix`.
2. Reescreva `test_operadores_vonix.py` e as partes Vonix de `test_rivex_architecture.py` para a nova API.
3. Crie `tests/test_pipeline_vonix.py` com os cenários deste relatório. Use uma `requests.Session` fake (ou o servidor local de `ataque_offline.py`) para não precisar de dependências novas:

| Teste | Garante |
|---|---|
| `test_login_invalido_levanta_erro_autenticacao` | item 5 |
| `test_sessao_expirada_faz_relogin_uma_vez` | item 5 |
| `test_http_500_vira_falha_e_nao_grava_raw` | item 6 |
| `test_falha_em_uma_equipe_nao_aborta_as_outras` | item 7 |
| `test_retry_em_503` | item 8 |
| `test_env_ausente_levanta_erro_configuracao` | item 9 |
| `test_data_ref_propagada_para_calls_e_raw` | itens 4 e 10 |
| `test_set_show_queue_antes_de_calls` | item 4 |
| `test_upsert_raw_nao_apaga_com_none` | item 11 (pode usar a técnica de rollback de `ataque_db_rollback.py` como teste de integração marcado `@pytest.mark.integration`) |
| `test_html_com_nul_e_bytes` | itens 13 e 14 |
| `test_filas_dedup_e_quote` | item 15 |
| `test_main_contrato_pipeline_protocol` | item 2 |

4. No CI, adicione `python -c "import main"` como *smoke test* antes do `pytest`.

---

## 18. README, scripts de diagnóstico e nomes de variáveis desatualizados

- O `README.md` descreve `ExecucaoVonix`, `cleaning_vonix.py` e `/admin/routes`, que não existem mais.
- `scripts/diagnostics/coleta_vonix_completa.py` lê `LINK_VONIX6` e `PASSWORD_VONIX`, enquanto o projeto usa `URL_BASE_VONIX6` e `SENHA_VONIX`. Além disso, ele **imprime a lista de cookies**.
- `diag_vonix_timeout.py` documenta o caminho `tests/diag_vonix_timeout.py`, mas o arquivo está em `scripts/diagnostics/`.
- `headers()` é passado em toda requisição embora já esteja em `session.headers` (redundante).
- `raw_vonix` (classe com nome minúsculo) foge do PEP 8; prefira `RawVonix`.

**Como corrigir.** Atualize o README junto com o item 3, padronize os nomes de variáveis em todos os scripts e remova o `print` de cookies.

---

## Estratégias de performance e robustez

Valores medidos ao vivo hoje (17 filas aproveitadas de 84):

| Etapa atual | Tempo | Bytes |
|---|---:|---:|
| POST login (segue redirect para o dashboard) | **10,01 s** | **644 KB** |
| `/admin/queues` | 0,62 s | 151 KB |
| `/admin/agents` (por equipe) | 0,82 s | 187 KB |
| `/admin/queue_edit/<equipe>` | 0,24–0,30 s | 45 KB |
| `/overview/calls` | 0,10–0,24 s | 49 KB |
| `/calls` filtrado (fluxo correto) | 0,60–1,77 s | 67–440 KB |

### S1. Coletar `/admin/agents` uma vez por execução
A página é **idêntica para todas as equipes**: a sondagem deu o mesmo md5, e no banco a coleta de hoje tem 17 linhas e **1** `agents_html` distinto. Coletar uma vez economiza cerca de 16 × 0,82 s ≈ **13 s** e cerca de 3 MB de tráfego por execução. Grave em uma tabela por execução, como `fila_vonix_raw`. Se a fonte for trocada para `/agents/calls_overview` (item 4), aplique o mesmo raciocínio: ela é filtrada pela fila selecionada, então vai uma vez por equipe, mas é leve (0,14 s).

### S2. Login sem seguir o redirect
O POST de login baixa o dashboard inteiro (644 KB, 10 s). Use `allow_redirects=False` e valide pelo `302` e pelo `Location` (sucesso: não aponta para `/login/signin`). A economia esperada é de cerca de **10 s por execução**, e o risco de estourar o timeout no login cai. Valide uma vez manualmente antes de adotar.

### S3. Reutilizar o `authenticity_token` da sessão
O `set_show_queue` exige token CSRF. Rails mantém o token estável na sessão, então pegue-o uma vez (da página de login ou de `/admin/queues`, que já é baixada) em vez de `GET /` (o dashboard de 644 KB) para cada equipe, como fazia a versão antiga. Isso evita o maior custo do fluxo antigo. Se o POST voltar para a página de login, renove o token (item 5).

### S4. Paralelismo controlado por sessão
- `queue_edit` não depende de estado de sessão e pode rodar com um `ThreadPoolExecutor(max_workers=3)` na mesma sessão.
- `/calls` depende do `set_show_queue`, que é **estado da sessão**. Para paralelizar, use **uma sessão autenticada por worker**, com no máximo 3 workers (o diagnóstico mostrou `timeout_leitura` com 4).
- Estimativa: o fluxo correto sequencial tem cerca de 4 × `/calls` + `set_show_queue` + `queue_edit` ≈ 4–6 s por equipe, ou seja, 70–100 s para 17 equipes. Com 3 sessões, fica em cerca de 30–40 s. São números estimados a partir das medições individuais, então meça depois de implementar.

### S5. Retry, backoff e circuit breaker
Itens 7 e 8: `Retry` só para GET, timeout `(5, 30)` e circuit breaker depois de N falhas consecutivas (por exemplo, 3). Isso evita martelar o Vonix quando ele está fora e encerra a execução rápido, com um resumo claro.

### S6. Armazenamento do raw
Medido no seu Postgres: um HTML de 5 MB ocupou **57 KB** (`pg_column_size`) graças à compressão TOAST, e o volume diário estimado do raw é de cerca de 4,8 MB brutos. **Não é preciso recortar o HTML.** Guarde a página inteira, que é o valor do raw. Se o Postgres for 14+, `ALTER TABLE ... ALTER COLUMN ... SET COMPRESSION lz4` acelera a escrita e a leitura. Crie uma política de retenção (por exemplo, apagar raw com mais de 90 dias) para o banco não crescer sem limite.

### S7. Transações por equipe
Hoje cada `enviar_*_raw` faz o próprio commit (2 por equipe), e o raw e a silver ficam em conexões diferentes. Faça **uma transação por equipe** (raw + silver juntos) com `conexao_rivex()`. Assim uma equipe nunca fica com raw gravado e silver faltando.

### S8. Observabilidade
- Registre por endpoint: status, tempo, bytes e se a página é de login. Os mesmos campos da sondagem já mostraram tudo o que estava escondido.
- Use o `CronometroPipelines` por etapa (login, filas, coleta, transform, load).
- Inclua no `ResumoExecucao` o número de equipes com raw inválido, para que `main.py` marque a execução como falha crítica (`exit 1`) em vez de falso sucesso.

---

## Ordem sugerida de implementação

```mermaid
flowchart LR
    A["1 Settings e contrato (itens 1, 2, 9)"] --> B["2 Validação HTTP e sessão (5, 6, 8)"]
    B --> C["3 Fluxo correto de coleta (4, 10, S1-S3)"]
    C --> D["4 Isolamento por equipe (7, 16, S5)"]
    D --> E["5 Silver: transform + load (3, 11, S7)"]
    E --> F["6 Testes e CI (17) + docs (18)"]
    F --> G["7 Paralelismo (S4) e retenção (S6)"]
```

## Restauração

Nenhum arquivo de código do repositório foi alterado durante os testes. Todo o código de ataque ficou fora do projeto (pasta `scratch` da conversa). O banco foi usado só em transação com rollback e, no fim, tinha 0 resíduos. As alterações não commitadas que já existiam (`settings.py`, `exceptions.py`, `pipeline_vonix.py`) foram preservadas, e os hashes dos arquivos foram comparados com o backup feito antes dos testes. O único arquivo novo é este relatório.
