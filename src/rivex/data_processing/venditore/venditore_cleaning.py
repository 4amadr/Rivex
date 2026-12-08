from __future__ import annotations

from datetime import date
from decimal import Decimal
from typing import Any

from pydantic import BaseModel, ConfigDict, Field

from src.rivex.domain.exceptions import ErroValidacaoResposta
from src.rivex.utils.beautiful_soup_utils.beautiful_soup_utils import parsear_html
from src.rivex.utils.infra_utils.parsers import (
    extrair_inteiro_digitos,
    parse_decimal_ptbr,
    parse_duracao_min_seg,
    parse_int_ptbr,
    segundos_para_minutos_decimal,
)
from src.rivex.utils.logging_config import TransformLogger


class RegistroVenditore(BaseModel):
    model_config = ConfigDict(frozen=True)

    operadora: str = Field(default="venditore", min_length=1)
    tech: int = Field(..., ge=0)
    linha_ip: str = Field(..., min_length=1)
    data: date
    chamadas_tarifadas: int = Field(..., ge=0)
    minutagem: Decimal = Field(..., ge=Decimal("0.00"))
    tempo_total_segundos: int = Field(..., ge=0)
    custo: Decimal = Field(..., ge=Decimal("0.00"))
    fixo_nacional: int = Field(default=0, ge=0)
    movel_nacional: int = Field(default=0, ge=0)
    total_ddi: int = Field(default=0, ge=0)


class VenditoreCleaning:
    def __init__(self, operadora: str = "venditore") -> None:
        self.operadora = (operadora or "venditore").strip().lower() or "venditore"
        self.transform_log = TransformLogger(self.operadora)

    def limpar_html_pagina(self, html: str, data_ref: date) -> list[RegistroVenditore]:
        tabela = parsear_html(html).select_one("table#tblMain")
        if tabela is None:
            return []

        registros: list[RegistroVenditore] = []
        for tr in tabela.select("tbody tr"):
            colunas = [td.get_text(strip=True) for td in tr.select("td")]
            if len(colunas) < 7 or not colunas[0]:
                continue

            linha_ip = colunas[0]
            tech = extrair_inteiro_digitos(linha_ip)
            if tech is None:
                raise ErroValidacaoResposta(f"Tech numérica não encontrada em '{linha_ip}'.")

            total_segundos = parse_duracao_min_seg(colunas[2])
            if total_segundos is None:
                raise ErroValidacaoResposta(f"Formato de Tempo Total inesperado: '{colunas[2]}'")

            registros.append(
                RegistroVenditore(
                    operadora=self.operadora,
                    tech=tech,
                    linha_ip=linha_ip,
                    data=data_ref,
                    chamadas_tarifadas=parse_int_ptbr(colunas[1]),
                    minutagem=segundos_para_minutos_decimal(total_segundos),
                    tempo_total_segundos=total_segundos,
                    custo=parse_decimal_ptbr(colunas[6]),
                    fixo_nacional=parse_int_ptbr(colunas[3]),
                    movel_nacional=parse_int_ptbr(colunas[4]),
                    total_ddi=parse_int_ptbr(colunas[5]),
                )
            )
        return registros

    def limpar_coleta(
        self,
        paginas_html: list[dict[str, Any]],
        data_ref: date,
    ) -> list[RegistroVenditore]:
        por_tech: dict[int, RegistroVenditore] = {}

        for pagina in paginas_html:
            if pagina.get("sem_registros"):
                continue
            for reg in self.limpar_html_pagina(pagina.get("html") or "", data_ref):
                por_tech[reg.tech] = reg
                self.transform_log.registrar_limpeza_chamadas(
                    {
                        "cliente": reg.linha_ip,
                        "tech": reg.tech,
                        "data": str(reg.data),
                        "chamadas": reg.chamadas_tarifadas,
                    }
                )

        return list(por_tech.values())
