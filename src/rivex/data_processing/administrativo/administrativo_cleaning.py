from __future__ import annotations

import re
import unicodedata
from datetime import date, datetime, timedelta, timezone
from typing import Any, Literal, Optional

from pydantic import BaseModel, ConfigDict, Field

from src.rivex.utils.infra_utils.parsers import parse_int_seguro
from src.rivex.utils.logging_config import TransformLogger

StatusCliente = Literal["ativo", "inativo", "cancelado"]

_REGEX_TITULO_CARD = re.compile(r"^\s*(\d{3,6})#(\d{1,3})\s*-\s*(.+?)\s*$")
_REGEX_TOTAL_LICENCAS = re.compile(
    r"TOTAL\s+DE\s+LICEN[ÇC]AS.*?(?:Discador[^:\n]*|Licen[çc]as[^:\n]*):\s*(\d+)",
    re.IGNORECASE | re.DOTALL,
)
_REGEX_TOTAL_ATIVO = re.compile(r"Total\s+ativo\s*:\s*(\d+)", re.IGNORECASE)

_PRIORIDADE_STATUS: dict[StatusCliente, int] = {
    "ativo": 3,
    "inativo": 2,
    "cancelado": 1,
}


class RegistroClienteCadastrado(BaseModel):
    model_config = ConfigDict(frozen=True)

    tech: int = Field(..., ge=0)
    tech_formatada: str = Field(..., min_length=1)
    cliente_nome: str = Field(..., min_length=1)
    licencas: Optional[int] = Field(default=None, ge=0)
    status: StatusCliente
    lista_trello: str = Field(..., min_length=1)
    card_id: str = Field(..., min_length=1)
    ultima_atividade: Optional[datetime] = None


def _normalizar_texto(texto: str) -> str:
    sem_acento = unicodedata.normalize("NFKD", texto or "")
    limpo = "".join(ch for ch in sem_acento if not unicodedata.combining(ch))
    return " ".join(limpo.lower().split())


def extrair_tech_e_nome(titulo_card: str) -> Optional[tuple[int, str, str]]:
    """Extrai (tech_int, tech_formatada, cliente_nome) exclusivamente do título do card."""
    match = _REGEX_TITULO_CARD.match(titulo_card or "")
    if not match:
        return None
    parte_base, parte_sub, nome = match.group(1), match.group(2), match.group(3).strip()
    if not nome:
        return None
    tech_formatada = f"{parte_base}#{parte_sub}"
    tech_int = parse_int_seguro(f"{parte_base}{parte_sub}")
    return tech_int, tech_formatada, nome


def parsear_ultima_atividade(valor: Any) -> Optional[datetime]:
    if not valor:
        return None
    if isinstance(valor, datetime):
        return valor if valor.tzinfo else valor.replace(tzinfo=timezone.utc)
    texto = str(valor).strip()
    if not texto:
        return None
    if texto.endswith("Z"):
        texto = f"{texto[:-1]}+00:00"
    try:
        dt = datetime.fromisoformat(texto)
        return dt if dt.tzinfo else dt.replace(tzinfo=timezone.utc)
    except ValueError:
        return None


def extrair_licencas_best_effort(card: dict[str, Any]) -> Optional[int]:
    """Tenta extrair quantidade de licenças sem requisições extras (best-effort)."""
    fontes: list[str] = []
    comentarios = card.get("comments")
    if isinstance(comentarios, list):
        for cm in comentarios:
            texto_cm = cm.get("text") if isinstance(cm, dict) else ""
            if texto_cm:
                fontes.append(str(texto_cm))

    desc = card.get("desc") or card.get("description") or ""
    if desc:
        fontes.append(str(desc))

    for texto in fontes:
        m_total = _REGEX_TOTAL_LICENCAS.search(texto)
        if m_total:
            return parse_int_seguro(m_total.group(1))
        m_ativo = _REGEX_TOTAL_ATIVO.search(texto)
        if m_ativo:
            return parse_int_seguro(m_ativo.group(1))
    return None


