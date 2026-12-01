from __future__ import annotations

import time
from contextlib import contextmanager
from datetime import date
from typing import Any, Callable, Iterator, TypeVar

T = TypeVar("T")


class CronometroPipelines:
    """Mede e consolida o tempo de execução (em segundos) por pipeline."""

    def __init__(self, relogio: Callable[[], float] = time.perf_counter):
        self._relogio = relogio
        self._tempos: dict[str, float] = {}

    @contextmanager
    def medir_pipeline(self, nome: str) -> Iterator[None]:
        inicio = self._relogio()
        try:
            yield
        finally:
            duracao = max(0.0, self._relogio() - inicio)
            self.registrar(nome, duracao)

    def registrar(self, nome: str, duracao_segundos: float) -> float:
        """Registra (sobrescrevendo se já existir) a duração em segundos de uma pipeline."""
        chave = nome.strip().lower()
        if not chave:
            raise ValueError("O nome da pipeline não pode ser vazio.")
        if duracao_segundos < 0:
            raise ValueError("A duração da execução não pode ser negativa.")
        valor = round(float(duracao_segundos), 2)
        self._tempos[chave] = valor
        return valor

    def obter_tempo(self, nome: str) -> float | None:
        return self._tempos.get(nome.strip().lower())

    def obter_tempos(self) -> dict[str, float]:
        return dict(self._tempos)

    @property
    def tempo_total(self) -> float:
        return round(sum(self._tempos.values()), 2)

    def gerar_resumo(self, data_ref: date) -> dict[str, Any]:
        return {
            "data": data_ref,
            "tempos": self.obter_tempos(),
            "total": self.tempo_total,
        }


def medir_tempo_execucao(
    func: Callable[..., T],
    *args: Any,
    relogio: Callable[[], float] = time.perf_counter,
    **kwargs: Any,
) -> tuple[T, float]:
    inicio = relogio()
    resultado = func(*args, **kwargs)
    duracao = round(max(0.0, relogio() - inicio), 2)
    return resultado, duracao
