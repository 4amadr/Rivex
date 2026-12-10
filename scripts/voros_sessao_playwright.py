"""Captura e valida a sessão autenticada (PHPSESSID) do portal Voros via Playwright.

Segue o padrão da Seção 3.3/3.4 do artigo de extração:
1. Abre o navegador com janela (headless=False) para login manual com CAPTCHA.
2. Opcionalmente pré-preenche Número VoIP e Senha a partir do .env (nunca grava senha).
3. Aguarda o redirecionamento para /contaonline/app/ e extrai cookies + User-Agent.
4. Salva o artefato de sessão em output/voros_session.json (ignorado pelo git).
5. Valida o PHPSESSID capturado via requests.Session() em popup_conta.php.
"""

from __future__ import annotations

import json
import os
import re
import tempfile
from datetime import date, datetime, timezone
from pathlib import Path

import requests
from dotenv import load_dotenv
from playwright.sync_api import sync_playwright

URL_LOGIN = "http://seguro.voros.com.br/2006/conta.php"
URL_CONTA_DETALHADA = "http://seguro.voros.com.br/contaonline/app/conta_detalhada.php"
URL_POPUP_CONTA = "http://seguro.voros.com.br/contaonline/app/popup_conta.php"
SESSAO_ARQUIVO = Path("output/voros_session.json")


def obter_sessao_voros(
    voip: str = "",
    senha: str = "",
    timeout_login_ms: int = 180_000,
) -> dict[str, object]:
    """Abre o Chrome com janela para o usuário resolver o CAPTCHA e retorna a sessão."""
    with sync_playwright() as p:
        perfil_dir = tempfile.mkdtemp(prefix="voros_pw_")
        try:
            contexto = p.chromium.launch_persistent_context(
                perfil_dir,
                channel="chrome",
                headless=False,
                ignore_default_args=["--enable-automation"],
                args=["--disable-blink-features=AutomationControlled"],
            )
        except Exception:
            contexto = p.chromium.launch_persistent_context(
                perfil_dir,
                headless=False,
                ignore_default_args=["--enable-automation"],
                args=["--disable-blink-features=AutomationControlled"],
            )

        page = contexto.pages[0] if contexto.pages else contexto.new_page()
        page.goto(URL_LOGIN, wait_until="domcontentloaded", timeout=60_000)
        page.bring_to_front()

        if voip:
            page.fill("#login", voip)
        if senha:
            page.fill("#senha", senha)
        page.focus("#codigo")

        print("Aguardando login manual (preencha o CAPTCHA e clique em Entrar)...", flush=True)
        page.wait_for_url("**/contaonline/app/**", wait_until="commit", timeout=timeout_login_ms)
        print(f"Redirecionado para: {page.url}", flush=True)

        cookies = {c["name"]: c["value"] for c in contexto.cookies()}
        estado = {
            "cookies": cookies,
            "user_agent": page.evaluate("navigator.userAgent"),
            "capturado_em": datetime.now(timezone.utc).isoformat(),
            "url_final": page.url,
        }
        contexto.close()
        return estado


def salvar_sessao(estado: dict[str, object], destino: Path = SESSAO_ARQUIVO) -> Path:
    """Persiste apenas os cookies e metadados da sessão (sem credenciais)."""
    destino.parent.mkdir(parents=True, exist_ok=True)
    destino.write_text(json.dumps(estado, indent=2, ensure_ascii=False), encoding="utf-8")
    return destino


def validar_sessao_http(estado: dict[str, object], num_voip: str) -> dict[str, str] | None:
    """Testa o PHPSESSID capturado com uma requisição HTTP pura em popup_conta.php."""
    hoje = date.today().strftime("%d/%m/%Y")
    sessao = requests.Session()
    sessao.cookies.update(estado["cookies"])  # type: ignore[arg-type]
    sessao.headers.update(
        {
            "User-Agent": str(estado["user_agent"]),
            "Referer": URL_CONTA_DETALHADA,
            "Origin": "http://seguro.voros.com.br",
        }
    )

    resp = sessao.post(
        URL_POPUP_CONTA,
        data={
            "num_voip[]": num_voip,
            "tipo_ligacao": "",
            "nac_int": "",
            "di": hoje,
            "df": hoje,
            "consultar.x": "10",
            "consultar.y": "10",
        },
        timeout=30,
    )
    if resp.status_code != 200 or "Registros" not in resp.text:
        return None

    registros = re.search(r"Registros\s+\d+\s*-\s*\d+\s+de\s+(\d+)", resp.text)
    minutos = re.search(r"\(\s*(\d+)\s+minutos\s*\)", resp.text)
    consumo = re.search(r"Consumo Total:(?:\s|<[^>]+>)*(R\$\s*[\d.,]+)", resp.text)
    return {
        "data": hoje,
        "num_voip": num_voip,
        "chamadas_tarifadas": registros.group(1) if registros else "0",
        "minutos": minutos.group(1) if minutos else "0",
        "consumo": consumo.group(1) if consumo else "R$ 0,00",
    }


def main() -> None:
    load_dotenv()
    voip = os.getenv("VOROS_VOIP", "")
    senha = os.getenv("VOROS_SENHA", "")

    estado = obter_sessao_voros(voip=voip, senha=senha)
    phpsessid = estado["cookies"].get("PHPSESSID")  # type: ignore[union-attr]
    if not phpsessid:
        raise RuntimeError("Login concluído, mas nenhum cookie PHPSESSID foi capturado.")

    caminho = salvar_sessao(estado)
    print(f"Sessão salva em: {caminho}")
    print(f"PHPSESSID capturado ({len(phpsessid)} chars).")

    if voip:
        resumo = validar_sessao_http(estado, voip)
        print("Validação HTTP:", resumo if resumo else "Falhou ou sessão inválida.")


if __name__ == "__main__":
    main()
