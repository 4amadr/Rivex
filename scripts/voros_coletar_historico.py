"""Coleta o histórico diário de consumo da operadora Voros desde o primeiro dia de uso.

Mapeamento validado contra `CONSUMO DIARIO JLJ.xlsx` (03/12/2026) + `core.de_para_tech`:
- 21010896 -> tech 2966   (tech geral Voros; 03/12: R$ 1.666,584 vs 1666.58)
- 21010897 -> tech 2967   (tech geral Voros 2; 03/12: R$ 45,642 vs 45.64)
- 21010898 -> tech 140401 (planilha 1401 -> TC Representação; 03/12: R$ 1.026,165 vs 1026.17)
- 21010899 -> tech 123401 (planilha 1234 -> Datateck; 03/12: R$ 0,00 vs 0.00)

Uso:
    .venv/Scripts/python.exe scripts/voros_coletar_historico.py
    .venv/Scripts/python.exe scripts/voros_coletar_historico.py --capturar-sessao
    .venv/Scripts/python.exe scripts/voros_coletar_historico.py --data-inicio 2026-11-01 --data-fim 2026-12-10
"""

from __future__ import annotations

import argparse
import csv
import json
import os
import re
import sys
import time
from datetime import date, datetime, timedelta
from decimal import Decimal, ROUND_HALF_UP
from pathlib import Path
from typing import Any

import requests
from dotenv import load_dotenv

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from scripts.voros_sessao_playwright import (
    SESSAO_ARQUIVO,
    URL_CONTA_DETALHADA,
    URL_POPUP_CONTA,
    obter_sessao_voros,
    salvar_sessao,
)

MAPA_VOIP_TECH: dict[str, int] = {
    "21010896": 2966,
    "21010897": 2967,
    "21010898": 140401,
    "21010899": 123401,
}

SAIDA_JSON = Path("output/voros_historico.json")
SAIDA_CSV = Path("output/voros_historico.csv")


def _parse_valor_brl(texto: str) -> Decimal:
    limpo = texto.replace("R$", "").strip().replace(".", "").replace(",", ".")
    return Decimal(limpo).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)


def _parse_duracao_segundos(html: str) -> int:
    m_linha = re.search(r"Dura(?:ç|&ccedil;)ão Total:(.*?)(?:</div>|\()", html, re.S | re.I)
    if not m_linha:
        m_min = re.search(r"\(\s*([\d.]+)\s+minutos\s*\)", html, re.I)
        if m_min:
            return int(m_min.group(1).replace(".", "")) * 60
        return 0

    trecho = re.sub(r"<[^>]+>", " ", m_linha.group(1))
    dias = re.search(r"(\d+)\s+dia", trecho, re.I)
    horas = re.search(r"(\d+)\s+hora", trecho, re.I)
    minutos = re.search(r"(\d+)\s+minuto", trecho, re.I)
    segundos = re.search(r"(\d+)\s+segundo", trecho, re.I)
    return (
        (int(dias.group(1)) * 86400 if dias else 0)
        + (int(horas.group(1)) * 3600 if horas else 0)
        + (int(minutos.group(1)) * 60 if minutos else 0)
        + (int(segundos.group(1)) if segundos else 0)
    )


def parse_popup_conta(html: str, num_voip: str, data_ref: date) -> dict[str, Any]:
    if "Registros" not in html and "Consumo Total" not in html:
        raise RuntimeError("Resposta inesperada da Voros (sessão expirada ou página de login).")

    m_reg = re.search(r"Registros\s+\d+\s*-\s*\d+\s+de\s+(\d+)", html)
    chamadas = int(m_reg.group(1)) if m_reg else 0

    if chamadas == 0:
        return {
            "operadora": "voros",
            "tech": MAPA_VOIP_TECH[num_voip],
            "linha_ip": num_voip,
            "data": data_ref.isoformat(),
            "chamadas_tarifadas": 0,
            "minutagem": "0.00",
            "tempo_total_segundos": 0,
            "custo": "0.00",
            "fixo_nacional": 0,
            "movel_nacional": 0,
            "total_ddi": 0,
        }

    tempo_segundos = _parse_duracao_segundos(html)
    minutagem = (Decimal(tempo_segundos) / Decimal(60)).quantize(
        Decimal("0.01"), rounding=ROUND_HALF_UP
    )
    if tempo_segundos == 0:
        m_min = re.search(r"\(\s*([\d.]+)\s+minutos\s*\)", html, re.I)
        if m_min:
            mins = int(m_min.group(1).replace(".", ""))
            tempo_segundos = mins * 60
            minutagem = Decimal(mins).quantize(Decimal("0.01"))

    m_cons = re.search(r"Consumo Total:(?:\s|<[^>]+>)*(R\$\s*[\d.,]+)", html)
    custo = _parse_valor_brl(m_cons.group(1)) if m_cons else Decimal("0.00")

    return {
        "operadora": "voros",
        "tech": MAPA_VOIP_TECH[num_voip],
        "linha_ip": num_voip,
        "data": data_ref.isoformat(),
        "chamadas_tarifadas": chamadas,
        "minutagem": f"{minutagem:.2f}",
        "tempo_total_segundos": tempo_segundos,
        "custo": f"{custo:.2f}",
        "fixo_nacional": 0,
        "movel_nacional": 0,
        "total_ddi": 0,
    }


