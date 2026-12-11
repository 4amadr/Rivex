"""Monitora a validade do cookie PHPSESSID da Voros a cada 30 minutos."""

import os
import re
import sys
import time
from datetime import datetime
import requests

URL = "http://seguro.voros.com.br/contaonline/app/index.php"
INTERVALO_SEG = 30 * 60  # 30 minutos (máximo permitido: 1 req / 30 min)
LOG_ARQUIVO = "voros_ping.log"
VEREDITO_ARQUIVO = os.path.join(os.path.expanduser("~"), "Desktop", "voros_veredito.txt")
USER_AGENT = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
    "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"
)


def mascarar(token: str) -> str:
    """Mostra apenas os 4 primeiros e os 4 últimos caracteres do token."""
    return f"{token[:4]}...{token[-4:]}" if len(token) > 8 else "****"


def fmt_dt(dt: datetime | None) -> str:
    return dt.strftime("%Y-%m-%d %H:%M:%S") if dt else "N/A"


def fmt_duracao(inicio: datetime, fim: datetime) -> str:
    total_min = int((fim - inicio).total_seconds() // 60)
    horas, minutos = divmod(total_min, 60)
    return f"{horas}h {minutos:02d}min"


def registrar(linha: str) -> None:
    print(linha, flush=True)
    with open(LOG_ARQUIVO, "a", encoding="utf-8") as f:
        f.write(linha + "\n")


def sessao_ativa(resp: requests.Response) -> tuple[bool, str]:
    """Critério: VIVA se HTTP < 400, URL final continua em /contaonline/app/ e sem campo de senha."""
    if resp.status_code >= 400:
        return False, f"HTTP {resp.status_code}"
    url_final = resp.url.lower()
    if "login" in url_final or "/contaonline/app/" not in url_final:
        return False, "redirecionado para fora de /contaonline/app/"
    if re.search(r'<input[^>]+type=["\']?password', resp.text, re.I):
        return False, "campo de senha detectado no HTML"
    return True, "OK"


def extrair_novo_phpsessid(resp: requests.Response, atual: str) -> str | None:
    """Verifica se alguma resposta (incluindo redirects) enviou um novo PHPSESSID."""
    for r in [*resp.history, resp]:
        novo = r.cookies.get("PHPSESSID")
        if novo and novo != atual:
            return novo
    return None


def salvar_resumo(texto: str) -> None:
    print("\n" + texto, flush=True)
    try:
        with open(VEREDITO_ARQUIVO, "w", encoding="utf-8") as f:
            f.write(texto + "\n")
    except OSError as e:
        print(f"[AVISO] Não foi possível salvar em {VEREDITO_ARQUIVO}: {e}", flush=True)


def montar_resumo(
    token_inicial: str,
    inicio: datetime,
    ultima_viva: datetime | None,
    primeira_expirada: datetime | None,
    parcial: bool = False,
) -> str:
    linhas = [
        "=== RESUMO VOROS PHPSESSID ===",
        f"Token: {mascarar(token_inicial)}",
        f"Início do teste: {fmt_dt(inicio)}",
        f"Última checagem VIVA: {fmt_dt(ultima_viva)}",
    ]
    if parcial:
        ref = ultima_viva or datetime.now()
        estado = "ainda viva" if ultima_viva else "sem checagem VIVA concluída"
        linhas.append(f"Status (Ctrl+C): {estado} após {fmt_duracao(inicio, ref)}")
    else:
        linhas.append(f"Primeira checagem EXPIRADA: {fmt_dt(primeira_expirada)}")
        if ultima_viva:
            dur = fmt_duracao(inicio, ultima_viva)
            linhas.append(f"Tempo logado: {dur} (margem de erro: +0 a +30 min)")
        else:
            linhas.append("Tempo logado: 0h 00min (já estava expirada na 1ª checagem)")
    return "\n".join(linhas)


def main() -> None:
    token = os.environ.get("TOKEN_VOROS", "").strip()
    if not token:
        print("Erro: defina a variável de ambiente TOKEN_VOROS.", file=sys.stderr)
        sys.exit(1)

    session = requests.Session()
    session.headers.update({"User-Agent": USER_AGENT})
    session.cookies.set("PHPSESSID", token, domain="seguro.voros.com.br", path="/")

    inicio = datetime.now()
    ultima_viva: datetime | None = None
    primeira_expirada: datetime | None = None
    token_atual = token

    registrar(f"[{fmt_dt(inicio)}] Monitoramento iniciado | Token: {mascarar(token)}")

    try:
        while True:
            agora = datetime.now()
            try:
                resp = session.get(URL, timeout=30, allow_redirects=True)
                viva, motivo = sessao_ativa(resp)
                status_txt = "VIVA" if viva else "EXPIRADA"

                novo = extrair_novo_phpsessid(resp, token_atual)
                nota_cookie = ""
                if novo:
                    token_atual = novo
                    session.cookies.set("PHPSESSID", novo, domain="seguro.voros.com.br", path="/")
                    nota_cookie = f" | PHPSESSID atualizado para {mascarar(novo)}"

                registrar(
                    f"[{fmt_dt(agora)}] {status_txt} ({motivo}) | "
                    f"HTTP {resp.status_code} | {resp.url}{nota_cookie}"
                )

                if viva:
                    ultima_viva = agora
                else:
                    primeira_expirada = agora
                    salvar_resumo(montar_resumo(token, inicio, ultima_viva, primeira_expirada))
                    break

            except requests.RequestException as exc:
                registrar(f"[{fmt_dt(agora)}] ERRO_REDE ({exc.__class__.__name__}) | aguardando próximo ciclo")

            # Dorme em fatias de 1s para responder rápido ao Ctrl+C no Windows
            for _ in range(INTERVALO_SEG):
                time.sleep(1)

    except KeyboardInterrupt:
        salvar_resumo(montar_resumo(token, inicio, ultima_viva, None, parcial=True))


if __name__ == "__main__":
    main()
