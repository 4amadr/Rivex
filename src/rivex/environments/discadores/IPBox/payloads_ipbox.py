from __future__ import annotations

PAYLOAD_GET_FILAS = {
    "tipo": "A",
    "selectActive": "Y",
}

PAYLOAD_GET_USUARIOS = {
    "selectActive": "Y",
}


def payload_login_ipbox(login: str, senha: str) -> dict[str, str]:
    return {
        "doLogin": "1",
        "login": login,
        "senha": senha,
        "Login": "Entrar",
    }


def headers_ipbox() -> dict[str, str]:
    return {
        "User-Agent": (
            "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
            "AppleWebKit/537.36 (KHTML, like Gecko) "
            "Chrome/148.0.0.0 Safari/537.36 Edg/148.0.0.0"
        )
    }


def headers_api_ipbox(token: str) -> dict[str, str]:
    return {
        "Authorization": token,
        "Content-Type": "application/x-www-form-urlencoded",
    }


def payload_api_periodo(data_yyyymmdd: str) -> dict[str, str]:
    return {
        "de": f"{data_yyyymmdd}000000",
        "ate": f"{data_yyyymmdd}235959",
    }


def payload_api_chamadas(data_yyyymmdd: str, operacao: str) -> dict[str, str]:
    return {
        "de": f"{data_yyyymmdd}000000",
        "ate": f"{data_yyyymmdd}235959",
        "operacao": operacao.strip(),
    }


def payload_api_chamadas_hora(data_yyyymmdd: str, operacao: str, hora: int) -> dict[str, str]:
    return {
        "de": f"{data_yyyymmdd}{hora:02d}0000",
        "ate": f"{data_yyyymmdd}{hora:02d}5959",
        "operacao": operacao.strip(),
    }
