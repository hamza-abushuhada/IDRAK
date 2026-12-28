import datetime as dt
from dataclasses import dataclass, field
from decimal import Decimal
from typing import Any

from .records import Records
from .sheet import Sheet

AMMAN = dt.timezone(dt.timedelta(hours=3))


def no_returns() -> dict:
    return {"lines": 0, "invoices": 0, "value": Decimal("0")}


@dataclass
class Job:
    c: Any
    org_id: str
    upload_id: Any
    entity: str
    sheet: Sheet
    records: Records
    stats: dict
    returns: dict = field(default_factory=no_returns)
    branch: Any = None

    def count(self, key: str) -> None:
        self.stats[key] = self.stats.get(key, 0) + 1

    def returns_report(self) -> dict:
        return {**self.returns, "value": float(self.returns["value"]), "imported": True}
