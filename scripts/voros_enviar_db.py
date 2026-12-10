"""Envia os dados coletados da operadora Voros para o PostgreSQL (`core.custos_operadora`)
e valida a exibição automática na view `resumo.vw_resumo_operadora`.

Uso:
    .venv/Scripts/python.exe scripts/voros_enviar_db.py
    .venv/Scripts/python.exe scripts/voros_enviar_db.py --arquivo output/voros_historico.json
"""

from __future__ import annotations

import argparse
import json
import sys
from datetime import date
from decimal import Decimal
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from src.rivex.database.config_database import conexao_rivex
from src.rivex.database.database_operadora.database_venditore import DatabaseVenditore

ARQUIVO_PADRAO = Path("output/voros_historico.json")

REMAPA_TECH_VOROS: dict[int, int] = {
    1401: 140401,    # TC Representação
    1234: 123401,    # Datateck
    123403: 123401,  # Datateck (substitui vínculo anterior Datateck 2)
}

TECHS_GERAIS_VOROS: tuple[tuple[int, str], ...] = (
    (2966, "tech geral voros"),
    (2967, "tech geral voros 2"),
)


def carregar_registros(arquivo: Path, incluir_zerados: bool = False) -> list[dict[str, Any]]:
    if not arquivo.exists():
        raise FileNotFoundError(
            f"Arquivo não encontrado: {arquivo}. Execute scripts/voros_coletar_historico.py primeiro."
        )

    brutos = json.loads(arquivo.read_text(encoding="utf-8"))
    registros: list[dict[str, Any]] = []
    for item in brutos:
        custo = Decimal(str(item["custo"]))
        minutagem = Decimal(str(item["minutagem"]))
        chamadas = int(item.get("chamadas_tarifadas", 0))
        if not incluir_zerados and custo <= 0 and minutagem <= 0 and chamadas <= 0:
            continue

        tech_orig = int(item["tech"])
        tech_final = REMAPA_TECH_VOROS.get(tech_orig, tech_orig)

        registros.append(
            {
                "operadora": "voros",
                "tech": tech_final,
                "linha_ip": str(item["linha_ip"]),
                "data": date.fromisoformat(str(item["data"])),
                "chamadas_tarifadas": chamadas,
                "minutagem": minutagem,
                "tempo_total_segundos": int(item.get("tempo_total_segundos", 0)),
                "custo": custo,
                "fixo_nacional": int(item.get("fixo_nacional", 0)),
                "movel_nacional": int(item.get("movel_nacional", 0)),
                "total_ddi": int(item.get("total_ddi", 0)),
            }
        )
    return registros


def _garantir_de_para_techs_gerais(conn: Any) -> None:
    for tech, nome in TECHS_GERAIS_VOROS:
        conn.cursor.execute(
            """
            INSERT INTO core.de_para_tech (tech, nome_exibicao, tipo, equipes_discador, atualizado_em)
            VALUES (%s, %s, 'geral', ARRAY[]::text[], NOW())
            ON CONFLICT (tech) DO UPDATE SET
                nome_exibicao = EXCLUDED.nome_exibicao,
                tipo = EXCLUDED.tipo,
                atualizado_em = NOW();
            """,
            (tech, nome),
        )
    conn.conexao.commit()


def enviar_para_db(arquivo: Path = ARQUIVO_PADRAO, incluir_zerados: bool = False) -> int:
    registros = carregar_registros(arquivo, incluir_zerados=incluir_zerados)
    if not registros:
        print("Nenhum registro com consumo encontrado para enviar ao banco.")
        return 0

    with conexao_rivex() as conn:
        _garantir_de_para_techs_gerais(conn)
        conn.cursor.execute(
            "DELETE FROM core.custos_operadora WHERE operadora = 'voros' AND tech = ANY(%s);",
            (list(REMAPA_TECH_VOROS.keys()),),
        )
        conn.conexao.commit()

        repo = DatabaseVenditore(conexao_compartilhada=conn, operadora="voros")
        total = repo.salvar_registros(registros)
        print(f"Persistidos {total} registros da Voros em core.custos_operadora.")

        conn.cursor.execute(
            """
            SELECT
                nome_operadora,
                data,
                tech,
                cliente_nome,
                custo_total,
                minutagem_total,
                custo_por_minuto,
                agentes_validos,
                custo_pa
            FROM resumo.vw_resumo_operadora
            WHERE nome_operadora = 'Voros'
            ORDER BY data DESC, tech;
            """
        )
        linhas = conn.cursor.fetchall()
        print(f"\nRegistros da Voros em resumo.vw_resumo_operadora ({len(linhas)} linhas):")
        for linha in linhas:
            op, dt, tech, cli, custo, mins, cpm, ag, cpa = linha
            print(
                f"  {dt} | {op} | tech={tech} | cliente={cli} | "
                f"custo=R$ {custo} | min={mins} | R$/min={cpm} | agentes={ag} | custo_pa={cpa}"
            )
    return total


def main() -> None:
    parser = argparse.ArgumentParser(
        description="Envia histórico da Voros para core.custos_operadora e valida vw_resumo_operadora."
    )
    parser.add_argument(
        "--arquivo",
        type=Path,
        default=ARQUIVO_PADRAO,
        help="Caminho do JSON gerado pela coleta (padrão: output/voros_historico.json).",
    )
    parser.add_argument(
        "--incluir-zerados",
        action="store_true",
        help="Inclui dias com custo e minutagem zerados na tabela core.custos_operadora.",
    )
    args = parser.parse_args()
    enviar_para_db(arquivo=args.arquivo, incluir_zerados=args.incluir_zerados)


if __name__ == "__main__":
    main()
