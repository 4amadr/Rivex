from dataclasses import dataclass
from dotenv import find_dotenv, load_dotenv
import os
from typing import Any, Optional

from src.rivex.utils.requests_utils.requests import normalizar_url_base


def _carregar_dotenv_seguro(override: bool = False) -> None:
    env_path = find_dotenv(usecwd=True)
    if env_path:
        load_dotenv(dotenv_path=env_path, override=override, interpolate=False)


_carregar_dotenv_seguro()


@dataclass(frozen=True)
class DatabaseSettings:
    host: str
    port: int
    database: str
    user: str
    password: str
    sslmode: str = "prefer"


@dataclass(frozen=True)
class Settings:
    db: Optional[DatabaseSettings] = None
    max_falhas_pipeline: int = 0
    callix: Any = None
    ipbox: Any = None
    vonix: Any = None


def carregar_settings(pipeline: str | None = None) -> Settings:
    """Carrega configurações de ambiente para execução das pipelines."""
    _carregar_dotenv_seguro()
    host = os.getenv("HOST_DB")
    database = os.getenv("DATABASE_CONTECH")
    user = os.getenv("USER_DB")
    password = os.getenv("SENHA_DB")
    port_raw = (os.getenv("PORT_DB") or "").strip()
    port = int(port_raw or 5432)
    sslmode = (os.getenv("SSLMODE_DB") or "prefer").strip()

    db_settings = None
    if host and database and user:
        db_settings = DatabaseSettings(
            host=host,
            port=port,
            database=database,
            user=user,
            password=password or "",
            sslmode=sslmode,
        )

    max_falhas_raw = (os.getenv("MAX_FALHAS_PIPELINE") or "").strip()
    return Settings(
        db=db_settings,
        max_falhas_pipeline=int(max_falhas_raw or 0),
    )


class CredenciaisVonix:
    def __init__(self):
        _carregar_dotenv_seguro()
        self.usuario = os.getenv("LOGIN_VONIX")
        self.senha = os.getenv("SENHA_VONIX")


class CredenciaisCallix:
    def __init__(self):
        _carregar_dotenv_seguro(override=False)
        url_bruta = os.getenv("URL_CALLIX") or os.getenv("URL_CALLIX_GERAL") or "https://contechsystem.callix.com.br"
        token_bruto = os.getenv("TOKEN_CALLIX") or os.getenv("TOKEN_ADMIN") or ""
        self.url_geral = url_bruta.strip().strip('"').strip("'").rstrip("/")
        self.token = token_bruto.strip().strip('"').strip("'")


class CredenciaisVenditore:
    def __init__(self, url_base: str | None = None, usuario: str | None = None, senha: str | None = None):
        _carregar_dotenv_seguro()
        self.url_base = normalizar_url_base(url_base if url_base is not None else (os.getenv("URL_VENDITORE") or ""))
        self.usuario = (usuario if usuario is not None else (os.getenv("LOGIN_VENDITORE") or "")).strip()
        self.senha = (senha if senha is not None else (os.getenv("SENHA_VENDITORE") or "")).strip()


class CredenciaisPentagono:
    def __init__(self, url_base: str | None = None, usuario: str | None = None, senha: str | None = None):
        _carregar_dotenv_seguro()
        self.url_base = normalizar_url_base(url_base if url_base is not None else (os.getenv("URL_PENTAGONO") or ""))
        self.usuario = (usuario if usuario is not None else (os.getenv("LOGIN_PENTAGONO") or "")).strip()
        self.senha = (senha if senha is not None else (os.getenv("SENHA_PENTAGONO") or "")).strip()


class CredenciaisVoros:
    def __init__(self, url_base: str | None = None, token: str | None = None):
        _carregar_dotenv_seguro()
        url_bruta = (
            url_base
            if url_base is not None
            else (os.getenv("URL_VOROS") or "http://seguro.voros.com.br/contaonline/app")
        )
        token_bruto = token if token is not None else (os.getenv("TOKEN_VOROS") or "")
        self.url_base = normalizar_url_base(url_bruta)
        self.token = token_bruto.strip().strip('"').strip("'")


class CredenciaisTrello:
    def __init__(
        self,
        api_key: str | None = None,
        token: str | None = None,
        board_id: str | None = None,
        url_base: str | None = None,
    ):
        _carregar_dotenv_seguro()
        self.url_base = normalizar_url_base(
            url_base if url_base is not None else (os.getenv("URL_TRELLO") or "https://api.trello.com/1")
        )
        self.api_key = (api_key if api_key is not None else (os.getenv("TRELLO_API_KEY") or "")).strip()
        self.token = (token if token is not None else (os.getenv("TRELLO_TOKEN") or "")).strip()
        self.board_id = (
            board_id if board_id is not None else (os.getenv("TRELLO_BOARD_ID") or "WIlXlusn")
        ).strip()




        