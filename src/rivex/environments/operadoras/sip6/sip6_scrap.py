from __future__ import annotations

import time
from dataclasses import dataclass, field
from datetime import date
from typing import Any, Optional

import requests

from src.rivex.config.settings import CredenciaisPentagono, CredenciaisVenditore, DatabaseSettings
from src.rivex.database.database_raw.raw_data import enviar_sip6_raw
from src.rivex.domain.exceptions import (
    ErroAutenticacao,
    ErroConfiguracao,
    ErroValidacaoResposta,
)
from src.rivex.utils.beautiful_soup_utils.beautiful_soup_utils import parsear_html
from src.rivex.utils.infra_utils.date_config import DateConfig
from src.rivex.utils.logging_config import ExtractLogger
from src.rivex.utils.requests_utils.requests import (
    HttpRequisitions,
    normalizar_url_base,
    validar_e_extrair_html,
    validar_resposta_http,
)

ENDPOINTS_SIP6: dict[str, str] = {
    "validate": "/security/validate",
    "redirect": "/security/redirect",
    "relatorio_data": "/relatorioAgrupadoLinhas/data",
    "logout": "/security/logout",
}
ENDPOINTS_VENDITORE = ENDPOINTS_SIP6

TIPOS_CHAMADA_VALIDOS: frozenset[str] = frozenset({"0", "fn", "cn", "fi", "ci"})
MAX_DIAS_PERIODO_SIP6 = 15
MAX_PAGINAS_SIP6 = 50
MAX_DIAS_PERIODO_VENDITORE = MAX_DIAS_PERIODO_SIP6
MAX_PAGINAS_VENDITORE = MAX_PAGINAS_SIP6
_USER_AGENT = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
    "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"
)


@dataclass(frozen=True)
class FiltroRelatorioSip6:
    data_inicio: date
    data_fim: date | None = None
    tipo_chamada: str = "0"
    filtro: str = ""

    @property
    def fim_efetivo(self) -> date:
        return self.data_fim or self.data_inicio


FiltroRelatorioVenditore = FiltroRelatorioSip6


@dataclass(frozen=True)
class ResultadoColetaSip6:
    data_referencia: date
    paginas_html: list[dict[str, Any]] = field(default_factory=list)
    entities_raw: list[str] = field(default_factory=list)
    sem_registros: bool = False
    operadora: str = "venditore"


ResultadoColetaVenditore = ResultadoColetaSip6


def montar_url_sip6(url_base: str, rota: str, operadora: str = "sip6") -> str:
    base = normalizar_url_base(url_base)
    if not base:
        raise ErroConfiguracao(f"Variável URL da operadora '{operadora}' não configurada.")
    caminho = ENDPOINTS_SIP6.get(rota, rota)
    return f"{base}{caminho if caminho.startswith('/') else f'/{caminho}'}"


montar_url_venditore = montar_url_sip6


def headers_sip6(xhr: bool = False) -> dict[str, str]:
    headers = {"User-Agent": _USER_AGENT}
    if xhr:
        headers["X-Requested-With"] = "XMLHttpRequest"
    return headers


headers_venditore = headers_sip6


def validar_periodo_sip6(data_inicio: date, data_fim: date) -> None:
    if data_fim < data_inicio:
        raise ValueError(f"Data final ({data_fim}) anterior à data inicial ({data_inicio}).")
    if (data_fim - data_inicio).days > MAX_DIAS_PERIODO_SIP6:
        raise ValueError(
            f"Período excede o limite máximo de {MAX_DIAS_PERIODO_SIP6} dias do portal SIP6."
        )


validar_periodo_venditore = validar_periodo_sip6


def montar_filtros_relatorio(
    filtro_relatorio: FiltroRelatorioSip6,
    pagina: int = 1,
) -> dict[str, str]:
    validar_periodo_sip6(filtro_relatorio.data_inicio, filtro_relatorio.fim_efetivo)

    tipo = (filtro_relatorio.tipo_chamada or "0").strip()
    if tipo not in TIPOS_CHAMADA_VALIDOS:
        raise ValueError(
            f"Tipo de chamada '{tipo}' inválido. Aceitos: {sorted(TIPOS_CHAMADA_VALIDOS)}."
        )
    if pagina < 1:
        raise ValueError("Número da página deve ser >= 1.")

    # NextRouter exige txtTipo=0; omitir o campo faz o servidor responder sem registros.
    params = {
        "txtDataI": filtro_relatorio.data_inicio.strftime("%d/%m/%Y"),
        "txtDataF": filtro_relatorio.fim_efetivo.strftime("%d/%m/%Y"),
        "txtTipo": tipo,
        "PAGE": str(pagina),
    }
    filtro_limpo = (filtro_relatorio.filtro or "").strip()
    if filtro_limpo:
        params["txtFiltro"] = filtro_limpo
    return params


