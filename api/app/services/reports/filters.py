"""The one filter vocabulary every report in the centre speaks.

The period, the branch and the comparison basis are resolved HERE, once, from
the query string, and the resolved dates travel into the builder, into the
response and into every exported file. That is what makes the PDF's header and
the screen's header agree: they are the same three dates.

Isolation: a branch id is only ever accepted after it has been read back from
`branches` for THIS organisation. A caller who edits the URL to another
business's branch gets a 404, not that business's numbers.
"""

from __future__ import annotations

import datetime as dt
from dataclasses import dataclass

from fastapi import HTTPException

from ... import db
from ...services import insights as I
from .document import t

PRESETS = ("today", "yesterday", "last_7", "last_30", "this_month", "last_month",
           "this_year", "custom")

PRESET_LABELS = {
    "today": t("Today", "اليوم"),
    "yesterday": t("Yesterday", "أمس"),
    "last_7": t("Last 7 days", "آخر 7 أيام"),
    "last_30": t("Last 30 days", "آخر 30 يوماً"),
    "this_month": t("This month", "الشهر الحالي"),
    "last_month": t("Last month", "الشهر السابق"),
    "this_year": t("This year", "السنة الحالية"),
    "custom": t("Custom period", "فترة مخصصة"),
}

COMPARE_LABELS = {
    "previous": t("the previous period of the same length", "الفترة السابقة المماثلة"),
    "year": t("the same period last year", "نفس الفترة من السنة الماضية"),
    "none": t("no comparison", "بدون مقارنة"),
}

# A period longer than this is refused: the reports read every sale in the
# window, and an unbounded range is how one tenant makes the database everyone
# else's problem.
MAX_SPAN_DAYS = 1100


@dataclass
class Period:
    start: dt.date
    end: dt.date
    preset: str

    @property
    def days(self) -> int:
        return (self.end - self.start).days + 1


@dataclass
class Filters:
    period: Period
    compare: str                      # previous | year | none
    prev: Period | None               # the comparison window, already resolved
    branch_id: str | None
    branch: dict | None               # {"id","name","name_ar"} when one is chosen
    anchor: dt.date                   # the day "today" means for this business

    def as_json(self) -> dict:
        return {
            "period": {
                "preset": self.period.preset,
                "label": PRESET_LABELS[self.period.preset],
                "start": self.period.start.isoformat(),
                "end": self.period.end.isoformat(),
                "days": self.period.days,
            },
            "compare": {
                "mode": self.compare,
                "label": COMPARE_LABELS[self.compare],
                "start": self.prev.start.isoformat() if self.prev else None,
                "end": self.prev.end.isoformat() if self.prev else None,
            },
            "branch": self.branch,
            "anchor": self.anchor.isoformat(),
        }


def _month_start(d: dt.date) -> dt.date:
    return d.replace(day=1)


def _prev_month(d: dt.date) -> tuple[dt.date, dt.date]:
    first = _month_start(d)
    last_prev = first - dt.timedelta(days=1)
    return _month_start(last_prev), last_prev


def _shift_year(d: dt.date) -> dt.date:
    try:
        return d.replace(year=d.year - 1)
    except ValueError:        # 29 February
        return d.replace(year=d.year - 1, day=28)


async def resolve(org_id: str, *, preset: str = "last_30", start: dt.date | None = None,
                  end: dt.date | None = None, compare: str = "previous",
                  branch_id: str | None = None) -> Filters:
    """Turn the query string into dates that every renderer will repeat."""
    if preset not in PRESETS:
        raise HTTPException(422, f"Unknown period: {preset}")
    if compare not in ("previous", "year", "none"):
        raise HTTPException(422, f"Unknown comparison: {compare}")

    # The same anchor the Dashboard uses, so a report and the Dashboard asked
    # for "last 30 days" cover the same 30 days.
    anchor = await I.window_end(org_id)

    if preset == "custom":
        if not (start and end):
            raise HTTPException(422, "A custom period needs both start and end")
        if start > end:
            start, end = end, start
    elif preset == "today":
        start = end = anchor
    elif preset == "yesterday":
        start = end = anchor - dt.timedelta(days=1)
    elif preset == "last_7":
        end, start = anchor, anchor - dt.timedelta(days=6)
    elif preset == "last_30":
        end, start = anchor, anchor - dt.timedelta(days=29)
    elif preset == "this_month":
        start, end = _month_start(anchor), anchor
    elif preset == "last_month":
        start, end = _prev_month(anchor)
    elif preset == "this_year":
        start, end = anchor.replace(month=1, day=1), anchor

    assert start is not None and end is not None
    span = (end - start).days + 1
    if span > MAX_SPAN_DAYS:
        raise HTTPException(422, f"That period is longer than {MAX_SPAN_DAYS} days")

    period = Period(start, end, preset)
    prev: Period | None = None
    if compare == "previous":
        prev = Period(start - dt.timedelta(days=span), start - dt.timedelta(days=1), preset)
    elif compare == "year":
        prev = Period(_shift_year(start), _shift_year(end), preset)

    branch = None
    if branch_id:
        # Read it back for THIS org before it reaches any query.
        branch = await db.fetchrow(
            "select id, name, name_ar from branches where id=$1 and org_id=$2", branch_id, org_id)
        if branch is None:
            raise HTTPException(404, "No such branch in this business")

    return Filters(period=period, compare=compare, prev=prev,
                   branch_id=str(branch["id"]) if branch else None, branch=branch, anchor=anchor)


def delta_pct(cur: float | None, prev: float | None) -> float | None:
    """Percent change, or None when the basis cannot carry one.

    A zero previous value does not make the change "infinite" or "100%": there
    is simply nothing to compare against, and the renderers print a dash.
    """
    if cur is None or prev in (None, 0):
        return None
    v = round(100.0 * (float(cur) - float(prev)) / abs(float(prev)), 1)
    return 0.0 if v == 0 else v    # never "-0.0"
