from __future__ import annotations

import requests
from bs4 import BeautifulSoup

from src.rivex.environments.discadores.vonix.payloads_vonix import (
    headers,
    payload_de_login,
)
from src.rivex.utils.beautiful_soup_utils.login_parser import get_token_login_vonix
from src.rivex.utils.requests_utils.requests import (
    HttpRequisitions,
    validar_resposta_http,
)


class GerarUrlVonix:
    def __init__(self, url_base: str):
        self.url_base = (url_base or "").rstrip("/")

    def _url_login(self) -> str:
        return f"{self.url_base}/login/signin"

    def _url_set_show_queue(self) -> str:
        return f"{self.url_base}/login/set_show_queue"

    def _url_get_filas(self) -> str:
        return f"{self.url_base}/admin/queues"

    def _url_get_agentes_ativos(self, equipe: str | None = None) -> str:
        if equipe:
            return f"{self.url_base}/admin/agents/{equipe}"
        return f"{self.url_base}/admin/agents"

    def _url_get_desempenho(self, equipe: str) -> str:
        return f"{self.url_base}/admin/queue_edit/{equipe}"

    def _url_get_chamadas(self) -> str:
        return f"{self.url_base}/overview/calls"

    def _url_get_chamadas_agentes(self) -> str:
        return f"{self.url_base}/overview/agents"


class ConfigVonix:
    def __init__(self, url_base: str, session: requests.Session | None = None):
        self.url_base = (url_base or "").rstrip("/")
        self.session = session or requests.Session()
        self.session.headers.update(headers())
        self.url = GerarUrlVonix(self.url_base)
        self.http_requisitions = HttpRequisitions(self.session, servico="vonix", timeout=60)
        self._autenticado = False
        self._authenticity_token: str | None = None

    def _extrair_csrf_token(self, resp: requests.Response) -> str | None:
        soup = BeautifulSoup(resp.text or "", "html.parser")
        inp = soup.find("input", attrs={"name": "authenticity_token"})
        if inp and inp.get("value"):
            return str(inp["value"])
        return None

    def autenticar(self) -> None:
        resp_login = self.http_requisitions.req_get(
            url=self.url._url_login(),
            headers=headers(),
            payload={},
        )
        validar_resposta_http(resp_login, tipo_esperado="html", contexto=f"url={self.url._url_login()}")
        token = get_token_login_vonix(resp_login)
        resp_post = self.http_requisitions.req_post(
            url=self.url._url_login(),
            headers=headers(),
            payload=payload_de_login(token=token),
        )
        validar_resposta_http(resp_post, tipo_esperado="html", contexto=f"url={self.url._url_login()}")
        self._autenticado = True
        self._authenticity_token = self._extrair_csrf_token(resp_post) or token

    def fluxo_fila(self) -> requests.Response:
        if not self._autenticado:
            self.autenticar()
        url = self.url._url_get_filas()
        resp = self.http_requisitions.req_get(
            url=url,
            headers=headers(),
            payload={},
        )
        validar_resposta_http(resp, tipo_esperado="html", contexto=f"url={url}")
        self._authenticity_token = self._extrair_csrf_token(resp) or self._authenticity_token
        return resp


class GetDadosVonix:
    def __init__(self, url_base: str, session: requests.Session | None = None):
        self.url_base = (url_base or "").rstrip("/")
        self.session = session or requests.Session()
        self.config_vonix = ConfigVonix(self.url_base, session=self.session)
        self.url = self.config_vonix.url
        self.http_requisitions = self.config_vonix.http_requisitions

    def _get_agentes_ativos(self, equipe: str | None = None) -> requests.Response:
        url = self.url._url_get_agentes_ativos(equipe)
        resp = self.http_requisitions.req_get(
            url=url,
            headers=headers(),
            payload={},
        )
        return validar_resposta_http(resp, tipo_esperado="html", contexto=f"url={url}")

    def coletar_operadores_ativos(self, equipe: str | None = None) -> requests.Response:
        """Coleta o HTML de operadores ativos do Vonix (``/admin/agents``)."""
        if not self.config_vonix._autenticado:
            self.config_vonix.autenticar()
        return self._get_agentes_ativos(equipe)

    def _get_desempenho(self, equipe: str) -> requests.Response:
        url = self.url._url_get_desempenho(equipe)
        resp = self.http_requisitions.req_get(
            url=url,
            headers=headers(),
            payload={},
        )
        return validar_resposta_http(resp, tipo_esperado="html", contexto=f"url={url}")

    def _post_set_show_queue(self, equipe: str, return_to: str, referer: str) -> requests.Response:
        if not self.config_vonix._authenticity_token:
            self.config_vonix.fluxo_fila()
        post_headers = headers()
        post_headers["Content-Type"] = "application/x-www-form-urlencoded"
        post_headers["Referer"] = referer
        post_headers["Origin"] = self.url_base
        url = self.url._url_set_show_queue()
        resp = self.http_requisitions.req_post(
            url=url,
            headers=post_headers,
            payload=[
                ("authenticity_token", self.config_vonix._authenticity_token or ""),
                ("return_to", return_to),
                ("queue_id[]", equipe),
            ],
        )
        return validar_resposta_http(resp, tipo_esperado="html", contexto=f"url={url}")

    def _get_chamadas(self, equipe: str | None = None) -> requests.Response:
        if equipe:
            return self._post_set_show_queue(
                equipe=equipe,
                return_to="/overview/calls",
                referer=self.url._url_get_chamadas(),
            )
        url = self.url._url_get_chamadas()
        resp = self.http_requisitions.req_get(
            url=url,
            headers=headers(),
            payload={},
        )
        return validar_resposta_http(resp, tipo_esperado="html", contexto=f"url={url}")

    def _get_chamadas_agentes(self, equipe: str | None = None) -> requests.Response:
        if equipe:
            return self._post_set_show_queue(
                equipe=equipe,
                return_to="/overview/agents",
                referer=self.url._url_get_chamadas_agentes(),
            )
        url = self.url._url_get_chamadas_agentes()
        resp = self.http_requisitions.req_get(
            url=url,
            headers=headers(),
            payload={},
        )
        return validar_resposta_http(resp, tipo_esperado="html", contexto=f"url={url}")

    def get_dados(self, equipe: str) -> dict[str, requests.Response]:
        if not self.config_vonix._autenticado:
            self.config_vonix.autenticar()

        return {
            "agents": self._get_agentes_ativos(equipe),
            "queue_edit": self._get_desempenho(equipe),
            "calls": self._get_chamadas(equipe),
            "agents_calls": self._get_chamadas_agentes(equipe),
        }
