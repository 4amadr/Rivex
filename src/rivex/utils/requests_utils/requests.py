from __future__ import annotations

import math
import random
import time
from typing import Any

import requests

from src.rivex.domain.exceptions import ErroAutenticacao, ErroValidacaoResposta
from src.rivex.utils.logging_config import ExtractLogger

CONTENT_TYPES_ESPERADOS: dict[str, tuple[str, ...]] = {
    "json": ("application/json", "application/vnd.api+json"),
    "html": ("text/html", "application/xhtml+xml"),
}


def normalizar_url_base(url: str) -> str:
    return (url or "").strip().strip('"').strip("'").rstrip("/")


def calcular_backoff_com_jitter(
    tentativa: int,
    backoff_base: float = 1.0,
    backoff_max: float = 60.0,
    jitter_max: float = 1.0,
    retry_after: str | None = None,
) -> float:
    """Calcula tempo de espera com backoff exponencial e jitter randômico."""
    exponencial = min(backoff_max, backoff_base * (2**tentativa))
    if retry_after is not None:
        try:
            valor_header = float(str(retry_after).strip())
            if math.isfinite(valor_header) and valor_header >= 0:
                exponencial = min(backoff_max, max(exponencial, valor_header))
        except ValueError:
            pass
    jitter = random.uniform(0.0, jitter_max) if jitter_max > 0 else 0.0
    return exponencial + jitter


def _obter_header_case_insensitive(headers: Any, nome: str) -> str:
    if not headers or not hasattr(headers, "items"):
        return ""
    alvo = nome.lower()
    for chave, valor in headers.items():
        if str(chave).lower() == alvo:
            return str(valor or "")
    return ""


def _resolver_tipos_aceitos(tipo_esperado: str | tuple[str, ...]) -> tuple[str, ...]:
    if isinstance(tipo_esperado, str):
        chave = tipo_esperado.strip().lower()
        return CONTENT_TYPES_ESPERADOS.get(chave, (chave,))
    return tuple(t.strip().lower() for t in tipo_esperado if t and t.strip())


def _is_tipo_json(tipos_aceitos: tuple[str, ...]) -> bool:
    return any("json" in t for t in tipos_aceitos)


def validar_resposta_http(
    resp: requests.Response,
    tipo_esperado: str | tuple[str, ...],
    contexto: str = "",
    permitir_colecao_vazia: bool = False,
) -> requests.Response:
    """Camada anti-corrupção obrigatória para respostas HTTP externas.

    Valida obrigatoriamente:
    1. ``status_code == 200`` (HTTP 401/403 levanta ``ErroAutenticacao``).
    2. Cabeçalho ``Content-Type`` correspondente ao tipo esperado.
    3. Payload não vazio (e JSON válido/não vazio quando o tipo esperado for JSON).
    """
    ref = f" ({contexto})" if contexto else ""
    status = getattr(resp, "status_code", None)

    if status in (401, 403):
        raise ErroAutenticacao(
            f"Acesso negado (HTTP {status}){ref}: token ou credenciais inválidos."
        )

    if status != 200:
        trecho = ""
        texto_bruto = getattr(resp, "text", None)
        if isinstance(texto_bruto, str):
            trecho = f": {texto_bruto[:200]}"
        raise ErroValidacaoResposta(
            f"Status HTTP inválido{ref}: esperado 200, recebido {status}{trecho}"
        )

    tipos_aceitos = _resolver_tipos_aceitos(tipo_esperado)
    content_type_bruto = _obter_header_case_insensitive(getattr(resp, "headers", None), "Content-Type")
    media_type = content_type_bruto.split(";", 1)[0].strip().lower()
    if not media_type or media_type not in tipos_aceitos:
        raise ErroValidacaoResposta(
            f"Content-Type inválido{ref}: esperado {tipos_aceitos}, recebido '{content_type_bruto or 'ausente'}'"
        )

    conteudo_bytes = getattr(resp, "content", None)
    texto = getattr(resp, "text", None)
    if isinstance(conteudo_bytes, (bytes, bytearray)):
        if not conteudo_bytes.strip():
            raise ErroValidacaoResposta(f"Payload vazio recebido{ref}.")
    elif isinstance(texto, str):
        if not texto.strip():
            raise ErroValidacaoResposta(f"Payload vazio recebido{ref}.")
    elif not _is_tipo_json(tipos_aceitos):
        raise ErroValidacaoResposta(f"Payload vazio ou ilegível recebido{ref}.")

    if _is_tipo_json(tipos_aceitos):
        try:
            payload = resp.json()
        except Exception as erro:
            raise ErroValidacaoResposta(f"Payload JSON inválido{ref}: {erro}") from erro
        if payload is None or payload == "" or (not permitir_colecao_vazia and payload in ({}, [])):
            raise ErroValidacaoResposta(f"Payload JSON vazio recebido{ref}.")

    return resp


