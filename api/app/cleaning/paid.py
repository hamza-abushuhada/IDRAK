"""What the customer paid for a receipt, read from the totals the file itself writes.

A file may write a total for each line, or repeat the receipt's total on every line, and that total can be
a little more than quantity × price when something was added at the till.
"""
from __future__ import annotations

from dataclasses import dataclass
from decimal import Decimal

from .engine import ADDED_RATES

CLOSE = Decimal("0.011")
MOST_ADDED = 1 + max(ADDED_RATES)
LINES, RECEIPT = "lines", "receipt"


@dataclass
class Line:
    goods: Decimal
    total: Decimal | None = None


@dataclass
class Receipt:
    goods: Decimal
    lines: list[Line]
    shared: bool = False


def _near(a: Decimal, b: Decimal, lines: int = 1) -> bool:
    return abs(a - b) <= CLOSE * lines


def _written(rc: Receipt) -> dict[str, Decimal]:
    totals = [abs(ln.total) for ln in rc.lines if ln.total is not None]
    if not totals or len(totals) != len(rc.lines):
        return {}
    out = {LINES: sum(totals)}
    if len(totals) > 1 and len(set(totals)) == 1 and not rc.shared:
        out[RECEIPT] = totals[0]
    return out


def _apart(total: Decimal, base: Decimal) -> Decimal:
    return min(abs(total - base * (1 + r)) for r in ADDED_RATES)


def own_discounts(lines: list[Line], written: list[Decimal]) -> bool:
    """Whether each discount belongs to its own line: the line's total is what is left after it."""
    given = [(ln, off) for ln, off in zip(lines, written) if off]
    return bool(given) and all(
        ln.total is not None and off <= ln.goods
        and _apart(abs(ln.total), ln.goods - off) <= CLOSE
        and _apart(abs(ln.total), ln.goods - off) < _apart(abs(ln.total), ln.goods) for ln, off in given)


def discounts(lines: list[Line], written: list[Decimal]) -> tuple[list[Decimal], Decimal]:
    """What came off each line, and what came off the whole receipt.

    A file may write each line's own discount, or the receipt's discount on its first line or on every line.
    """
    none, given = [Decimal(0)] * len(lines), [off for off in written if off]
    if not given or own_discounts(lines, written):
        return list(written), Decimal(0)
    if len(given) == len(lines) and len(set(given)) == 1:
        return none, given[0]
    if (len(given) == 1 and written[0]) or any(off > ln.goods for ln, off in zip(lines, written)):
        return none, sum(given)
    return list(written), Decimal(0)


def _exact(rc: Receipt, written: dict[str, Decimal]) -> tuple[str, Decimal] | None:
    n = len(rc.lines)
    for how, amount in written.items():
        if _near(amount, rc.goods, n):
            return how, rc.goods
    for how, amount in written.items():
        if any(_near(amount, rc.goods * (1 + r), n) for r in ADDED_RATES):
            return how, amount
    if LINES in written and _near(sum(ln.goods for ln in rc.lines), rc.goods, n) and all(
            any(_near(abs(ln.total), ln.goods * (1 + r)) for r in ADDED_RATES) for ln in rc.lines):
        return LINES, written[LINES]
    return None


def agrees(rc: Receipt) -> bool:
    """Whether the file's own totals are what this receipt comes to after its discount. Totals from before it say nothing."""
    before, n = sum(ln.goods for ln in rc.lines), len(rc.lines)
    after = {how: amount for how, amount in _written(rc).items() if not _near(amount, before, n)}
    return rc.goods > 0 and _exact(rc, after) is not None


def read(receipts: list[Receipt]) -> list[Decimal]:
    """The amount paid for each receipt. A total that is only roughly right counts when the rest of the file agrees."""
    out: list[Decimal | None] = []
    sure = {LINES: 0, RECEIPT: 0}
    unsure: list[tuple[int, dict[str, Decimal]]] = []
    for at, rc in enumerate(receipts):
        written = _written(rc)
        if rc.goods <= 0 or not written:
            out.append(rc.goods)
            continue
        found = _exact(rc, written)
        if found:
            out.append(found[1])
            if found[1] != rc.goods:
                sure[found[0]] += 1
            continue
        out.append(None)
        unsure.append((at, written))
    for at, written in unsure:
        rc = receipts[at]
        before_discount = sum(ln.goods for ln in rc.lines)
        fits = {amount for how, amount in written.items()
                if sum(sure.values()) >= len(unsure) and rc.goods < amount <= rc.goods * MOST_ADDED + CLOSE
                and not _near(amount, before_discount, len(rc.lines))}
        out[at] = min(fits) if fits else rc.goods
    return out
