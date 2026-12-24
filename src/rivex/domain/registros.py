from __future__ import annotations

import random
from datetime import date, datetime
from decimal import Decimal, InvalidOperation
from typing import Any, Literal, Optional, Protocol, runtime_checkable

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

HORA_INICIO_FUNCIONAMENTO: int = 9
HORA_FIM_FUNCIONAMENTO: int = 18  # exclusivo: faixas 09h..17h (09:00:00 até 17:59:59)


def gerar_id_cliente() -> int:
    """Gera um ID numérico randômico de até 5 dígitos (10000 a 99999)."""
    return random.randint(10000, 99999)


class ClienteRegistro(BaseModel):
    """Contrato canônico de métricas consolidadas de um cliente/fila no discador."""

    model_config = ConfigDict(frozen=True)

    id: int = Field(default_factory=gerar_id_cliente, ge=0, le=999999)
    discador: Literal["Callix", "IPBox", "Vonix"]
    tech: int = Field(default=0, ge=0)
    cliente: str = Field(..., min_length=1)
    data: date
    chamadas: int = Field(..., ge=0)
    aceitas: int = Field(..., ge=0)
    recusadas: int = Field(..., ge=0)
    abandonadas: int = Field(..., ge=0)
    agressividade: float = Field(..., ge=0.0)
    operadores_contratados: int = Field(default=0, ge=0)
    lucro_empresa: Decimal = Field(default=Decimal("0.00"), ge=Decimal("0"))
    rota_cliente: Optional[str] = None

    @field_validator("cliente", mode="before")
    @classmethod
    def _normalizar_cliente(cls, valor: Any) -> str:
        if valor is None:
            raise ValueError("Campo 'cliente' não pode ser nulo.")
        texto = str(valor).strip()
        if not texto:
            raise ValueError("Campo 'cliente' não pode ser vazio.")
        return texto

    @field_validator("tech", mode="before")
    @classmethod
    def _normalizar_tech(cls, valor: Any) -> int:
        if valor is None or valor == "":
            return 0
        return int(valor)

    @field_validator("lucro_empresa", mode="before")
    @classmethod
    def _normalizar_lucro(cls, valor: Any) -> Decimal:
        if valor is None or (isinstance(valor, str) and not valor.strip()):
            return Decimal("0.00")
        try:
            dec = Decimal(str(valor).strip())
            if not dec.is_finite():
                raise ValueError(f"Valor inválido para 'lucro_empresa': {valor!r}")
            return dec.quantize(Decimal("0.01"))
        except InvalidOperation as erro:
            raise ValueError(f"Valor inválido para 'lucro_empresa': {valor!r}") from erro

    @model_validator(mode="after")
    def _garantir_tech_ou_id(self) -> "ClienteRegistro":
        if self.tech == 0 and self.discador == "Callix":
            object.__setattr__(self, "tech", self.id)
        return self


class OperadorRegistro(BaseModel):
    """Contrato canônico de produtividade de um operador vinculado a um cliente."""

    model_config = ConfigDict(frozen=True)

    id: int = Field(default=0, ge=0, le=999999)
    discador: Literal["Callix", "IPBox", "Vonix"]
    tech: int = Field(default=0, ge=0)
    cliente: str = Field(..., min_length=1)
    data: date
    nome_operador: str = Field(..., min_length=1)
    chamada_aceita: int = Field(..., ge=0)
    operador_id: Optional[str] = None

    @field_validator("operador_id", mode="before")
    @classmethod
    def _normalizar_operador_id(cls, valor: Any) -> Optional[str]:
        if valor is None:
            return None
        texto = str(valor).strip()
        return texto or None

    @field_validator("cliente", "nome_operador", mode="before")
    @classmethod
    def _normalizar_texto(cls, valor: Any) -> str:
        if valor is None:
            raise ValueError("Campo textual obrigatório não pode ser nulo.")
        texto = str(valor).strip()
        if not texto:
            raise ValueError("Campo textual obrigatório não pode ser vazio.")
        return texto

    @field_validator("tech", mode="before")
    @classmethod
    def _normalizar_tech(cls, valor: Any) -> int:
        if valor is None or valor == "":
            return 0
        return int(valor)

    @model_validator(mode="after")
    def _garantir_tech_ou_id(self) -> "OperadorRegistro":
        if self.tech == 0 and self.discador == "Callix":
            object.__setattr__(self, "tech", self.id)
        return self


