from __future__ import annotations

import os
import time
from datetime import date

import requests
from bs4 import BeautifulSoup

from src.rivex.environments.discadores.vonix.payloads_vonix import (
    headers,
    payload_de_login,
)
from src.rivex.utils.beautiful_soup_utils.login_parser import get_token_login_vonix
from src.rivex.utils.infra_utils.date_config import DateConfig
from src.rivex.utils.requests_utils.requests import (
    HttpRequisitions,
    validar_resposta_http,
)

STATUS_CHAMADAS_VONIX: tuple[tuple[str, str], ...] = (
    ("totais", ""),
    ("aceitas", "completed"),
    ("recusadas", "discard"),
    ("abandonadas", "abandon"),
)


def _carregar_tempo_vonix() -> float:
    bruto = (os.getenv("TEMPO_VONIX") or "").strip().replace(",", ".")
    try:
        valor = float(bruto)
        return max(0.0, valor)
    except ValueError:
        return 1.5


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
        return f"{self.url_base}/calls"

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
    def __init__(
        self,
        url_base: str,
        session: requests.Session | None = None,
        pausa_requisicoes: float | None = None,
        pausa_entre_filas: float | None = None,
    ):
        self.url_base = (url_base or "").rstrip("/")
        self.session = session or requests.Session()
        self.config_vonix = ConfigVonix(self.url_base, session=self.session)
        self.url = self.config_vonix.url
        self.http_requisitions = self.config_vonix.http_requisitions
        tempo_base = _carregar_tempo_vonix()
        self.pausa_requisicoes = (
            max(0.0, float(pausa_requisicoes))
            if pausa_requisicoes is not None
            else max(0.5, tempo_base / 2.0)
        )
        self.pausa_entre_filas = (
            max(0.0, float(pausa_entre_filas))
            if pausa_entre_filas is not None
            else tempo_base
        )

    def _aguardar(self, segundos: float) -> None:
        if segundos > 0:
            time.sleep(segundos)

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

    @staticmethod
    def _montar_params_chamadas(
        equipe: str | None,
        data_ref: date,
        status_select: str = "",
        directions: tuple[str, ...] = ("AUTO",),
        to_csv: bool = False,
    ) -> list[tuple[str, str]]:
        data_br = data_ref.strftime("%d/%m/%Y")
        params: list[tuple[str, str]] = [
            ("interval[select]", "custom"),
            ("interval[start_date]", data_br),
            ("interval[start_time]", "00:00:00"),
            ("interval[end_date]", data_br),
            ("interval[end_time]", "23:59:59"),
            ("terminal", ""),
            ("agent", ""),
            ("queue[direction]", equipe or "ALL"),
            ("sort", ""),
            ("to_excel", "0"),
            ("to_csv", "1" if to_csv else "0"),
            ("locality", ""),
            ("call_type_id", ""),
            ("carrier_id", ""),
            ("trunking_id", ""),
        ]
        for direction in directions:
            params.append(("directions[]", direction))
        params.extend(
            [
                ("waits", "Igual"),
                ("call_waiting", ""),
                ("duration", "Igual"),
                ("duration_call", ""),
                ("status[select]", status_select),
                ("substatus[select]", ""),
            ]
        )
        return params

    def _get_chamadas_por_status(
        self,
        equipe: str | None,
        data_ref: date,
        status_select: str = "",
    ) -> requests.Response:
        url = self.url._url_get_chamadas()
        params = self._montar_params_chamadas(
            equipe=equipe,
            data_ref=data_ref,
            status_select=status_select,
        )
        resp = self.http_requisitions.req_get(
            url=url,
            headers=headers(),
            payload=params,
        )
        return validar_resposta_http(
            resp,
            tipo_esperado="html",
            contexto=f"url={url} equipe={equipe or 'ALL'} data={data_ref} status={status_select or 'all'}",
        )

    def _get_chamadas(
        self,
        equipe: str | None = None,
        data_ref: date | None = None,
    ) -> dict[str, requests.Response]:
        ref_data = data_ref or DateConfig.ontem()
        respostas: dict[str, requests.Response] = {}
        for idx, (chave, status_select) in enumerate(STATUS_CHAMADAS_VONIX):
            if idx > 0:
                self._aguardar(self.pausa_requisicoes)
            respostas[chave] = self._get_chamadas_por_status(
                equipe=equipe,
                data_ref=ref_data,
                status_select=status_select,
            )
        return respostas

    def _get_chamadas_agentes(
        self,
        equipe: str | None = None,
        data_ref: date | None = None,
    ) -> requests.Response:
        ref_data = data_ref or DateConfig.ontem()
        url = self.url._url_get_chamadas()
        params = self._montar_params_chamadas(
            equipe=equipe,
            data_ref=ref_data,
            status_select="completed",
            directions=("IN", "OUT", "AUTO"),
            to_csv=True,
        )
        resp = self.http_requisitions.req_get(
            url=url,
            headers=headers(),
            payload=params,
        )
        return validar_resposta_http(
            resp,
            tipo_esperado=(
                "text/csv",
                "application/vnd.ms-excel",
                "text/plain",
                "application/octet-stream",
            ),
            contexto=f"url={url} equipe={equipe or 'ALL'} data={ref_data} to_csv=1",
        )

    def get_dados(
        self,
        equipe: str,
        data_ref: date | None = None,
    ) -> dict[str, requests.Response | dict[str, requests.Response]]:
        if not self.config_vonix._autenticado:
            self.config_vonix.autenticar()

        agents = self._get_agentes_ativos(equipe)
        self._aguardar(self.pausa_requisicoes)
        queue_edit = self._get_desempenho(equipe)
        self._aguardar(self.pausa_requisicoes)
        calls = self._get_chamadas(equipe, data_ref=data_ref)
        self._aguardar(self.pausa_requisicoes)
        agents_calls = self._get_chamadas_agentes(equipe, data_ref=data_ref)

        return {
            "agents": agents,
            "queue_edit": queue_edit,
            "calls": calls,
            "agents_calls": agents_calls,
        }
