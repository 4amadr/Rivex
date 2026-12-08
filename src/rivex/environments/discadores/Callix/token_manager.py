from __future__ import annotations

from datetime import datetime, timezone
from typing import Any, Callable, Optional

from src.rivex.config.settings import DatabaseSettings
from src.rivex.database.config_database import conexao_rivex
from src.rivex.database.database_callix.database_callix_clientes import DatabaseClientesCallix
from src.rivex.domain.exceptions import ErroAutenticacao
from src.rivex.environments.discadores.Callix.callix import validar_token_callix


class GerenciadorTokensCallix:
    """Provisiona, valida ao vivo e audita tokens Bearer de clientes Callix sem expor segredos."""

    def __init__(
        self,
        db_settings: Optional[DatabaseSettings] = None,
        validador_token: Callable[[str, str], bool] = validar_token_callix,
    ) -> None:
        self.db_settings = db_settings
        self._validar_token = validador_token

    def listar_pendentes(self) -> list[dict[str, Any]]:
        """Lista clientes ativos sem token cadastrado em ``clientes.clientes_callix``."""
        with conexao_rivex(self.db_settings) as conn:
            catalogo = DatabaseClientesCallix(conexao_compartilhada=conn)
            return catalogo.listar_pendentes_sem_token()

    def cadastrar_token(
        self,
        equipe: str,
        token: str,
        validar: bool = True,
    ) -> dict[str, Any]:
        """Valida o token ao vivo na instância Callix e persiste de forma idempotente no catálogo."""
        equipe_norm = (equipe or "").strip()
        token_norm = (token or "").strip()
        if not equipe_norm:
            raise ValueError("O nome da equipe não pode ser vazio.")
        if not token_norm:
            raise ValueError("O token não pode ser vazio.")

        with conexao_rivex(self.db_settings) as conn:
            catalogo = DatabaseClientesCallix(conexao_compartilhada=conn)
            cliente = catalogo.obter_cliente_por_equipe(equipe_norm)
            if cliente is None:
                raise ValueError(
                    f"Equipe '{equipe_norm}' não encontrada em clientes.clientes_callix."
                )

            if validar:
                if self._validar_token(cliente["url"], token_norm) is False:
                    raise ErroAutenticacao(
                        f"Token rejeitado pelo validador para a equipe '{equipe_norm}'."
                    )

            atualizado = catalogo.atualizar_token_cliente(equipe_norm, token_norm)
            if not atualizado:
                raise RuntimeError(f"Falha ao persistir token para equipe '{equipe_norm}'.")

        return {
            "equipe": equipe_norm,
            "url": cliente["url"],
            "token_status": "valid" if validar else "unverified",
            "verified_at": datetime.now(timezone.utc).isoformat() if validar else None,
        }

    def auditar_tokens_ativos(self) -> dict[str, list[dict[str, Any]]]:
        """Executa probe ao vivo em todos os clientes ativos com token cadastrado."""
        with conexao_rivex(self.db_settings) as conn:
            catalogo = DatabaseClientesCallix(conexao_compartilhada=conn)
            clientes = catalogo.consultar_view()

        validos: list[dict[str, Any]] = []
        invalidos: list[dict[str, Any]] = []
        erros: list[dict[str, Any]] = []

        for item in clientes:
            equipe = item["cliente"]
            url = item["url"]
            try:
                if self._validar_token(url, item["token"]) is False:
                    raise ErroAutenticacao("Token inválido segundo o validador.")
                validos.append({"equipe": equipe, "url": url, "token_status": "valid"})
            except ErroAutenticacao as erro:
                invalidos.append(
                    {
                        "equipe": equipe,
                        "url": url,
                        "token_status": "invalid",
                        "motivo": str(erro),
                    }
                )
            except Exception as erro:
                erros.append(
                    {
                        "equipe": equipe,
                        "url": url,
                        "token_status": "error",
                        "motivo": str(erro),
                    }
                )

        return {
            "validos": validos,
            "invalidos": invalidos,
            "erros": erros,
        }
