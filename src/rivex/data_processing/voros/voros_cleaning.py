from __future__ import annotations

from datetime import date
from decimal import Decimal
from typing import Mapping

from src.rivex.data_processing.venditore.venditore_cleaning import RegistroVenditore
from src.rivex.utils.infra_utils.parsers import parse_int_seguro, segundos_para_minutos_decimal
from src.rivex.utils.logging_config import TransformLogger
from src.rivex.utils.voros_utils import extrair_resumo_conta_detalhada

MAPA_LINHA_TECH_VOROS: dict[str, int] = {
    "21010896": 2966,
    "21010897": 2967,
    "21010898": 140401,
    "21010899": 123401,
}


class VorosCleaning:
    def __init__(
        self,
        mapa_linha_tech: Mapping[str, int] | None = None,
        operadora: str = "voros",
    ) -> None:
        self.operadora = (operadora or "voros").strip().lower() or "voros"
        self.mapa_linha_tech: dict[str, int] = dict(MAPA_LINHA_TECH_VOROS)
        if mapa_linha_tech:
            self.mapa_linha_tech.update(
                {str(k).strip(): parse_int_seguro(v) for k, v in mapa_linha_tech.items() if str(k).strip()}
            )
        self.transform_log = TransformLogger(self.operadora)

    def resolver_tech(self, linha_ip: str) -> int | None:
        return self.mapa_linha_tech.get((linha_ip or "").strip())

    def limpar_html_linha(
        self,
        linha_ip: str,
        html: str,
        data_ref: date,
    ) -> RegistroVenditore | None:
        resumo = extrair_resumo_conta_detalhada(html)
        if resumo is None:
            return None

        tech = self.resolver_tech(linha_ip)
        if tech is None:
            self.transform_log.log_conf.log_warning(
                "Linha Voros sem mapeamento de tech ignorada",
                {"linha_ip": linha_ip, "data": str(data_ref)},
            )
            return None

        tempo_segundos = parse_int_seguro(resumo["tempo_total_segundos"])
        custo = Decimal(resumo["custo"])
        minutagem = segundos_para_minutos_decimal(tempo_segundos)
        if custo <= Decimal("0.00") and minutagem <= Decimal("0.00"):
            return None

        return RegistroVenditore(
            operadora=self.operadora,
            tech=tech,
            linha_ip=linha_ip.strip(),
            data=data_ref,
            chamadas_tarifadas=parse_int_seguro(resumo["chamadas_tarifadas"]),
            minutagem=minutagem,
            tempo_total_segundos=tempo_segundos,
            custo=custo,
        )

    def limpar_coleta(
        self,
        paginas_por_linha: Mapping[str, str],
        data_ref: date,
    ) -> list[RegistroVenditore]:
        registros: list[RegistroVenditore] = []
        for linha_ip, html in paginas_por_linha.items():
            reg = self.limpar_html_linha(linha_ip, html, data_ref)
            if reg is not None:
                registros.append(reg)

        self.transform_log.log_conf.log_info(
            "TRANSFORM_VOROS_CONCLUIDO",
            {"data": str(data_ref), "total_registros": len(registros)},
        )
        return registros