def _criar_sessao_http(estado: dict[str, Any]) -> requests.Session:
    sessao = requests.Session()
    sessao.cookies.update(estado["cookies"])
    sessao.headers.update(
        {
            "User-Agent": str(estado["user_agent"]),
            "Referer": URL_CONTA_DETALHADA,
            "Origin": "http://seguro.voros.com.br",
        }
    )
    return sessao


def _sessao_ativa(sessao: requests.Session, timeout: int = 15) -> bool:
    try:
        r = sessao.get("http://seguro.voros.com.br/contaonline/app/index.php", timeout=timeout)
        return r.status_code == 200 and "conta_detalhada.php" in r.text
    except requests.RequestException:
        return False


def _carregar_ou_capturar_sessao(forcar_captura: bool = False) -> requests.Session:
    load_dotenv()
    if not forcar_captura and SESSAO_ARQUIVO.exists():
        estado = json.loads(SESSAO_ARQUIVO.read_text(encoding="utf-8"))
        sessao = _criar_sessao_http(estado)
        if _sessao_ativa(sessao):
            print(f"Sessão Voros ativa carregada de {SESSAO_ARQUIVO}.", flush=True)
            return sessao
        print("Sessão salva expirada ou travada; abrindo login manual para novo CAPTCHA...", flush=True)

    voip = os.getenv("VOROS_VOIP", "")
    senha = os.getenv("VOROS_SENHA", "")
    estado = obter_sessao_voros(voip=voip, senha=senha)
    salvar_sessao(estado)
    sessao = _criar_sessao_http(estado)
    if not _sessao_ativa(sessao):
        raise RuntimeError("Não foi possível validar a nova sessão da Voros após o login.")
    return sessao


def consultar_dia_voip(
    sessao: requests.Session,
    num_voip: str,
    data_ref: date,
    timeout: int = 60,
    tentativas: int = 3,
) -> dict[str, Any]:
    data_br = data_ref.strftime("%d/%m/%Y")
    payload = {
        "num_voip[]": num_voip,
        "tipo_ligacao": "",
        "nac_int": "",
        "di": data_br,
        "df": data_br,
        "consultar.x": "10",
        "consultar.y": "10",
    }
    ultimo_erro: Exception | None = None
    for tentativa in range(1, tentativas + 1):
        try:
            resp = sessao.post(URL_POPUP_CONTA, data=payload, timeout=timeout)
            resp.raise_for_status()
            return parse_popup_conta(resp.text, num_voip, data_ref)
        except Exception as exc:
            ultimo_erro = exc
            if tentativa < tentativas:
                time.sleep(2 * tentativa)
    raise RuntimeError(f"Falha ao consultar {num_voip} em {data_br}: {ultimo_erro}") from ultimo_erro


def _salvar_resultados(registros_por_chave: dict[tuple[str, str], dict[str, Any]]) -> None:
    SAIDA_JSON.parent.mkdir(parents=True, exist_ok=True)
    ordenados = sorted(
        registros_por_chave.values(),
        key=lambda r: (r["data"], r["tech"]),
    )
    SAIDA_JSON.write_text(
        json.dumps(ordenados, indent=2, ensure_ascii=False),
        encoding="utf-8",
    )
    campos = [
        "operadora",
        "tech",
        "linha_ip",
        "data",
        "chamadas_tarifadas",
        "minutagem",
        "tempo_total_segundos",
        "custo",
        "fixo_nacional",
        "movel_nacional",
        "total_ddi",
    ]
    with SAIDA_CSV.open("w", newline="", encoding="utf-8") as fp:
        writer = csv.DictWriter(fp, fieldnames=campos)
        writer.writeheader()
        writer.writerows(ordenados)


