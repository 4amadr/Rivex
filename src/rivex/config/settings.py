from dataclasses import dataclass
from dotenv import load_dotenv
import os
from typing import Any, Optional

load_dotenv()


@dataclass(frozen=True)
class DatabaseSettings:
    host: str
    port: int
    database: str
    user: str
    password: str


@dataclass(frozen=True)
class Settings:
    db: Optional[DatabaseSettings] = None
    max_falhas_pipeline: int = 0
    callix: Any = None
    ipbox: Any = None
    vonix: Any = None


def carregar_settings(pipeline: str | None = None) -> Settings:
    """Carrega configurações de ambiente para execução das pipelines."""
    load_dotenv()
    host = os.getenv("HOST_DB")
    database = os.getenv("DATABASE_CONTECH")
    user = os.getenv("USER_DB")
    password = os.getenv("SENHA_DB")
    port = int(os.getenv("PORT_DB") or 5432)

    db_settings = None
    if host and database and user and password:
        db_settings = DatabaseSettings(
            host=host,
            port=port,
            database=database,
            user=user,
            password=password,
        )

    return Settings(
        db=db_settings,
        max_falhas_pipeline=int(os.getenv("MAX_FALHAS_PIPELINE") or 0),
    )


class CredenciaisVonix:
    def __init__(self):
        self.usuario=os.getenv("LOGIN_VONIX")
        self.senha=os.getenv("SENHA_VONIX")


        