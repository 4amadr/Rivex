from src.rivex.config.settings import CredenciaisVonix

load_vonix = CredenciaisVonix()


def payload_de_login(token: str) -> dict[str, str | None]:
    return {
        "authenticity_token": token,
        "return_to": "",
        "username": load_vonix.usuario,
        "password": load_vonix.senha,
        "commit": "Entrar",
    }


def headers() -> dict[str, str]:
    return {
        "user-agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/149.0.0.0 Safari/537.36"
    }
