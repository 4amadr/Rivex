from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date
from typing import Any, Optional

import requests

from src.rivex.config.settings import CredenciaisTrello
from src.rivex.domain.exceptions import ErroConfiguracao, ErroValidacaoResposta
from src.rivex.utils.logging_config import ExtractLogger
from src.rivex.utils.requests_utils.requests import (
    HttpRequisitions,
    normalizar_url_base,
    validar_resposta_http,
)

CAMPOS_LISTA_TRELLO = "id,name,pos,closed"
CAMPOS_CARD_TRELLO = "id,name,desc,idList,labels,dateLastActivity,closed,shortUrl"


@dataclass(frozen=True)
class ResultadoColetaTrello:
    data_referencia: date
    board_id: str
    listas: list[dict[str, Any]] = field(default_factory=list)
    cards: list[dict[str, Any]] = field(default_factory=list)


def montar_url_trello(url_base: str, caminho: str) -> str:
    base = normalizar_url_base(url_base or "https://api.trello.com/1")
    sufixo = caminho if caminho.startswith("/") else f"/{caminho}"
    return f"{base}{sufixo}"


def validar_credenciais_trello(credenciais: CredenciaisTrello) -> None:
    if not credenciais.api_key or not credenciais.token:
        raise ErroConfiguracao(
            "Variáveis TRELLO_API_KEY e/ou TRELLO_TOKEN não configuradas no ambiente (.env)."
        )
    if not credenciais.board_id:
        raise ErroConfiguracao("Variável TRELLO_BOARD_ID não configurada no ambiente (.env).")


def _extrair_json_lista(resp: requests.Response, contexto: str) -> list[dict[str, Any]]:
    validar_resposta_http(resp, tipo_esperado="json", contexto=contexto, permitir_colecao_vazia=True)
    try:
        dados = resp.json()
    except Exception as erro:
        raise ErroValidacaoResposta(f"JSON inválido em {contexto}: {erro}") from erro
    if not isinstance(dados, list):
        raise ErroValidacaoResposta(f"Esperada lista JSON em {contexto}, recebido {type(dados).__name__}.")
    return dados


def coletar_listas_trello(
    http_client: HttpRequisitions,
    credenciais: CredenciaisTrello,
    extract_log: Optional[ExtractLogger] = None,
) -> list[dict[str, Any]]:
    log = extract_log or ExtractLogger("administrativo")
    url = montar_url_trello(credenciais.url_base, f"/boards/{credenciais.board_id}/lists")
    params = {
        "key": credenciais.api_key,
        "token": credenciais.token,
        "filter": "open",
        "fields": CAMPOS_LISTA_TRELLO,
    }
    resp = http_client.req_get(url, payload=params)
    listas = _extrair_json_lista(resp, contexto="trello:boards/lists")
    log.registrar_requisicao(
        url=url,
        status_code=resp.status_code,
        payload={"filter": "open", "fields": CAMPOS_LISTA_TRELLO},
        metodo="GET",
    )
    return listas


def coletar_cards_board_trello(
    http_client: HttpRequisitions,
    credenciais: CredenciaisTrello,
    extract_log: Optional[ExtractLogger] = None,
) -> list[dict[str, Any]]:
    log = extract_log or ExtractLogger("administrativo")
    url = montar_url_trello(credenciais.url_base, f"/boards/{credenciais.board_id}/cards/open")
    params = {
        "key": credenciais.api_key,
        "token": credenciais.token,
        "fields": CAMPOS_CARD_TRELLO,
    }
    resp = http_client.req_get(url, payload=params)
    cards = _extrair_json_lista(resp, contexto="trello:boards/cards/open")
    log.registrar_requisicao(
        url=url,
        status_code=resp.status_code,
        payload={"fields": CAMPOS_CARD_TRELLO},
        metodo="GET",
    )
    return cards


def coletar_dados_trello_administrativo(
    data_ref: date | None = None,
    credenciais: Optional[CredenciaisTrello] = None,
) -> ResultadoColetaTrello:
    data_alvo = data_ref or date.today()
    creds = credenciais or CredenciaisTrello()
    validar_credenciais_trello(creds)
    extract_log = ExtractLogger("administrativo")

    session = requests.Session()
    http_client = HttpRequisitions(session=session, servico="administrativo", timeout=30, max_retries=3)

    try:
        listas = coletar_listas_trello(http_client, creds, extract_log=extract_log)
        cards = coletar_cards_board_trello(http_client, creds, extract_log=extract_log)
    finally:
        session.close()

    return ResultadoColetaTrello(
        data_referencia=data_alvo,
        board_id=creds.board_id,
        listas=listas,
        cards=cards,
    )
