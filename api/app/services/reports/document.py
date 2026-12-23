"""The report document: one shape, four renderers.

Every report in the centre is built once, as a `Document`, and then handed to
the JSON response, the PDF writer, the XLSX writer and the CSV writer. That is
the whole reason this module exists: a figure can only differ between the
screen and the file if some renderer recomputes it, so no renderer computes
anything. They format what the builder put here.

A metric that the data cannot support is NOT a zero. It is `unavailable(...)`,
which carries the reason to every renderer, and every renderer prints the
reason instead of a number.
"""

from __future__ import annotations

import datetime as dt
from dataclasses import dataclass, field
from typing import Any, Literal

# How a value is to be shown. The renderers share these names; nothing else
# decides decimals or the currency mark.
Fmt = Literal["money", "money0", "money3", "int", "num", "pct", "date", "text", "qty"]


def t(en: str, ar: str) -> dict[str, str]:
    """A bilingual string. Reports are written in both languages, always."""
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
    delta: float | None = None          # % change against the comparison basis
    inverse: bool = False               # a rise is bad (returns, discounts)
    note: dict[str, str] | None = None
    unavailable: dict[str, str] | None = None   # why there is no number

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
    decimals: int | None = None     # set by Table, from the column's own rows

    def as_json(self) -> dict:
        return {"key": self.key, "label": self.label, "format": self.fmt,
                "decimals": self.decimals,
                "align": self.align or ("end" if self.fmt not in ("text", "date") else "start")}


@dataclass
class Table:
    columns: list[Col]
    rows: list[dict]
    total: int | None = None            # rows before paging, when paged
    page: int = 1
    page_size: int | None = None
    totals_row: dict | None = None      # a footer line, already computed

    def __post_init__(self) -> None:
        # Decided once, here, so the screen, the PDF, the workbook and the CSV
        # all round a column the same way without each working it out again.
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
    series: list[dict]                  # {"name": t(), "data": [...], "format": Fmt}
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
    findings: list[dict] = field(default_factory=list)   # {"title":t(),"body":t(),"amount":float|None,"tone":str}

    @property
    def is_empty(self) -> bool:
        """A heading with nothing under it. Better dropped than printed blank."""
        if self.table is not None and self.table.page_size:
            # A paged table stays even on an empty page: the reader still needs
            # the row count and the pager to step back to a page that has rows.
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
    unavailable: list[dict] = field(default_factory=list)   # {"metric":t(),"why":t()}
    data_range: dict | None = None

    def prune(self) -> "Document":
        """Drop sections that came out empty.

        A quiet month leaves some sections with no rows at all. Printing the
        heading anyway — in the PDF especially — reads as a bug in the report
        rather than as a fact about the business, which the summary and the
        notes state plainly instead.
        """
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


# ── formatting, shared by the PDF, XLSX and CSV writers ──────────────────────
#
# The web app formats with its own `jd()`/`num()`, which follow exactly these
# rules (Latin digits, three decimals for money under 100, a thousands comma).
# Keeping them in step is what makes "the file says what the screen says" true.

_AR_CURRENCY = "د.أ"
_EN_CURRENCY = "JD"


def _group(x: float, decimals: int) -> str:
    return f"{x:,.{decimals}f}"


def money_decimals(v: float) -> int:
    """How many fils to show for an amount of this size.

    JD 48,916.406 is noise; JD 0.375 without its fils is wrong. The rule is the
    one a Jordanian shopkeeper uses out loud: thousands round to the dinar,
    hundreds to the piastre, and small change keeps all three places.
    """
    a = abs(v)
    return 0 if a >= 1000 else 1 if a >= 100 else 3


def column_decimals(values: list) -> int:
    """One decimal count for a whole money column, taken from its largest row.

    Picking per cell leaves a column reading 896.4 above 83.403, which looks
    like two different kinds of number rather than one. A reader compares down
    a column, so the column decides.
    """
    sizes = [abs(float(v)) for v in values if isinstance(v, (int, float))]
    return money_decimals(max(sizes)) if sizes else 3


def fmt_value(v: Any, fmt: Fmt, locale: str = "en", decimals: int | None = None) -> str:
    """One value as text. `None` is an em dash — never a zero.

    `decimals` overrides the per-amount rule, so a money column can print all
    of its rows to the same place. See `column_decimals`.
    """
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
    """The value a spreadsheet should hold: a number stays a number."""
    if v is None:
        return None
    if fmt in ("text", "date"):
        return v
    try:
        # A receipt count is a whole number of receipts; writing 2426.0 into a
        # cell invites a spreadsheet to average it into something fractional.
        # Money is kept to the fils and a share to two places: what a division
        # leaves after that (2037.200022976841) is not a figure anybody recorded.
        return int(v) if fmt == "int" else round(float(v), 2 if fmt == "pct" else 3)
    except (TypeError, ValueError):
        return v


def xlsx_number_format(fmt: Fmt, decimals: int | None = None) -> str | None:
    """The cell format, so a workbook column rounds as the screen does."""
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
    """Amman time, which is the clock every figure in IDRAK is keyed to."""
    return dt.datetime.now(dt.timezone(dt.timedelta(hours=3))).isoformat(timespec="seconds")
