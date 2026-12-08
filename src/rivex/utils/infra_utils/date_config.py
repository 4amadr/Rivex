from __future__ import annotations

from datetime import date, timedelta


class DateConfig:
    @staticmethod
    def ontem() -> date:
        return date.today() - timedelta(days=1)

    @staticmethod
    def data_ipbox(dias_atras: int = 1, data_ref: date | None = None) -> str:
        ref = data_ref or (date.today() - timedelta(days=dias_atras))
        return ref.strftime("%Y%m%d")
