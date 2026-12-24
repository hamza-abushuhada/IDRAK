"""The sales tax written in a sales file, read from the file's own figures.

A Tax column means one of two things. Either the price already holds the tax (a
shelf price of 5.800 with 0.800 of tax in it), or the tax was added at the till
(5.000 plus 0.800). Net sales are 5.000 both times, but only if the file is read
the right way, and nobody should have to know which kind of file they have. The
receipt says it itself:

  * goods + tax = the total paid                 -> the tax was added
  * goods = the total, and the tax is a usual
    rate OF the goods (16% of 10.000 = 1.600)    -> added, the total is before tax
  * goods = the total, and the tax is what a
    usual rate leaves INSIDE it (1.600 of 11.600) -> included

A receipt that fits both readings, or neither (a basket mixing taxed and exempt
items), follows the file's other receipts when every clear one agrees. If they
don't, it is reported as unread. It is never guessed.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from decimal import ROUND_HALF_UP, Decimal, InvalidOperation

from .engine import TAX_RATES

FILS = Decimal("0.001")
PAID_TOL = Decimal("0.011")   # tax and total may each be rounded to piastres
RATE_TOL = Decimal("0.0061")  # one rounding to piastres
RATES = tuple(r for r in TAX_RATES if r)


@dataclass
class Line:
    goods: Decimal                 # quantity x price
    tax: str | None                # as the file wrote it: "1.440" or "16%"
    total: Decimal | None = None   # as the file wrote it


@dataclass
class Receipt:
    goods: Decimal                 # what the lines come to, less the discount
    lines: list[Line]
    shared: bool = False           # the invoice number also has a return (or a sale) beside this one
    options: dict = field(default_factory=dict)  # (spread, mode) -> tax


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
    """"garbled" when a tax cell holds something that is no amount, "blank" when none holds anything.

    0 is an answer (no tax on this). An empty cell is not: it may be exempt goods
    or a tax nobody wrote down, so the import says so instead of deciding.
    """
    cells = [str(ln.tax or "").strip().strip("-–—") for ln in lines]
    if any(c and _percent(c) is None and _amount(c) is None for c in cells):
        return "garbled"
    return None if any(cells) else "blank"


def _by_rate(parts: list[tuple[Decimal, Decimal]]) -> set[str]:
    """Which readings a usual rate explains, for every (goods, tax) with tax on it."""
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
            paid.add(abs(totals[0]))  # the receipt's total repeated on each of its lines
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
            # A rate alone can't tell the two apart, so here the total must.
            if not paid or any(abs(p - expect) <= PAID_TOL for p in paid):
                out[("line", mode)] = tax
        return out
    taxes = [_amount(ln.tax) or Decimal(0) for ln in rc.lines]
    amounts["line"] = [(ln.goods, t) for ln, t in zip(rc.lines, taxes)]
    if len(taxes) > 1 and len(set(taxes)) == 1 and not rc.shared:
        amounts["receipt"] = [(rc.goods, taxes[0])]  # one tax repeated on each line
    out = {}
    for spread, parts in amounts.items():
        tax = sum(t for _g, t in parts)
        if not 0 < tax < rc.goods:
            continue
        if tax > 2 * PAID_TOL and any(abs(p - rc.goods - tax) <= PAID_TOL for p in paid):
            out[(spread, "added")] = tax
            continue
        if paid and not any(abs(p - rc.goods) <= PAID_TOL for p in paid):
            continue  # neither reading gives the total that was paid
        for mode in _by_rate([(rc.goods, tax)]) or _by_rate(parts):
            out[(spread, mode)] = tax
    return out


def _agreed(values: set):
    return next(iter(values)) if len(values) == 1 else None


def read(receipts: list[Receipt]) -> list[tuple[Decimal, str] | None]:
    """(tax, "added" or "included") for each receipt, or None when the file doesn't say."""
    for rc in receipts:
        rc.options = _options(rc)
    # What the clear receipts agree on: one reading only, whatever the spread.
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
    """Taxed and exempt goods on one receipt fit no single rate: the file's own way decides.

    Only when the total agrees, and never when it is unclear whose tax it is.
    """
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
