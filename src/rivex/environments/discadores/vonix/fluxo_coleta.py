from __future__ import annotations

import os
import time
from datetime import date
from typing import Any

import requests
from bs4 import BeautifulSoup

from src.rivex.domain.exceptions import ErroAutenticacao
from src.rivex.domain.registros import HORA_FIM_FUNCIONAMENTO, HORA_INICIO_FUNCIONAMENTO
from src.rivex.environments.discadores.vonix.payloads_vonix import (
    headers,
    payload_de_login,
)
from src.rivex.utils.beautiful_soup_utils.login_parser import get_token_login_vonix
from src.rivex.utils.infra_utils.date_config import DateConfig
from src.rivex.utils.logging_config import ExtractLogger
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


def _extrair_erro_login_vonix(html: str, em_post_login: bool = False) -> tuple[str, str]:
    soup = BeautifulSoup(html or "", "html.parser")
    mensagens: list[str] = []
    for seletor in (".alert", ".alert-danger", ".error", ".flash", "#error", "p.error", "div.notice", "span.error"):
        for el in soup.select(seletor):
            txt = " ".join(el.get_text(" ", strip=True).split())
            if txt and txt not in mensagens:
                mensagens.append(txt)

    mensagem = " | ".join(mensagens) if mensagens else "resposta retornou tela de login"
    msg_lower = mensagem.lower()

    if any(k in msg_lower for k in ("authenticity", "csrf", "token", "sessão expirad", "sessao expirad", "expirad")):
        motivo = "expiracao_token"
    elif any(k in msg_lower for k in ("inválid", "invalid", "incorret", "usuário", "usuario", "senha", "credencia")):
        motivo = "credenciais_invalidas"
    elif em_post_login:
        motivo = "credenciais_invalidas"
    else:
        motivo = "expiracao_token"
    return motivo, mensagem


def _garantir_sessao_autenticada(
    resp: requests.Response,
    contexto: str = "",
    extract_log: ExtractLogger | None = None,
    em_post_login: bool = False,
) -> requests.Response:
    url_final = str(getattr(resp, "url", "") or "").lower()
    corpo = str(getattr(resp, "text", "") or "")
    corpo_lower = corpo.lower()
    eh_pagina_login = "/login/signin" in url_final or (
        'action="/login/signin"' in corpo_lower and 'name="password"' in corpo_lower
    )
    if eh_pagina_login:
        motivo, mensagem = _extrair_erro_login_vonix(corpo, em_post_login=em_post_login)
        ref = f" ({contexto})" if contexto else ""
        erro_msg = f"Falha de autenticação no Vonix [{motivo}]{ref}: {mensagem}"
        log = extract_log or ExtractLogger("vonix")
        log.log_conf.log_erro(
            "VONIX_LOGIN_ERROR",
            erro=erro_msg,
            contexto={
                "motivo": motivo,
                "erro_mostrado": mensagem,
                "status_code": getattr(resp, "status_code", None),
                "contexto": contexto,
            },
        )
        raise ErroAutenticacao(erro_msg)
    return resp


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