def autenticar_sip6(
    http_client: HttpRequisitions,
    credenciais: Any,
    extract_log: Optional[ExtractLogger] = None,
    operadora: str = "venditore",
) -> None:
    if not getattr(credenciais, "usuario", "") or not getattr(credenciais, "senha", ""):
        raise ErroConfiguracao(f"Credenciais de login/senha da operadora '{operadora}' não configuradas.")

    log = extract_log or ExtractLogger(operadora)
    url_validate = montar_url_sip6(credenciais.url_base, "validate", operadora=operadora)
    headers_xhr = headers_sip6(xhr=True)
    payload_validate = {
        "action": "login",
        "username": credenciais.usuario,
        "password": credenciais.senha,
    }

    resp_validate = http_client.req_post(url_validate, headers=headers_xhr, payload=payload_validate)
    # NextRouter responde JSON em /security/validate com Content-Type text/html.
    validar_resposta_http(
        resp_validate,
        tipo_esperado=("application/json", "text/html"),
        contexto=f"{operadora}:security/validate",
    )
    try:
        dados_auth = resp_validate.json()
    except Exception as erro:
        raise ErroValidacaoResposta(f"JSON inválido em /security/validate ({operadora}): {erro}") from erro

    log.registrar_requisicao(
        url=url_validate,
        status_code=resp_validate.status_code,
        headers=headers_xhr,
        payload=payload_validate,
        metodo="POST",
    )

    if isinstance(dados_auth, dict) and dados_auth.get("require_2fa"):
        raise ErroAutenticacao(f"Portal {operadora} exigiu 2FA (OTP), não suportado no coletor.")
    if not isinstance(dados_auth, dict) or dados_auth.get("error") or not dados_auth.get("logged"):
        msg = dados_auth.get("msg") if isinstance(dados_auth, dict) else str(dados_auth)
        raise ErroAutenticacao(f"Falha ao autenticar na {operadora}: {msg or 'credenciais inválidas'}")

    # Sem POST /security/redirect o backend nega acesso aos módulos mesmo com cookie válido.
    url_redirect = montar_url_sip6(credenciais.url_base, "redirect", operadora=operadora)
    headers_std = headers_sip6(xhr=False)
    payload_redirect = {"action": "LOGIN"}
    resp_redirect = http_client.req_post(url_redirect, headers=headers_std, payload=payload_redirect)
    validar_resposta_http(resp_redirect, tipo_esperado="html", contexto=f"{operadora}:security/redirect")
    log.registrar_requisicao(
        url=url_redirect,
        status_code=resp_redirect.status_code,
        headers=headers_std,
        payload=payload_redirect,
        metodo="POST",
    )


autenticar_venditore = autenticar_sip6


def encerrar_sessao_sip6(http_client: HttpRequisitions, url_base: str, operadora: str = "sip6") -> None:
    try:
        http_client.req_get(montar_url_sip6(url_base, "logout", operadora=operadora), headers=headers_sip6())
    except Exception:
        pass


encerrar_sessao_venditore = encerrar_sessao_sip6


def classificar_resposta_relatorio(html: str) -> tuple[str, str]:
    soup = parsear_html(html)
    if soup.select_one("table#tblMain") is not None:
        return "ok", ""

    alerta_perigo = soup.select_one(".alert-danger")
    if alerta_perigo is not None:
        texto = " ".join(alerta_perigo.get_text(" ", strip=True).split())
        return ("permissao_negada" if "permiss" in texto.lower() else "invalido"), texto

    alerta_aviso = soup.select_one(".alert-warning")
    if alerta_aviso is not None:
        texto = " ".join(alerta_aviso.get_text(" ", strip=True).split())
        texto_lower = texto.lower()
        if "nenhum registro" in texto_lower:
            return "sem_registros", texto
        if "período máximo" in texto_lower or "periodo maximo" in texto_lower:
            return "periodo_excedido", texto
        return "invalido", texto

    return "invalido", "Resposta HTML não contém table#tblMain nem alerta reconhecido."


def extrair_paginas_disponiveis(html: str) -> list[int]:
    soup = parsear_html(html)
    paginas = {
        int(bruto)
        for item in soup.select("li.page_jump[data-page]")
        if (bruto := str(item.get("data-page") or "").strip()).isdigit() and int(bruto) >= 1
    }
    return sorted(paginas)


def _requisitar_pagina(
    http_client: HttpRequisitions,
    url_relatorio: str,
    params: dict[str, str],
    extract_log: ExtractLogger,
    operadora: str = "venditore",
) -> tuple[str, str, str]:
    headers_xhr = headers_sip6(xhr=True)
    resp = http_client.req_get(url_relatorio, headers=headers_xhr, payload=params)
    html = validar_e_extrair_html(resp, contexto=f"{operadora}:relatorioAgrupadoLinhas/data")
    extract_log.registrar_requisicao(
        url=url_relatorio,
        status_code=resp.status_code,
        headers=headers_xhr,
        payload=params,
        metodo="GET",
    )
    status, detalhe = classificar_resposta_relatorio(html)
    return html, status, detalhe


