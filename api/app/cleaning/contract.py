from __future__ import annotations

from pydantic import BaseModel

from . import parsers as P
from .arabic import clean_text, is_null
from .fields import kind_of

MAX_BAD_SHARE = 0.30
MIN_VALUES = 10
CHECKED = {"date", "unit_price", "total", "quantity", "cost"}


class ColumnViolation(BaseModel):
    column: str
    field: str
    bad: int
    total: int
    share: float
    examples: list[str] = []


class ContractResult(BaseModel):
    ok: bool = True
    max_bad_share: float = MAX_BAD_SHARE
    violations: list[ColumnViolation] = []


def _readable(kind: str, v: str) -> bool:
    if kind == "date":
        return bool(P.ISO_DATE.match(v))
    return bool(P.NUM_RE.match(v))


def check(headers: list[str], fields: dict[str, str | None], raw: list[list[str]], clean: list[list[str]],
          skip: set[int]) -> ContractResult:
    out = ContractResult()
    for ci, h in enumerate(headers):
        f = fields.get(h)
        if f not in CHECKED:
            continue
        kind = kind_of(f)
        total = bad = 0
        examples: list[str] = []
        for ri in range(len(raw)):
            if ri in skip:
                continue
            before = raw[ri][ci] if ci < len(raw[ri]) else ""
            if not clean_text(before) or is_null(before):
                continue
            total += 1
            after = clean[ri][ci] if ci < len(clean[ri]) else ""
            if not after or not _readable(kind, after):
                bad += 1
                if len(examples) < 3:
                    examples.append(str(before)[:40])
        if total >= MIN_VALUES and bad / total > MAX_BAD_SHARE:
            out.violations.append(ColumnViolation(column=h, field=f, bad=bad, total=total, share=round(bad / total, 3), examples=examples))
    out.ok = not out.violations
    return out