class ConfigVonix:
    def __init__(self, url_base: str, session: requests.Session | None = None):
        self.url_base = (url_base or "").rstrip("/")
        self.session = session or requests.Session()
        self.session.headers.update(headers())
        self.url = GerarUrlVonix(self.url_base)
        self.http_requisitions = HttpRequisitions(self.session, servico="vonix", timeout=60)
        self.extract_log = ExtractLogger("vonix")
        self._autenticado = False
        self.raw_login_fases: list[dict[str, Any]] = []

    def autenticar(self) -> None:
        self._autenticado = False
        self.raw_login_fases = []
        url_login = self.url._url_login()
        resp_login = self.http_requisitions.req_get(
            url=url_login,
            headers=headers(),
            payload={},
        )
        validar_resposta_http(resp_login, tipo_esperado="html", contexto=f"url={url_login}")
        try:
            token = get_token_login_vonix(resp_login)
        except Exception as erro:
            self.raw_login_fases.append(
                {
                    "fase": "get_login",
                    "status_code": getattr(resp_login, "status_code", None),
                    "token_encontrado": False,
                    "motivo": "expiracao_token",
                    "raw": getattr(resp_login, "text", ""),
                }
            )
            self.extract_log.log_conf.log_erro(
                "VONIX_LOGIN_ERROR",
                erro=erro,
                contexto={
                    "motivo": "expiracao_token",
                    "erro_mostrado": str(erro),
                    "status_code": getattr(resp_login, "status_code", None),
                    "fase": "get_login",
                },
            )
            raise ErroAutenticacao(f"Falha de autenticação no Vonix [expiracao_token]: {erro}") from erro

        self.raw_login_fases.append(
            {
                "fase": "get_login",
                "status_code": getattr(resp_login, "status_code", None),
                "token_encontrado": bool(token),
                "motivo": "ok",
                "raw": getattr(resp_login, "text", ""),
            }
        )

        resp_post = self.http_requisitions.req_post(
            url=url_login,
            headers=headers(),
            payload=payload_de_login(token=token),
        )
        validar_resposta_http(resp_post, tipo_esperado="html", contexto=f"url={url_login}")
        try:
            _garantir_sessao_autenticada(
                resp_post,
                contexto=f"url={url_login}",
                extract_log=self.extract_log,
                em_post_login=True,
            )
        except ErroAutenticacao as erro:
            motivo, _ = _extrair_erro_login_vonix(getattr(resp_post, "text", ""), em_post_login=True)
            self.raw_login_fases.append(
                {
                    "fase": "post_login",
                    "status_code": getattr(resp_post, "status_code", None),
                    "token_encontrado": bool(token),
                    "motivo": motivo,
                    "raw": getattr(resp_post, "text", ""),
                }
            )
            raise

        self.raw_login_fases.append(
            {
                "fase": "post_login",
                "status_code": getattr(resp_post, "status_code", None),
                "token_encontrado": bool(token),
                "motivo": "ok",
                "raw": getattr(resp_post, "text", ""),
            }
        )
        self._autenticado = True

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
        try:
            return _garantir_sessao_autenticada(resp, contexto=f"url={url}", extract_log=self.extract_log)
        except ErroAutenticacao:
            self._autenticado = False
            raise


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
        validar_resposta_http(resp, tipo_esperado="html", contexto=f"url={url}")
        return _garantir_sessao_autenticada(resp, contexto=f"url={url}")

    def _get_desempenho(self, equipe: str) -> requests.Response:
        url = self.url._url_get_desempenho(equipe)
        resp = self.http_requisitions.req_get(
            url=url,
            headers=headers(),
            payload={},
        )
        validar_resposta_http(resp, tipo_esperado="html", contexto=f"url={url}")
        return _garantir_sessao_autenticada(resp, contexto=f"url={url}")

    @staticmethod
    def _montar_params_chamadas(
        equipe: str | None,
        data_ref: date,
        status_select: str = "",
        directions: tuple[str, ...] = ("AUTO",),
        to_csv: bool = False,
        start_time: str = "00:00:00",
        end_time: str = "23:59:59",
    ) -> list[tuple[str, str]]:
        data_br = data_ref.strftime("%d/%m/%Y")
        params: list[tuple[str, str]] = [
            ("interval[select]", "custom"),
            ("interval[start_date]", data_br),
            ("interval[start_time]", start_time),
            ("interval[end_date]", data_br),
            ("interval[end_time]", end_time),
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
        validar_resposta_http(
            resp,
            tipo_esperado="html",
            contexto=f"url={url} equipe={equipe or 'ALL'} data={data_ref} status={status_select or 'all'}",
        )
        return _garantir_sessao_autenticada(
            resp,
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
        _garantir_sessao_autenticada(
            resp,
            contexto=f"url={url} equipe={equipe or 'ALL'} data={ref_data} to_csv=1",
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

    def get_chamadas_por_hora(
        self,
        equipe: str | None = None,
        data_ref: date | None = None,
        hora_inicio: int = HORA_INICIO_FUNCIONAMENTO,
        hora_fim: int = HORA_FIM_FUNCIONAMENTO,
    ) -> requests.Response:
        """Exporta CSV de chamadas automáticas filtradas na janela horária (09:00:00–17:59:59)."""
        if not self.config_vonix._autenticado:
            self.config_vonix.autenticar()
        ref_data = data_ref or DateConfig.ontem()
        url = self.url._url_get_chamadas()
        start_time = f"{hora_inicio:02d}:00:00"
        end_time = f"{hora_fim - 1:02d}:59:59"
        params = self._montar_params_chamadas(
            equipe=equipe,
            data_ref=ref_data,
            status_select="",
            directions=("AUTO",),
            to_csv=True,
            start_time=start_time,
            end_time=end_time,
        )
        resp = self.http_requisitions.req_get(
            url=url,
            headers=headers(),
            payload=params,
        )
        _garantir_sessao_autenticada(
            resp,
            contexto=f"url={url} equipe={equipe or 'ALL'} data={ref_data} {start_time}-{end_time} to_csv=1",
        )
        return validar_resposta_http(
            resp,
            tipo_esperado=(
                "text/csv",
                "application/vnd.ms-excel",
                "text/plain",
                "application/octet-stream",
            ),
            contexto=f"url={url} equipe={equipe or 'ALL'} data={ref_data} {start_time}-{end_time} to_csv=1",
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
