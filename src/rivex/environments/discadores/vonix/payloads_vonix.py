from __future__ import annotations

from src.rivex.config.settings import CredenciaisVonix


def payload_de_login(
    token: str,
    credenciais: CredenciaisVonix | None = None,
) -> dict[str, str | None]:
    creds = credenciais or CredenciaisVonix()
    return {
        "authenticity_token": token,
        "return_to": "",
        "username": creds.usuario,
        "password": creds.senha,
        "commit": "Entrar",
    }


def headers() -> dict[str, str]:
    return {
        "user-agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/149.0.0.0 Safari/537.36"
    }
