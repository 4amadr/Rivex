from __future__ import annotations

from typing import Any
from urllib.parse import parse_qs, urlparse

import requests
from bs4 import BeautifulSoup

from src.rivex.domain.exceptions import ErroAutenticacao
from src.rivex.environments.discadores.IPBox.payloads_ipbox import (
    PAYLOAD_GET_FILAS,
    PAYLOAD_GET_USUARIOS,
    headers_api_ipbox,
    headers_ipbox,
    payload_api_chamadas,
    payload_api_periodo,
    payload_login_ipbox,
)
from src.rivex.utils.requests_utils.requests import (
    HttpRequisitions,
    validar_e_extrair_json,
    validar_resposta_http,
)


class UrlIpbox:
    def __init__(self, url_base: str):
        self.url_base = (url_base or "").rstrip("/")

    def login(self) -> str:
        return f"{self.url_base}/contech/autenticacao.php"

    def list_fila(self) -> str:
        return f"{self.url_base}/contech/listFila.php"

    def edit_fila(self, fila_id: str) -> str:
        return f"{self.url_base}/contech/editFila.php?act=alter&obj_fila_id={fila_id}"

    def list_usuario(self) -> str:
        return f"{self.url_base}/contech/listUsuario.php"

    def api_get_filas(self) -> str:
        return f"{self.url_base}/ipbox/api/getFilas"

    def api_get_ta1(self) -> str:
        return f"{self.url_base}/ipbox/api/getTA1"

    def api_get_pa1(self) -> str:
        return f"{self.url_base}/ipbox/api/getPA1"


class IpboxAuthClient:
    def __init__(
        self,
        url_base: str,
        login: str,
        senha: str,
        token: str,
        session: requests.Session | None = None,
        timeout: int = 30,
    ):
        self.urls = UrlIpbox(url_base)
        self.login = login
        self.senha = senha
        self.token = token
        self.session = session or requests.Session()
        self.http = HttpRequisitions(session=self.session, servico="ipbox", timeout=timeout)
        self._autenticado = False

    def autenticar(self) -> requests.Session:
        resposta = self.http.req_post(
            url=self.urls.login(),
            headers=headers_ipbox(),
            payload=payload_login_ipbox(self.login, self.senha),
        )
        corpo = (resposta.text or "").lower()
        if "autenticacao.php" in (resposta.url or "").lower() and "dologin" in corpo:
            raise ErroAutenticacao("Falha na autenticação do IPBox: credenciais inválidas.")
        self._autenticado = True
        return self.session

    def req_html(self, url: str, params: dict[str, Any] | None = None) -> requests.Response:
        if not self._autenticado:
            self.autenticar()
        resposta = self.http.req_get(
            url=url,
            headers=headers_ipbox(),
            payload=params or {},
        )
        if "autenticacao.php" in (resposta.url or "").lower():
            raise ErroAutenticacao("Sessão IPBox expirada ou não autenticada.")
        return validar_resposta_http(resposta, tipo_esperado="html", contexto=f"url={url}")

    def req_api(self, url: str, payload: dict[str, Any] | None = None) -> requests.Response:
        return self.http.req_post(
            url=url,
            headers=headers_api_ipbox(self.token),
            payload=payload or {},
        )

    def coletar_ids_filas(self) -> tuple[str, list[dict[str, str]]]:
        resposta = self.req_html(self.urls.list_fila(), params=PAYLOAD_GET_FILAS)
        soup = BeautifulSoup(resposta.text or "", "html.parser")
        filas: list[dict[str, str]] = []

        for linha in soup.find_all("tr", class_=["linha1", "linha2"]):
            celula_nome = linha.find("td", attrs={"nowrap": ""})
            link = linha.find("a", href=True)
            if celula_nome is None or link is None:
                continue
            fila_ids = parse_qs(urlparse(link["href"]).query).get("obj_fila_id")
            if not fila_ids:
                continue
            filas.append(
                {
                    "id_fila": fila_ids[0].strip(),
                    "nome_fila": celula_nome.get_text(" ", strip=True),
                }
            )

        return resposta.text, filas

    def fechar(self) -> None:
        self.session.close()


class ColetaHtmlIpbox:
    def __init__(self, auth_client: IpboxAuthClient):
        self.auth = auth_client
        self.urls = auth_client.urls

    def coletar_edit_fila(self, fila_id: str) -> str:
        return self.auth.req_html(self.urls.edit_fila(fila_id)).text

    def coletar_usuarios(self) -> str:
        return self.auth.req_html(self.urls.list_usuario(), params=PAYLOAD_GET_USUARIOS).text

    def coletar_por_ids(self, filas: list[dict[str, str]]) -> dict[str, dict[str, str]]:
        list_usuario_html = self.coletar_usuarios()
        coletados: dict[str, dict[str, str]] = {}

        for fila in filas:
            fila_id = fila["id_fila"]
            nome_fila = fila["nome_fila"]
            coletados[nome_fila] = {
                "id_fila": fila_id,
                "edit_fila_html": self.coletar_edit_fila(fila_id),
                "list_usuario_html": list_usuario_html,
            }

        return coletados


class ColetaApiIpbox:
    def __init__(self, auth_client: IpboxAuthClient, data_yyyymmdd: str):
        self.auth = auth_client
        self.urls = auth_client.urls
        self.data_yyyymmdd = data_yyyymmdd

    def coletar_filas(self) -> dict[str, Any]:
        url = self.urls.api_get_filas()
        resposta = self.auth.req_api(url, payload={})
        return validar_e_extrair_json(resposta, contexto=f"url={url}, endpoint=getFilas")

    def coletar_chamadas(self, operacao: str) -> dict[str, Any]:
        url = self.urls.api_get_ta1()
        resposta = self.auth.req_api(
            url,
            payload=payload_api_chamadas(self.data_yyyymmdd, operacao),
        )
        return validar_e_extrair_json(
            resposta,
            contexto=f"url={url}, endpoint=getTA1, operacao={operacao}",
        )

    def coletar_agentes(self) -> dict[str, Any]:
        url = self.urls.api_get_pa1()
        resposta = self.auth.req_api(
            url,
            payload=payload_api_periodo(self.data_yyyymmdd),
        )
        return validar_e_extrair_json(resposta, contexto=f"url={url}, endpoint=getPA1")