def classificar_status_lista(
    nome_lista: str,
    nomes_labels: list[str] | None = None,
) -> Optional[StatusCliente]:
    """Mapeia o nome da lista do Trello (e labels em listas transitórias) para o status."""
    lista_norm = _normalizar_texto(nome_lista)
    labels_norm = {_normalizar_texto(lb) for lb in (nomes_labels or []) if lb}

    if not lista_norm:
        return None

    if "cancelado" in lista_norm:
        return "cancelado"

    if "inativado" in lista_norm or "pendencia" in lista_norm:
        return "inativo"

    if (
        "concluido" in lista_norm
        or "equipes simples" in lista_norm
        or "teste" in lista_norm
        or "implantacao" in lista_norm
    ):
        return "ativo"

    if "feitos hoje" in lista_norm or "conferencia" in lista_norm:
        if "cancelar" in labels_norm:
            return "cancelado"
        if "inativar" in labels_norm:
            return "inativo"
        return "ativo"

    return None


def _extrair_nomes_labels(card: dict[str, Any]) -> list[str]:
    labels = card.get("labels") or []
    nomes: list[str] = []
    for lb in labels:
        if isinstance(lb, dict) and lb.get("name"):
            nomes.append(str(lb["name"]))
        elif isinstance(lb, str) and lb.strip():
            nomes.append(lb.strip())
    return nomes


class AdministrativoCleaning:
    def __init__(self, dias_cancelamento: int = 90) -> None:
        if dias_cancelamento < 0:
            raise ValueError("dias_cancelamento deve ser >= 0.")
        self.dias_cancelamento = dias_cancelamento
        self.transform_log = TransformLogger("administrativo")

    def limpar_cards(
        self,
        cards: list[dict[str, Any]],
        listas: list[dict[str, Any]],
        data_ref: date,
    ) -> list[RegistroClienteCadastrado]:
        mapa_listas = {
            str(lst.get("id") or ""): str(lst.get("name") or "")
            for lst in listas
            if lst.get("id")
        }
        limite_cancelamento = datetime(
            data_ref.year,
            data_ref.month,
            data_ref.day,
            tzinfo=timezone.utc,
        ) - timedelta(days=self.dias_cancelamento)

        por_tech: dict[int, RegistroClienteCadastrado] = {}

        for card in cards:
            if card.get("closed"):
                continue

            list_obj = card.get("list")
            if isinstance(list_obj, dict) and list_obj.get("name"):
                nome_lista = str(list_obj["name"])
            else:
                nome_lista = mapa_listas.get(str(card.get("idList") or ""), "")

            status = classificar_status_lista(nome_lista, _extrair_nomes_labels(card))
            if status is None:
                continue

            ultima_atividade = parsear_ultima_atividade(
                card.get("dateLastActivity") or card.get("lastActivityAt")
            )
            if status == "cancelado":
                if ultima_atividade is None or ultima_atividade < limite_cancelamento:
                    continue

            extraido = extrair_tech_e_nome(str(card.get("name") or ""))
            if extraido is None:
                continue

            tech_int, tech_formatada, cliente_nome = extraido
            card_id = str(card.get("id") or "")
            if not card_id:
                continue

            candidato = RegistroClienteCadastrado(
                tech=tech_int,
                tech_formatada=tech_formatada,
                cliente_nome=cliente_nome,
                licencas=extrair_licencas_best_effort(card),
                status=status,
                lista_trello=nome_lista,
                card_id=card_id,
                ultima_atividade=ultima_atividade,
            )

            existente = por_tech.get(tech_int)
            if existente is None or self._deve_substituir(existente, candidato):
                por_tech[tech_int] = candidato

        registros = sorted(por_tech.values(), key=lambda r: r.tech)
        for reg in registros:
            self.transform_log.registrar_limpeza_chamadas(
                {
                    "cliente": reg.cliente_nome,
                    "tech": reg.tech,
                    "status": reg.status,
                    "licencas": reg.licencas,
                }
            )
        return registros

    @staticmethod
    def _deve_substituir(
        atual: RegistroClienteCadastrado,
        candidato: RegistroClienteCadastrado,
    ) -> bool:
        prio_atual = _PRIORIDADE_STATUS[atual.status]
        prio_cand = _PRIORIDADE_STATUS[candidato.status]
        if prio_cand != prio_atual:
            return prio_cand > prio_atual
        if candidato.ultima_atividade and atual.ultima_atividade:
            return candidato.ultima_atividade > atual.ultima_atividade
        return candidato.ultima_atividade is not None and atual.ultima_atividade is None