def validar_e_extrair_json(resp: requests.Response, contexto: str = "") -> Any:
    """Valida a resposta HTTP via camada anti-corrupção e retorna o payload JSON."""
    validar_resposta_http(resp, tipo_esperado="json", contexto=contexto)
    return resp.json()


def validar_e_extrair_html(resp: requests.Response, contexto: str = "") -> str:
    """Valida a resposta HTTP via camada anti-corrupção e retorna o corpo HTML."""
    validar_resposta_http(resp, tipo_esperado="html", contexto=contexto)
    return resp.text


class HttpRequisitions:
    RETRY_STATUS_CODES: frozenset[int] = frozenset({429, 500, 502, 503, 504})

    def __init__(
        self,
        session: requests.Session,
        servico: str,
        timeout: int = 20,
        max_retries: int = 3,
        backoff_base: float = 1.0,
        backoff_max: float = 60.0,
        jitter_max: float = 1.0,
        retry_status_codes: frozenset[int] | None = None,
    ):
        self.servico = servico
        self.session = session
        self.timeout = timeout
        self.max_retries = max(0, int(max_retries))
        self.backoff_base = float(backoff_base)
        self.backoff_max = float(backoff_max)
        self.jitter_max = float(jitter_max)
        self.retry_status_codes = (
            retry_status_codes if retry_status_codes is not None else self.RETRY_STATUS_CODES
        )
        self._logger: ExtractLogger | None = None

    def _get_logger(self) -> ExtractLogger:
        if self._logger is None:
            self._logger = ExtractLogger(self.servico)
        return self._logger

    def _calcular_espera(self, tentativa: int, retry_after: str | None = None) -> float:
        return calcular_backoff_com_jitter(
            tentativa=tentativa,
            backoff_base=self.backoff_base,
            backoff_max=self.backoff_max,
            jitter_max=self.jitter_max,
            retry_after=retry_after,
        )

    def requisicao(
        self,
        url: str,
        method: str = "GET",
        headers: dict[str, str] | None = None,
        payload: Any = None,
    ) -> requests.Response:
        http_method = method.upper()
        kwargs: dict[str, Any] = {
            "headers": headers,
            "timeout": self.timeout,
        }
        if http_method == "GET":
            kwargs["params"] = payload
        else:
            kwargs["data"] = payload

        for tentativa in range(self.max_retries + 1):
            try:
                resp = self.session.request(method=http_method, url=url, **kwargs)
            except (requests.Timeout, requests.ConnectionError) as erro:
                if tentativa >= self.max_retries:
                    raise
                espera = self._calcular_espera(tentativa)
                self._get_logger().log_conf.log_warning(
                    f"Erro transitório ({type(erro).__name__}) em {url} "
                    f"(tentativa {tentativa + 1}/{self.max_retries}); aguardando {espera:.2f}s"
                )
                time.sleep(espera)
                continue

            if resp.status_code in self.retry_status_codes and tentativa < self.max_retries:
                retry_after = _obter_header_case_insensitive(
                    getattr(resp, "headers", None), "Retry-After"
                ) or None
                espera = self._calcular_espera(tentativa, retry_after=retry_after)
                self._get_logger().log_conf.log_warning(
                    f"HTTP {resp.status_code} em {url} "
                    f"(tentativa {tentativa + 1}/{self.max_retries}); aguardando {espera:.2f}s"
                )
                time.sleep(espera)
                continue

            return resp

        raise RuntimeError(f"Falha ao executar requisição {http_method} para {url}")

    def req_get(
        self,
        url: str,
        headers: dict[str, str] | None = None,
        payload: Any = None,
    ) -> requests.Response:
        return self.requisicao(url=url, method="GET", headers=headers, payload=payload)

    def req_post(
        self,
        url: str,
        headers: dict[str, str] | None = None,
        payload: Any = None,
    ) -> requests.Response:
        return self.requisicao(url=url, method="POST", headers=headers, payload=payload)
