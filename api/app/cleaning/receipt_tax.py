from __future__ import annotations

from dataclasses import dataclass, field
from decimal import ROUND_HALF_UP, Decimal, InvalidOperation

from .engine import TAX_RATES

FILS = Decimal("0.001")
PAID_TOL = Decimal("0.011")
RATE_TOL = Decimal("0.0061")
RATES = tuple(r for r in TAX_RATES if r)


@dataclass
class Line:
    goods: Decimal
    tax: str | None
    total: Decimal | None = None


@dataclass
class Receipt:
    goods: Decimal
    lines: list[Line]
    shared: bool = False
    options: dict = field(default_factory=dict)


def _amount(raw: str | None) -> Decimal | None:
    try:
        v = Decimal(str(raw).strip())
    except (InvalidOperation, ValueError):
        return None
    return abs(v).quantize(FILS, rounding=ROUND_HALF_UP) if v.is_finite() else None


def _percent(raw: str | None) -> Decimal | None:
    s = str(raw or "").strip().replace("٪", "%")
    if "%" not in s:
        return None
    v = _amount(s.replace("%", ""))
    return v / 100 if v is not None and v < 100 else None


def _inside(goods: Decimal, rate: Decimal) -> Decimal:
    return goods - goods / (1 + rate)


def has_tax(lines: list[Line]) -> bool:
    return any((_percent(ln.tax) or _amount(ln.tax) or 0) > 0 for ln in lines)


def gap(lines: list[Line]) -> str | None:
    cells = [str(ln.tax or "").strip().strip("-–—") for ln in lines]
    if any(c and _percent(c) is None and _amount(c) is None for c in cells):
        return "garbled"
    return None if any(cells) else "blank"


def _by_rate(parts: list[tuple[Decimal, Decimal]]) -> set[str]:
    out = set()
    for mode, at in (("added", lambda g, r: g * r), ("included", _inside)):
        if all(any(abs(t - at(g, r)) <= RATE_TOL for r in RATES) for g, t in parts if t > 0):
            out.add(mode)
    return out


def _options(rc: Receipt) -> dict[tuple[str, str], Decimal]:
    totals = [ln.total for ln in rc.lines]
    paid: set[Decimal] = set()
    if all(t is not None for t in totals):
        paid.add(sum(abs(t) for t in totals))
        if len(set(totals)) == 1:
            paid.add(abs(totals[0]))
    amounts: dict[str, list[tuple[Decimal, Decimal]]] = {}
    rates = [_percent(ln.tax) for ln in rc.lines]
    if any(rates):
        whole = sum(ln.goods for ln in rc.lines)
        share = rc.goods / whole if whole else Decimal(1)
        out = {}
        for mode, at in (("added", lambda g, r: g * r), ("included", _inside)):
            tax = sum(at(ln.goods * share, r) for ln, r in zip(rc.lines, rates) if r)
            tax = Decimal(tax).quantize(FILS, rounding=ROUND_HALF_UP)
            expect = rc.goods + tax if mode == "added" else rc.goods
            if not paid or any(abs(p - expect) <= PAID_TOL for p in paid):
                out[("line", mode)] = tax
        return out
    taxes = [_amount(ln.tax) or Decimal(0) for ln in rc.lines]
    amounts["line"] = [(ln.goods, t) for ln, t in zip(rc.lines, taxes)]
    if len(taxes) > 1 and len(set(taxes)) == 1 and not rc.shared:
        amounts["receipt"] = [(rc.goods, taxes[0])]
    out = {}
    for spread, parts in amounts.items():
        tax = sum(t for _g, t in parts)
        if not 0 < tax < rc.goods:
            continue
        if tax > 2 * PAID_TOL and any(abs(p - rc.goods - tax) <= PAID_TOL for p in paid):
            out[(spread, "added")] = tax
            continue
        if paid and not any(abs(p - rc.goods) <= PAID_TOL for p in paid):
            continue
        for mode in _by_rate([(rc.goods, tax)]) or _by_rate(parts):
            out[(spread, mode)] = tax
    return out


def _agreed(values: set):
    return next(iter(values)) if len(values) == 1 else None


def read(receipts: list[Receipt]) -> list[tuple[Decimal, str] | None]:
    for rc in receipts:
        rc.options = _options(rc)
    mode = _agreed({next(iter(m)) for m in ({m for _s, m in rc.options} for rc in receipts) if len(m) == 1})
    spread = _agreed({next(iter(s)) for rc in receipts if len(rc.lines) > 1
                      for s in [{s for s, _m in rc.options}] if len(s) == 1})
    out: list[tuple[Decimal, str] | None] = []
    for rc in receipts:
        fits = {(t, m) for (_s, m), t in rc.options.items()}
        if len(fits) > 1:
            fits = {(t, m) for (s, m), t in rc.options.items()
                    if (mode is None or m == mode) and (spread is None or len(rc.lines) == 1 or s == spread)}
        if not fits and mode and not any(_percent(ln.tax) for ln in rc.lines):
            fits = _mixed_basket(rc, mode, spread)
        out.append(_agreed(fits))
    return out


def _mixed_basket(rc: Receipt, mode: str, spread: str | None) -> set[tuple[Decimal, str]]:
    taxes = [_amount(ln.tax) or Decimal(0) for ln in rc.lines]
    repeated = len(taxes) > 1 and len(set(taxes)) == 1
    if repeated and (spread is None or (spread == "receipt" and rc.shared)):
        return set()
    tax = taxes[0] if repeated and spread == "receipt" else sum(taxes)
    totals = [ln.total for ln in rc.lines]
    if not 0 < tax < rc.goods or any(t is None for t in totals):
        return set()
    paid = {sum(abs(t) for t in totals)} | ({abs(totals[0])} if len(set(totals)) == 1 else set())
    expect = {rc.goods} | ({rc.goods + tax} if mode == "added" else set())
    return {(tax, mode)} if any(abs(p - e) <= PAID_TOL for p in paid for e in expect) else set()
