from __future__ import annotations

import argparse
import os
import shutil
import subprocess
import sys
from datetime import datetime
from pathlib import Path

import psycopg2
from dotenv import load_dotenv

ROOT_DIR = Path(__file__).resolve().parents[1]
if str(ROOT_DIR) not in sys.path:
    sys.path.insert(0, str(ROOT_DIR))

from src.rivex.config.settings import DatabaseSettings, carregar_settings

SCHEMAS_PROJETO = (
    "clientes",
    "dados_discador",
    "dados_operadora",
    "dados_raw",
    "indicadores",
    "resumo",
)
LIMITE_FREE_SUPABASE_MB = 500.0
LIMITE_ALERTA_SUPABASE_MB = 400.0


def localizar_binario_postgres(nome: str) -> str:
    """Localiza ``pg_dump`` ou ``psql`` no PATH ou na instalação padrão do Windows."""
    encontrado = shutil.which(nome)
    if encontrado:
        return encontrado

    exe = f"{nome}.exe" if os.name == "nt" and not nome.endswith(".exe") else nome
    encontrado_exe = shutil.which(exe)
    if encontrado_exe:
        return encontrado_exe

    bases = [
        Path("C:/Program Files/PostgreSQL"),
        Path("C:/Program Files (x86)/PostgreSQL"),
    ]
    candidatos: list[Path] = []
    for base in bases:
        if base.exists():
            candidatos.extend(base.glob(f"*/bin/{exe}"))

    if candidatos:
        candidatos.sort(reverse=True)
        return str(candidatos[0])

    raise FileNotFoundError(
        f"Binário '{nome}' não encontrado no PATH nem em 'C:/Program Files/PostgreSQL/*/bin'."
    )


def consultar_tamanhos_schemas(
    db_settings: DatabaseSettings,
    schemas_alvo: tuple[str, ...] = SCHEMAS_PROJETO,
) -> list[tuple[str, float]]:
    """Retorna lista ``[(schema, tamanho_mb)]`` apenas para os schemas existentes."""
    conn = psycopg2.connect(
        host=db_settings.host,
        port=db_settings.port,
        database=db_settings.database,
        user=db_settings.user,
        password=db_settings.password,
        sslmode=db_settings.sslmode,
    )
    try:
        with conn.cursor() as cur:
            cur.execute(
                """
                SELECT
                    n.nspname AS schema_name,
                    ROUND(
                        COALESCE(SUM(pg_total_relation_size(c.oid)), 0) / 1048576.0,
                        2
                    )::double precision AS size_mb
                FROM pg_namespace n
                LEFT JOIN pg_class c
                    ON c.relnamespace = n.oid
                    AND c.relkind IN ('r', 'p', 'm')
                WHERE n.nspname = ANY(%s)
                GROUP BY n.nspname
                ORDER BY n.nspname;
                """,
                (list(schemas_alvo),),
            )
            return [(row[0], float(row[1])) for row in cur.fetchall()]
    finally:
        conn.close()


def exibir_diagnostico(tamanhos: list[tuple[str, float]]) -> list[str]:
    """Imprime o resumo dos schemas locais e alerta se próximo do limite Free do Supabase."""
    if not tamanhos:
        print("Nenhum schema do projeto Rivex foi encontrado no banco local.")
        return []

    print("Schemas encontrados no PostgreSQL local:")
    total_mb = 0.0
    schemas_encontrados: list[str] = []
    for schema, size_mb in tamanhos:
        schemas_encontrados.append(schema)
        total_mb += size_mb
        print(f"  - {schema:<16} {size_mb:>8.2f} MB")

    print(f"Total estimado dos schemas: {total_mb:.2f} MB")
    if total_mb >= LIMITE_FREE_SUPABASE_MB:
        print(
            f"[ALERTA] O total ({total_mb:.2f} MB) excede o limite de "
            f"{LIMITE_FREE_SUPABASE_MB:.0f} MB do plano Free do Supabase. "
            "Considere usar --excluir-raw ou fazer upgrade do plano."
        )
    elif total_mb >= LIMITE_ALERTA_SUPABASE_MB:
        print(
            f"[ATENÇÃO] O total ({total_mb:.2f} MB) está próximo do limite de "
            f"{LIMITE_FREE_SUPABASE_MB:.0f} MB do plano Free do Supabase."
        )
    return schemas_encontrados


