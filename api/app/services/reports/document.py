from __future__ import annotations

import datetime as dt
from dataclasses import dataclass, field
from typing import Any, Literal

Fmt = Literal["money", "money0", "money3", "int", "num", "pct", "date", "text", "qty"]


def t(en: str, ar: str) -> dict[str, str]:
    return {"en": en, "ar": ar}


def pick(s: dict[str, str] | None, locale: str) -> str:
    if not s:
        return ""
    return s.get("ar" if locale == "ar" else "en") or s.get("en") or ""


@dataclass
class Kpi:
    key: str
    label: dict[str, str]
    value: float | None = None
    fmt: Fmt = "money"
    delta: float | None = None
    inverse: bool = False
    note: dict[str, str] | None = None
    unavailable: dict[str, str] | None = None

    def as_json(self) -> dict:
        return {"key": self.key, "label": self.label, "value": self.value, "format": self.fmt,
                "delta": self.delta, "inverse": self.inverse, "note": self.note,
                "unavailable": self.unavailable}


@dataclass
class Col:
    key: str
    label: dict[str, str]
    fmt: Fmt = "text"
    align: Literal["start", "end"] | None = None
    decimals: int | None = None

    def as_json(self) -> dict:
        return {"key": self.key, "label": self.label, "format": self.fmt,
                "decimals": self.decimals,
                "align": self.align or ("end" if self.fmt not in ("text", "date") else "start")}


@dataclass
class Table:
    columns: list[Col]
    rows: list[dict]
    total: int | None = None
    page: int = 1
    page_size: int | None = None
    totals_row: dict | None = None

    def __post_init__(self) -> None:
        for col in self.columns:
            if col.fmt == "money" and col.decimals is None:
                col.decimals = column_decimals(
                    [r.get(col.key) for r in self.rows]
                    + ([self.totals_row.get(col.key)] if self.totals_row else []))

    def as_json(self) -> dict:
        return {"columns": [c.as_json() for c in self.columns], "rows": self.rows,
                "total": self.total if self.total is not None else len(self.rows),
                "page": self.page, "page_size": self.page_size, "totals_row": self.totals_row}


@dataclass
class Chart:
    kind: Literal["line", "bar", "hbar", "donut", "stacked"]
    x: list[str]
    series: list[dict]
    x_format: Fmt = "text"

    def as_json(self) -> dict:
        return {"kind": self.kind, "x": self.x, "series": self.series, "x_format": self.x_format}


@dataclass
class Section:
    key: str
    title: dict[str, str]
    note: dict[str, str] | None = None
    chart: Chart | None = None
    table: Table | None = None
    findings: list[dict] = field(default_factory=list)

    @property
    def is_empty(self) -> bool:
        if self.table is not None and self.table.page_size:
            return False
        return (not self.findings
                and (self.table is None or not self.table.rows)
                and (self.chart is None or not self.chart.x))

    def as_json(self) -> dict:
        return {"key": self.key, "title": self.title, "note": self.note,
                "chart": self.chart.as_json() if self.chart else None,
                "table": self.table.as_json() if self.table else None,
                "findings": self.findings}


@dataclass
class Document:
    report: str
    title: dict[str, str]
    org: dict
    filters: dict
    generated_at: str
    currency: str = "JOD"
    summary: list[dict[str, str]] = field(default_factory=list)
    kpis: list[Kpi] = field(default_factory=list)
    sections: list[Section] = field(default_factory=list)
    notes: list[dict[str, str]] = field(default_factory=list)
    unavailable: list[dict] = field(default_factory=list)
    data_range: dict | None = None

    def prune(self) -> "Document":
        self.sections = [s for s in self.sections if not s.is_empty]
        return self

    def add_unavailable(self, metric: dict[str, str], why: dict[str, str]) -> None:
        self.unavailable.append({"metric": metric, "why": why})

    def as_json(self) -> dict:
        return {
            "report": self.report, "title": self.title, "org": self.org, "filters": self.filters,
            "generated_at": self.generated_at, "currency": self.currency,
            "data_range": self.data_range, "summary": self.summary,
            "kpis": [k.as_json() for k in self.kpis],
            "sections": [s.as_json() for s in self.sections],
            "notes": self.notes, "unavailable": self.unavailable,
        }


_AR_CURRENCY = "د.أ"
_EN_CURRENCY = "JD"


def _group(x: float, decimals: int) -> str:
    return f"{x:,.{decimals}f}"


def money_decimals(v: float) -> int:
    a = abs(v)
    return 0 if a >= 1000 else 1 if a >= 100 else 3


def column_decimals(values: list) -> int:
    sizes = [abs(float(v)) for v in values if isinstance(v, (int, float))]
    return money_decimals(max(sizes)) if sizes else 3


def fmt_value(v: Any, fmt: Fmt, locale: str = "en", decimals: int | None = None) -> str:
    if v is None or v == "":
        return "—"
    if fmt in ("text",):
        return str(v)
    if fmt == "date":
        return str(v)
    try:
        x = float(v)
    except (TypeError, ValueError):
        return str(v)
    if fmt == "pct":
        return f"{'' if x >= 0 else '−'}{abs(x):.1f}%"
    if fmt == "int":
        return _group(x, 0)
    if fmt in ("num", "qty"):
        return _group(x, 0) if float(x).is_integer() else _group(x, 2)
    d = (0 if fmt == "money0" else 3 if fmt == "money3" else
         decimals if decimals is not None else money_decimals(x))
    s = _group(x, d)
    return f"{s} {_AR_CURRENCY}" if locale == "ar" else f"{_EN_CURRENCY} {s}"


def raw_value(v: Any, fmt: Fmt) -> Any:
    if v is None:
        return None
    if fmt in ("text", "date"):
        return v
    try:
        return int(v) if fmt == "int" else round(float(v), 2 if fmt == "pct" else 3)
    except (TypeError, ValueError):
        return v


def xlsx_number_format(fmt: Fmt, decimals: int | None = None) -> str | None:
    if fmt == "money" and decimals is not None:
        return '#,##0' + ('.' + '0' * decimals if decimals else '')
    if fmt in ("money", "money3"):
        return '#,##0.000'
    if fmt == "money0":
        return '#,##0'
    if fmt == "int":
        return '#,##0'
    if fmt in ("num", "qty"):
        return '#,##0.##'
    if fmt == "pct":
        return '#,##0.0"%"'
    return None


def iso_now() -> str:
    return dt.datetime.now(dt.timezone(dt.timedelta(hours=3))).isoformat(timespec="seconds")
