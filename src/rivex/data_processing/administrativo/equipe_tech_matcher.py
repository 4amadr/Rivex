from __future__ import annotations

import re
import unicodedata
from collections import defaultdict
from typing import Iterable, Literal, Optional

from pydantic import BaseModel, ConfigDict, Field, field_validator

from src.rivex.utils.infra_utils.parsers import parse_int_seguro

DiscadorNome = Literal["vonix", "callix", "ipbox"]
OrigemVinculo = Literal[
    "manual",
    "de_para_tech",
    "regex_equipe",
    "historico_confiavel",
    "nome_normalizado",
    "pendente",
]
NivelConfianca = Literal["alta", "media", "pendente"]

_REGEX_TECH_EQUIPE = re.compile(r"\b(\d{3,4})#(\d{1,2})\b")
_REGEX_PARENTESES = re.compile(r"\([^)]*\)")
_REGEX_NAO_ALFANUM = re.compile(r"[^a-z0-9]+")


def normalizar_chave_nome(texto: Optional[str]) -> str:
    """Normaliza nome de cliente/equipe para comparação sem acentos ou pontuação."""
    if not texto:
        return ""
    sem_acentos = (
        unicodedata.normalize("NFKD", str(texto))
        .encode("ascii", "ignore")
        .decode("ascii")
    )
    return _REGEX_NAO_ALFANUM.sub("", sem_acentos.lower())


def extrair_tech_da_equipe(equipe: str) -> Optional[int]:
    """Extrai tech inteira (ex.: ``2520#01`` -> ``252001``) quando embutida no nome da equipe."""
    match = _REGEX_TECH_EQUIPE.search(equipe or "")
    if not match:
        return None
    prefixo = parse_int_seguro(match.group(1))
    sufixo = parse_int_seguro(match.group(2))
    return prefixo * 100 + sufixo


class ClienteCadastradoResumo(BaseModel):
    model_config = ConfigDict(frozen=True)

    tech: int = Field(..., ge=1)
    tech_formatada: str = ""
    cliente_nome: str = Field(..., min_length=1)
    status: str = "ativo"


class EquipeDiscadorOrigem(BaseModel):
    model_config = ConfigDict(frozen=True)

    discador: DiscadorNome
    equipe: str = Field(..., min_length=1)
    techs_historicos: tuple[int, ...] = ()

    @field_validator("equipe", mode="before")
    @classmethod
    def _limpar_equipe(cls, valor: str) -> str:
        texto = str(valor or "").strip()
        if not texto:
            raise ValueError("Campo 'equipe' não pode ser vazio.")
        return texto


class VinculoEquipeTech(BaseModel):
    model_config = ConfigDict(frozen=True)

    discador: DiscadorNome
    equipe: str = Field(..., min_length=1)
    tech: Optional[int] = Field(default=None, ge=1)
    origem_vinculo: OrigemVinculo = "pendente"
    confianca: NivelConfianca = "pendente"


def _detectar_techs_poluidas(
    equipes: Iterable[EquipeDiscadorOrigem],
    minimo_raizes_distintas: int = 3,
) -> dict[DiscadorNome, set[int]]:
    """Identifica techs históricas compartilhadas por equipes sem relação (ex.: 114601 no Callix)."""
    raizes_por_tech: dict[DiscadorNome, dict[int, set[str]]] = defaultdict(
        lambda: defaultdict(set)
    )
    for item in equipes:
        chave = normalizar_chave_nome(item.equipe)
        raiz = chave[:4] if len(chave) >= 4 else chave
        for tech in item.techs_historicos:
            if tech > 0:
                raizes_por_tech[item.discador][tech].add(raiz)

    poluidas: dict[DiscadorNome, set[int]] = defaultdict(set)
    for discador, mapa in raizes_por_tech.items():
        for tech, raizes in mapa.items():
            if len(raizes) >= minimo_raizes_distintas:
                poluidas[discador].add(tech)
    return poluidas


def _desambiguar_candidatos_nome(
    candidatos: list[ClienteCadastradoResumo],
) -> Optional[ClienteCadastradoResumo]:
    if len(candidatos) == 1:
        return candidatos[0]
    modernos = [c for c in candidatos if c.tech >= 100000]
    if len(modernos) == 1:
        return modernos[0]
    pool = modernos or candidatos
    ativos = [c for c in pool if (c.status or "").strip().lower() == "ativo"]
    if len(ativos) == 1:
        return ativos[0]
    return None


