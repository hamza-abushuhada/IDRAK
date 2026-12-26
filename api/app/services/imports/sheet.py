from collections import defaultdict
from decimal import Decimal

from ...cleaning.arabic import match_key
from .values import money, number


class Sheet:
    def __init__(self, headers: list[str], rows: list[list], mapping: dict, row_map: list[int], blocked: dict):
        self.headers = headers
        self.rows = rows
        self.row_map = row_map
        self.blocked: dict[int, tuple[str, str]] = blocked
        self.columns = {(mapping.get(h) or {}).get("field"): i
                        for i, h in enumerate(headers) if (mapping.get(h) or {}).get("field")}
        self.skipped: list[dict] = []
        self.usual_costs = self._usual_costs()

    def get(self, row, field: str) -> str | None:
        i = self.columns.get(field)
        return row[i].strip() if i is not None and i < len(row) and row[i] else None

    def number(self, row, field: str) -> float | None:
        return number(self.get(row, field))

    def money(self, row, field: str) -> Decimal | None:
        return money(self.get(row, field))

    def values(self, row, fields) -> dict:
        return {k: self.get(row, k) for k in fields if self.get(row, k)}

    def item_name(self, row) -> str | None:
        return self.get(row, "product" if "product" in self.columns else "category")

    def cost(self, row) -> float | None:
        cost = self.number(row, "cost")
        if cost is not None or "profit" not in self.columns:
            return cost
        quantity, profit = self.number(row, "quantity"), self.number(row, "profit")
        if not quantity or quantity <= 0 or profit is None:
            return None
        price, total = self.number(row, "unit_price"), self.number(row, "total")
        line = total if total is not None else (price * quantity if price is not None else None)
        if line is None or line - profit < 0:
            return None
        return (line - profit) / quantity

    def _usual_costs(self) -> dict[str, Decimal]:
        if "cost" not in self.columns and "profit" not in self.columns:
            return {}
        by_name: dict[str, list[Decimal]] = defaultdict(list)
        for row in self.rows:
            name, cost = self.item_name(row), money(self.cost(row))
            if name and cost is not None and cost >= 0:
                by_name[match_key(name)].append(cost)
        return {k: sorted(v)[len(v) // 2] for k, v in by_name.items()}

    def source_row(self, index: int) -> int:
        return self.row_map[index] if index < len(self.row_map) else index

    def skip(self, row_index: int | None, row, reason: str, reason_ar: str) -> None:
        data = {}
        for h in self.headers if row is not None else ():
            i = self.headers.index(h)
            if i < len(row) and row[i]:
                data[h] = str(row[i])[:120]
        self.skipped.append({"row": row_index, "reason": reason, "reason_ar": reason_ar, "data": data})