def coletar_relatorio_sip6(
    http_client: HttpRequisitions,
    credenciais: Any,
    filtro_relatorio: FiltroRelatorioSip6,
    pausa_entre_paginas: float = 0.3,
    extract_log: Optional[ExtractLogger] = None,
    operadora: str = "venditore",
) -> tuple[list[dict[str, Any]], bool]:
    log = extract_log or ExtractLogger(operadora)
    url_relatorio = montar_url_sip6(credenciais.url_base, "relatorio_data", operadora=operadora)

    paginas_coletadas: list[dict[str, Any]] = []
    paginas_visitadas: set[int] = set()
    fila_paginas: list[int] = [1]
    reautenticou = False

    while fila_paginas:
        pagina = fila_paginas.pop(0)
        if pagina in paginas_visitadas:
            continue
        if len(paginas_visitadas) >= MAX_PAGINAS_SIP6:
            raise ErroValidacaoResposta(
                f"Limite de segurança de {MAX_PAGINAS_SIP6} páginas atingido na {operadora}."
            )

        params = montar_filtros_relatorio(filtro_relatorio, pagina=pagina)
        html, status, detalhe = _requisitar_pagina(
            http_client, url_relatorio, params, log, operadora=operadora
        )

        if status == "permissao_negada" and not reautenticou:
            reautenticou = True
            autenticar_sip6(http_client, credenciais, extract_log=log, operadora=operadora)
            html, status, detalhe = _requisitar_pagina(
                http_client, url_relatorio, params, log, operadora=operadora
            )

        if status == "permissao_negada":
            raise ErroAutenticacao(f"Permissão negada na {operadora}: {detalhe}")
        if status == "periodo_excedido":
            raise ErroValidacaoResposta(f"Período recusado pela {operadora}: {detalhe}")
        if status == "invalido":
            raise ErroValidacaoResposta(f"Resposta inesperada da {operadora}: {detalhe}")

        paginas_visitadas.add(pagina)
        paginas_coletadas.append(
            {
                "operadora": operadora,
                "pagina": pagina,
                "tipo_chamada": filtro_relatorio.tipo_chamada,
                "filtro": filtro_relatorio.filtro,
                "html": html,
                "sem_registros": status == "sem_registros",
            }
        )

        if status == "sem_registros":
            teve_pagina_com_dados = any(not p["sem_registros"] for p in paginas_coletadas)
            return paginas_coletadas, not teve_pagina_com_dados

        for proxima in extrair_paginas_disponiveis(html):
            if proxima not in paginas_visitadas and proxima not in fila_paginas:
                fila_paginas.append(proxima)
        fila_paginas.sort()

        if fila_paginas and pausa_entre_paginas > 0:
            time.sleep(pausa_entre_paginas)

    return paginas_coletadas, False


coletar_relatorio_venditore = coletar_relatorio_sip6


def coletar_dados_sip6(
    data_ref: date | None = None,
    filtro_relatorio: FiltroRelatorioSip6 | None = None,
    persistir_raw: bool = True,
    credenciais: Optional[Any] = None,
    conexao_compartilhada: Optional[Any] = None,
    db_settings: Optional[DatabaseSettings] = None,
    operadora: str = "venditore",
) -> ResultadoColetaSip6:
    data_alvo = data_ref or (filtro_relatorio.data_inicio if filtro_relatorio is not None else DateConfig.ontem())
    filtro = filtro_relatorio or FiltroRelatorioSip6(data_inicio=data_alvo)
    if credenciais is not None:
        creds = credenciais
    elif (operadora or "").strip().lower() == "pentagono":
        creds = CredenciaisPentagono()
    else:
        creds = CredenciaisVenditore()
    extract_log = ExtractLogger(operadora)

    session = requests.Session()
    http_client = HttpRequisitions(session=session, servico=operadora, timeout=30, max_retries=3)

    autenticado = False
    try:
        autenticar_sip6(http_client, creds, extract_log=extract_log, operadora=operadora)
        autenticado = True
        paginas_html, sem_registros = coletar_relatorio_sip6(
            http_client=http_client,
            credenciais=creds,
            filtro_relatorio=filtro,
            extract_log=extract_log,
            operadora=operadora,
        )
    finally:
        if autenticado:
            encerrar_sessao_sip6(http_client, creds.url_base, operadora=operadora)
        session.close()

    entities_raw = (
        enviar_sip6_raw(
            paginas_html=paginas_html,
            data_coleta=data_alvo,
            conexao_compartilhada=conexao_compartilhada,
            db_settings=db_settings,
            operadora=operadora,
        )
        if persistir_raw and paginas_html
        else []
    )

    return ResultadoColetaSip6(
        data_referencia=data_alvo,
        paginas_html=paginas_html,
        entities_raw=entities_raw,
        sem_registros=sem_registros,
        operadora=operadora,
    )


coletar_dados_venditore = coletar_dados_sip6