def resolver_vinculos_equipe_tech(
    clientes_cadastrados: Iterable[ClienteCadastradoResumo],
    equipes_discadores: Iterable[EquipeDiscadorOrigem],
    de_para_equipe_tech: Optional[dict[str, int]] = None,
) -> list[VinculoEquipeTech]:
    """Resolve de forma determinística o vínculo ``(discador, equipe) -> tech``."""
    lista_clientes = list(clientes_cadastrados)
    lista_equipes = list(equipes_discadores)
    de_para_norm = {
        str(eq).strip().lower(): parse_int_seguro(tech)
        for eq, tech in (de_para_equipe_tech or {}).items()
        if str(eq).strip() and tech is not None
    }

    clientes_por_tech: dict[int, ClienteCadastradoResumo] = {
        c.tech: c for c in lista_clientes
    }
    clientes_por_nome: dict[str, list[ClienteCadastradoResumo]] = defaultdict(list)
    for cliente in lista_clientes:
        chaves = {
            normalizar_chave_nome(cliente.cliente_nome),
            normalizar_chave_nome(_REGEX_PARENTESES.sub("", cliente.cliente_nome)),
        }
        for chave in chaves:
            if chave:
                clientes_por_nome[chave].append(cliente)

    poluidas_por_discador = _detectar_techs_poluidas(lista_equipes)

    resultados: list[VinculoEquipeTech] = []
    vistos: set[tuple[str, str]] = set()

    for item in lista_equipes:
        chave_unica = (item.discador, item.equipe)
        if chave_unica in vistos:
            continue
        vistos.add(chave_unica)

        # 1. Mapeamento explícito em clientes.de_para_tech
        tech_de_para = de_para_norm.get(item.equipe.lower())
        if tech_de_para is not None and tech_de_para in clientes_por_tech:
            resultados.append(
                VinculoEquipeTech(
                    discador=item.discador,
                    equipe=item.equipe,
                    tech=tech_de_para,
                    origem_vinculo="de_para_tech",
                    confianca="alta",
                )
            )
            continue

        # 2. Tech embutida no nome da equipe (ex.: IPBox "2520#01 - Conquista Con")
        tech_regex = extrair_tech_da_equipe(item.equipe)
        if tech_regex is not None and tech_regex in clientes_por_tech:
            resultados.append(
                VinculoEquipeTech(
                    discador=item.discador,
                    equipe=item.equipe,
                    tech=tech_regex,
                    origem_vinculo="regex_equipe",
                    confianca="alta",
                )
            )
            continue

        # 3. Histórico confiável (tech >= 100000, cadastrada e não poluída no discador)
        poluidas = poluidas_por_discador.get(item.discador, set())
        hist_validas = sorted(
            {
                t
                for t in item.techs_historicos
                if t >= 100000 and t in clientes_por_tech and t not in poluidas
            }
        )
        if len(hist_validas) == 1:
            resultados.append(
                VinculoEquipeTech(
                    discador=item.discador,
                    equipe=item.equipe,
                    tech=hist_validas[0],
                    origem_vinculo="historico_confiavel",
                    confianca="alta",
                )
            )
            continue

        # 4. Nome normalizado exato contra clientes.clientes_cadastrados
        chave_equipe = normalizar_chave_nome(item.equipe)
        candidatos = clientes_por_nome.get(chave_equipe, [])
        escolhido = _desambiguar_candidatos_nome(candidatos) if candidatos else None
        if escolhido is not None:
            resultados.append(
                VinculoEquipeTech(
                    discador=item.discador,
                    equipe=item.equipe,
                    tech=escolhido.tech,
                    origem_vinculo="nome_normalizado",
                    confianca="alta" if len(candidatos) == 1 else "media",
                )
            )
            continue

        # 5. Sem match confiável -> registra como pendente para revisão manual
        resultados.append(
            VinculoEquipeTech(
                discador=item.discador,
                equipe=item.equipe,
                tech=None,
                origem_vinculo="pendente",
                confianca="pendente",
            )
        )

    return resultados
