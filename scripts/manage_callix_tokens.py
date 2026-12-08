from __future__ import annotations

import argparse
import getpass
import json
import sys
from pathlib import Path

_REPO_ROOT = Path(__file__).resolve().parents[1]
if str(_REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(_REPO_ROOT))

from src.rivex.config.settings import carregar_settings
from src.rivex.domain.exceptions import ErroAutenticacao, ErroValidacaoResposta
from src.rivex.environments.discadores.Callix.token_manager import GerenciadorTokensCallix


def _ler_token(args: argparse.Namespace) -> str:
    if args.token is not None:
        return args.token.strip()
    if args.stdin:
        return sys.stdin.read().strip()
    return getpass.getpass(f"Bearer token para '{args.equipe}': ").strip()


def main() -> int:
    parser = argparse.ArgumentParser(
        description="Gerenciamento e validação ao vivo de tokens Bearer Callix (Estratégia A)."
    )
    sub = parser.add_subparsers(dest="comando", required=True)

    sub.add_parser("listar", help="Lista clientes Callix ativos sem token cadastrado.")

    p_definir = sub.add_parser(
        "definir",
        help="Valida ao vivo e cadastra/atualiza o Bearer token de um cliente Callix.",
    )
    p_definir.add_argument("--equipe", required=True, help="Nome da equipe em clientes.clientes_callix")
    p_definir.add_argument("--token", default=None, help="Bearer token (evite usar em histórico de shell; prefira --stdin ou prompt)")
    p_definir.add_argument("--stdin", action="store_true", help="Lê o token via stdin")
    p_definir.add_argument(
        "--sem-validar",
        action="store_true",
        help="Salva o token sem executar probe HTTP ao vivo (não recomendado)",
    )

    sub.add_parser("auditar", help="Valida ao vivo os tokens de todos os clientes ativos no banco.")

    args = parser.parse_args()
    settings = carregar_settings("callix")
    gestor = GerenciadorTokensCallix(db_settings=settings.db)

    if args.comando == "listar":
        pendentes = gestor.listar_pendentes()
        print(json.dumps({"total_pendentes": len(pendentes), "data": pendentes}, indent=2, ensure_ascii=False))
        return 0

    if args.comando == "definir":
        token = _ler_token(args)
        try:
            resultado = gestor.cadastrar_token(
                equipe=args.equipe,
                token=token,
                validar=not args.sem_validar,
            )
            print(json.dumps(resultado, indent=2, ensure_ascii=False))
            return 0
        except (ErroAutenticacao, ErroValidacaoResposta) as erro:
            print(
                json.dumps(
                    {"error": "invalid_callix_token", "equipe": args.equipe, "detail": str(erro)},
                    indent=2,
                    ensure_ascii=False,
                ),
                file=sys.stderr,
            )
            return 2
        except ValueError as erro:
            print(
                json.dumps({"error": "validation_error", "detail": str(erro)}, indent=2, ensure_ascii=False),
                file=sys.stderr,
            )
            return 1

    if args.comando == "auditar":
        relatorio = gestor.auditar_tokens_ativos()
        resumo = {
            "validos": len(relatorio["validos"]),
            "invalidos": len(relatorio["invalidos"]),
            "erros": len(relatorio["erros"]),
            "detalhes_invalidos": relatorio["invalidos"],
            "detalhes_erros": relatorio["erros"],
        }
        print(json.dumps(resumo, indent=2, ensure_ascii=False))
        return 1 if relatorio["invalidos"] or relatorio["erros"] else 0

    return 1


if __name__ == "__main__":
    sys.exit(main())