def _carregar_destino_supabase() -> DatabaseSettings:
    host = (os.getenv("SUPABASE_HOST") or "").strip()
    port = int(os.getenv("SUPABASE_PORT") or 5432)
    database = (os.getenv("SUPABASE_DB") or "postgres").strip()
    user = (os.getenv("SUPABASE_USER") or "").strip()
    password = (
        os.getenv("SUPABASE_PASSWORD")
        or os.getenv("YOUR_DATABASE_PASSWORD_SUPABASE")
        or ""
    )

    faltantes = [
        nome
        for nome, valor in (
            ("SUPABASE_HOST", host),
            ("SUPABASE_USER", user),
            ("SUPABASE_PASSWORD", password),
        )
        if not valor
    ]
    if faltantes:
        raise ValueError(
            "Variáveis de ambiente do Supabase ausentes para --executar: "
            + ", ".join(faltantes)
        )

    return DatabaseSettings(
        host=host,
        port=port,
        database=database,
        user=user,
        password=password,
        sslmode="require",
    )


def gerar_dump_local(
    pg_dump_bin: str,
    origem: DatabaseSettings,
    schemas: list[str],
    destino_arquivo: Path,
) -> Path:
    """Executa ``pg_dump`` apenas para os schemas selecionados sem owner/privilégios."""
    destino_arquivo.parent.mkdir(parents=True, exist_ok=True)
    cmd = [
        pg_dump_bin,
        f"--host={origem.host}",
        f"--port={origem.port}",
        f"--username={origem.user}",
        f"--dbname={origem.database}",
        "--no-owner",
        "--no-privileges",
        "--clean",
        "--if-exists",
        f"--file={destino_arquivo}",
    ]
    for schema in schemas:
        cmd.append(f"--schema={schema}")

    env = os.environ.copy()
    env["PGPASSWORD"] = origem.password
    env["PGSSLMODE"] = origem.sslmode
    subprocess.run(cmd, env=env, check=True)
    return destino_arquivo


def restaurar_no_supabase(
    psql_bin: str,
    destino: DatabaseSettings,
    arquivo_dump: Path,
) -> None:
    """Restaura o dump SQL no Supabase utilizando ``PGSSLMODE=require``."""
    cmd = [
        psql_bin,
        f"--host={destino.host}",
        f"--port={destino.port}",
        f"--username={destino.user}",
        f"--dbname={destino.database}",
        "--set=ON_ERROR_STOP=1",
        f"--file={arquivo_dump}",
    ]
    env = os.environ.copy()
    env["PGPASSWORD"] = destino.password
    env["PGSSLMODE"] = "require"
    subprocess.run(cmd, env=env, check=True)


def main() -> int:
    load_dotenv(interpolate=False)
    parser = argparse.ArgumentParser(
        description="Diagnóstico e migração dos schemas do Rivex (PostgreSQL local -> Supabase)."
    )
    grupo = parser.add_mutually_exclusive_group()
    grupo.add_argument(
        "--apenas-diagnostico",
        action="store_true",
        help="Lista schemas locais e tamanhos em MB sem alterar o Supabase (padrão).",
    )
    grupo.add_argument(
        "--executar",
        action="store_true",
        help="Gera o dump local em backups/ e restaura no Supabase.",
    )
    parser.add_argument(
        "--excluir-raw",
        action="store_true",
        help="Exclui o schema dados_raw do dump e da migração.",
    )
    parser.add_argument(
        "--limpar-dump",
        action="store_true",
        help="Remove o arquivo SQL temporário de backups/ após restaurar com sucesso.",
    )
    args = parser.parse_args()

    settings = carregar_settings()
    if settings.db is None:
        print(
            "Configuração do PostgreSQL local incompleta. Preencha HOST_DB, "
            "DATABASE_CONTECH, USER_DB e SENHA_DB no .env.",
            file=sys.stderr,
        )
        return 1

    schemas_alvo = tuple(
        s for s in SCHEMAS_PROJETO if not (args.excluir_raw and s == "dados_raw")
    )
    tamanhos = consultar_tamanhos_schemas(settings.db, schemas_alvo=schemas_alvo)
    schemas_existentes = exibir_diagnostico(tamanhos)

    if not args.executar:
        print("\nModo diagnóstico concluído. Nenhuma alteração foi feita no Supabase.")
        return 0

    if not schemas_existentes:
        print("Abortando: não há schemas do projeto para migrar.", file=sys.stderr)
        return 1

    destino = _carregar_destino_supabase()
    pg_dump_bin = localizar_binario_postgres("pg_dump")
    psql_bin = localizar_binario_postgres("psql")

    timestamp = datetime.now().strftime("%Y%m%d_%H%M%S")
    arquivo_dump = ROOT_DIR / "backups" / f"dump_rivex_{timestamp}.sql"

    print(f"\nGerando dump em {arquivo_dump} ...")
    gerar_dump_local(pg_dump_bin, settings.db, schemas_existentes, arquivo_dump)

    print(f"Restaurando schemas {schemas_existentes} no Supabase ({destino.host}) ...")
    restaurar_no_supabase(psql_bin, destino, arquivo_dump)
    if args.limpar_dump and arquivo_dump.exists():
        arquivo_dump.unlink()
        print(f"Dump temporário removido: {arquivo_dump}")
    print("Migração para o Supabase concluída com sucesso.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