class InfoChamadaRegistro(BaseModel):
    """Contrato canônico de uma chamada individual limpa para Silver (``core.info_chamadas`` / ``core.chamadas_mudas``)."""

    model_config = ConfigDict(frozen=True)

    discador: Literal["callix", "ipbox", "vonix"]
    tech: int = Field(default=0, ge=0)
    equipe: str = Field(..., min_length=1)
    chamada_id: str = Field(..., min_length=1)
    data: date
    iniciada_em: Optional[datetime] = None
    operador: str = Field(default="Desconhecido", min_length=1)
    numero: str = Field(default="")
    duracao_total: Optional[int] = Field(default=None, ge=0)
    duracao_atendimento: Optional[int] = Field(default=None, ge=0)
    encerramento_codigo: Optional[int] = None
    encerramento_descricao: str = Field(default="Desconhecido", min_length=1)
    audio_link: Optional[str] = None

    @field_validator("discador", mode="before")
    @classmethod
    def _normalizar_discador(cls, valor: Any) -> str:
        return str(valor or "").strip().lower()

    @field_validator("equipe", "chamada_id", mode="before")
    @classmethod
    def _normalizar_obrigatorio(cls, valor: Any) -> str:
        if valor is None:
            raise ValueError("Campo obrigatório de chamada não pode ser nulo.")
        texto = str(valor).strip()
        if not texto:
            raise ValueError("Campo obrigatório de chamada não pode ser vazio.")
        return texto

    @field_validator("operador", "encerramento_descricao", mode="before")
    @classmethod
    def _normalizar_texto_com_fallback(cls, valor: Any) -> str:
        texto = str(valor).strip() if valor is not None else ""
        return texto or "Desconhecido"

    @field_validator("numero", mode="before")
    @classmethod
    def _normalizar_numero(cls, valor: Any) -> str:
        return str(valor).strip() if valor is not None else ""

    @field_validator("audio_link", mode="before")
    @classmethod
    def _normalizar_opcional(cls, valor: Any) -> Optional[str]:
        if valor is None:
            return None
        texto = str(valor).strip()
        return texto or None

    @field_validator("tech", mode="before")
    @classmethod
    def _normalizar_tech(cls, valor: Any) -> int:
        if valor is None or valor == "":
            return 0
        return int(valor)


class ChamadaHoraRegistro(BaseModel):
    """Contrato canônico de métricas horárias de um cliente/fila no discador."""

    model_config = ConfigDict(frozen=True)

    id: int = Field(default=0, ge=0, le=999999)
    discador: Literal["Callix", "IPBox", "Vonix"]
    tech: int = Field(default=0, ge=0)
    cliente: str = Field(..., min_length=1)
    data: date
    hora: int = Field(..., ge=0, le=23)
    chamadas: int = Field(..., ge=0)
    aceitas: int = Field(..., ge=0)
    recusadas: int = Field(..., ge=0)
    abandonadas: int = Field(..., ge=0)
    taxa_completamento: float = Field(default=0.0, ge=0.0, le=100.0)
    rota_cliente: Optional[str] = None

    @field_validator("cliente", mode="before")
    @classmethod
    def _normalizar_cliente(cls, valor: Any) -> str:
        if valor is None:
            raise ValueError("Campo 'cliente' não pode ser nulo.")
        texto = str(valor).strip()
        if not texto:
            raise ValueError("Campo 'cliente' não pode ser vazio.")
        return texto

    @field_validator("tech", mode="before")
    @classmethod
    def _normalizar_tech(cls, valor: Any) -> int:
        if valor is None or valor == "":
            return 0
        return int(valor)

    @model_validator(mode="after")
    def _finalizar_campos(self) -> "ChamadaHoraRegistro":
        if self.tech == 0 and self.discador == "Callix":
            object.__setattr__(self, "tech", self.id)
        taxa = round((self.aceitas / self.chamadas) * 100.0, 2) if self.chamadas > 0 else 0.0
        object.__setattr__(self, "taxa_completamento", min(100.0, max(0.0, taxa)))
        return self

class ResumoExecucao(BaseModel):
    """Resumo estruturado da execução de uma pipeline."""

    pipeline: str
    data: Optional[date] = None
    total: int = 0
    persistidos: int = 0
    falhas: list[str] = Field(default_factory=list)
    erro_fatal: Optional[str] = None

    @property
    def teve_falha(self) -> bool:
        return self.erro_fatal is not None or len(self.falhas) > 0


class ResultadoExtracao(BaseModel):
    """Resultado encapsulado da camada de extração com isolamento de falhas por cliente."""

    dados_brutos: dict[str, Any] = Field(default_factory=dict)
    falhas_extracao: list[str] = Field(default_factory=list)

    @property
    def teve_falha(self) -> bool:
        return len(self.falhas_extracao) > 0


@runtime_checkable
class ExtractorProtocol(Protocol):
    """Contrato mínimo que todo extrator de discador deve implementar."""

    def extrair(self, data: date) -> ResultadoExtracao:
        ...


@runtime_checkable
class TransformerProtocol(Protocol):
    """Contrato canônico que todo higienizador/transformador de discador deve implementar."""

    def transformar(
        self,
        dados_brutos: dict[str, Any],
        data_ref: date,
    ) -> tuple[ClienteRegistro, list[OperadorRegistro]]:
        ...


@runtime_checkable
class PipelineProtocol(Protocol):
    """Contrato mínimo que toda pipeline de discador deve implementar."""

    nome: str

    def executar(self, data: date) -> ResumoExecucao:
        ...