def coletar_historico(
    data_fim: date,
    data_inicio: date | None = None,
    max_dias_vazios: int = 10,
    forcar_captura: bool = False,
    sobrescrever: bool = False,
) -> list[dict[str, Any]]:
    sessao = _carregar_ou_capturar_sessao(forcar_captura=forcar_captura)

    registros_por_chave: dict[tuple[str, str], dict[str, Any]] = {}
    if not sobrescrever and SAIDA_JSON.exists():
        for item in json.loads(SAIDA_JSON.read_text(encoding="utf-8")):
            registros_por_chave[(item["data"], item["linha_ip"])] = item
        print(f"Checkpoint carregado: {len(registros_por_chave)} registros existentes.", flush=True)

    dias_vazios_consecutivos = 0
    encontrou_uso = False
    dia_atual = data_fim

    while True:
        if data_inicio and dia_atual < data_inicio:
            break

        dia_iso = dia_atual.isoformat()
        dia_tem_consumo = False
        resumo_dia: list[str] = []

        for num_voip, tech in MAPA_VOIP_TECH.items():
            chave = (dia_iso, num_voip)
            # Sempre re-consulta o dia atual (data_fim) pois o consumo pode estar em andamento
            if chave in registros_por_chave and dia_atual != data_fim:
                reg = registros_por_chave[chave]
            else:
                reg = consultar_dia_voip(sessao, num_voip, dia_atual)
                registros_por_chave[chave] = reg

            if reg["chamadas_tarifadas"] > 0 or Decimal(str(reg["custo"])) > 0:
                dia_tem_consumo = True
                resumo_dia.append(
                    f"tech {tech} ({num_voip}): R$ {reg['custo']} / {reg['minutagem']} min ({reg['chamadas_tarifadas']} ch)"
                )

        _salvar_resultados(registros_por_chave)

        if dia_tem_consumo:
            encontrou_uso = True
            dias_vazios_consecutivos = 0
            print(f"[{dia_iso}] " + " | ".join(resumo_dia), flush=True)
        else:
            dias_vazios_consecutivos += 1
            print(
                f"[{dia_iso}] sem consumo ({dias_vazios_consecutivos}/{max_dias_vazios} vazios)",
                flush=True,
            )
            if not data_inicio and encontrou_uso and dias_vazios_consecutivos >= max_dias_vazios:
                print(
                    f"Parando: {max_dias_vazios} dias consecutivos sem consumo antes do primeiro dia de uso.",
                    flush=True,
                )
                break

        dia_atual -= timedelta(days=1)

    ativos = [
        r
        for r in sorted(registros_por_chave.values(), key=lambda x: (x["data"], x["tech"]))
        if r["chamadas_tarifadas"] > 0 or Decimal(str(r["custo"])) > 0
    ]
    if ativos:
        print(
            f"\nColeta concluída! Primeiro dia com uso: {ativos[0]['data']} | "
            f"Último dia: {ativos[-1]['data']} | Registros com consumo: {len(ativos)}",
            flush=True,
        )
    else:
        print("\nColeta concluída, mas nenhum registro com consumo foi encontrado.", flush=True)

    print(f"Arquivos salvos: {SAIDA_JSON} e {SAIDA_CSV}", flush=True)
    return ativos


def main() -> None:
    parser = argparse.ArgumentParser(description="Coleta histórico diário da operadora Voros.")
    parser.add_argument(
        "--data-inicio",
        type=lambda s: datetime.strptime(s, "%Y-%m-%d").date(),
        default=None,
        help="Data inicial opcional (YYYY-MM-DD). Se omitida, para após N dias seguidos sem uso.",
    )
    parser.add_argument(
        "--data-fim",
        type=lambda s: datetime.strptime(s, "%Y-%m-%d").date(),
        default=date.today() - timedelta(days=1),
        help="Data final da coleta (YYYY-MM-DD, padrão: ontem).",
    )
    parser.add_argument(
        "--max-dias-vazios",
        type=int,
        default=10,
        help="Quantidade de dias consecutivos sem consumo para parar a busca retroativa (padrão: 10).",
    )
    parser.add_argument(
        "--capturar-sessao",
        action="store_true",
        help="Força abertura do Chrome para novo login com CAPTCHA.",
    )
    parser.add_argument(
        "--sobrescrever",
        action="store_true",
        help="Ignora checkpoint anterior em output/voros_historico.json.",
    )
    args = parser.parse_args()

    coletar_historico(
        data_fim=args.data_fim,
        data_inicio=args.data_inicio,
        max_dias_vazios=args.max_dias_vazios,
        forcar_captura=args.capturar_sessao,
        sobrescrever=args.sobrescrever,
    )


if __name__ == "__main__":
    main()
