from __future__ import annotations

import re
import statistics

FILS_WORD = re.compile(r"(fils|فلس|فلوس)", re.I)
MIN_FILS = 100
JUMP = 20
BAND = 3
MEDIAN_BAND = 30
OUTLIER = 100


def _whole(v: float) -> bool:
    return float(v).is_integer()


def _dinar_like(v) -> bool:
    return v is not None and v > 0 and (v < MIN_FILS or not _whole(v))


def _median(vals: list[float]) -> float | None:
    vals = [v for v in vals if v is not None and v > 0]
    return statistics.median(vals) if vals else None


def _by_ref(v: float, ref: float | None) -> float | None:
    if v is None or v < MIN_FILS or not _whole(v) or not ref:
        return None
    cand = v / 1000
    return cand if v >= ref * JUMP and ref / BAND <= cand <= ref * BAND else None


def _by_median(v: float, med: float | None) -> float | None:
    if v is None or v < MIN_FILS or not _whole(v) or not med:
        return None
    cand = v / 1000
    return cand if v >= med * MEDIAN_BAND and med / MEDIAN_BAND <= cand <= med * MEDIAN_BAND else None


def _sane_pair(cost: float | None, price: float | None) -> bool:
    if not cost or not price:
        return True
    return 0.02 <= cost / price <= 1.5


def detect(cols: dict[str, list[float | None]], products: list[str | None] | None = None,
           quantity: list[float | None] | None = None) -> tuple[dict[str, dict[int, float]], dict[str, set[int]]]:
    return _detect_core(cols, products, quantity)


def detect_full(cols: dict[str, list[float | None]], products: list[str | None] | None = None,
                quantity: list[float | None] | None = None, mode: str = "statistical"
                ) -> tuple[dict[str, dict[int, float]], dict[str, set[int]], dict[str, set[int]]]:
    fixes, review, weak = _detect_all(cols, products, quantity)
    if mode != "explicit":
        return fixes, review, {f: set() for f in cols}
    kept: dict[str, dict[int, float]] = {f: {} for f in fixes}
    for f, d in fixes.items():
        for ri, new in d.items():
            if _corroborated(f, ri, cols, quantity):
                kept[f][ri] = new
    suspects = {f: {ri for ri in d if ri not in kept[f] and ri not in weak[f]} for f, d in fixes.items()}
    return kept, review, suspects


def _at(cols: dict[str, list[float | None]], f: str, ri: int) -> float | None:
    vals = cols.get(f)
    v = vals[ri] if vals is not None and ri < len(vals) else None
    return abs(v) if v is not None else None


def _corroborated(f: str, ri: int, cols: dict[str, list[float | None]], quantity: list[float | None] | None) -> bool:
    q = abs(quantity[ri]) if quantity and ri < len(quantity) and quantity[ri] else None
    price, total, cost = _at(cols, "unit_price", ri), _at(cols, "total", ri), _at(cols, "cost", ri)

    def close(a: float, b: float) -> bool:
        return abs(a - b) <= max(0.011, 0.02 * abs(b))

    if f == "unit_price":
        return bool(q and price and total is not None and _dinar_like(total) and close(total, q * price / 1000))
    if f == "total":
        return bool(q and price and total and _dinar_like(price) and close(total / 1000, q * price))
    if f == "cost":
        return bool(cost and price and _dinar_like(price) and not _sane_pair(cost, price) and _sane_pair(cost / 1000, price))
    return False


def _detect_core(cols: dict[str, list[float | None]], products: list[str | None] | None = None,
                 quantity: list[float | None] | None = None) -> tuple[dict[str, dict[int, float]], dict[str, set[int]]]:
    fixes, review, _ = _detect_all(cols, products, quantity)
    return fixes, review


def _detect_all(cols: dict[str, list[float | None]], products: list[str | None] | None = None,
                quantity: list[float | None] | None = None
                ) -> tuple[dict[str, dict[int, float]], dict[str, set[int]], dict[str, set[int]]]:
    signs = {f: [-1.0 if v is not None and v < 0 else 1.0 for v in vals] for f, vals in cols.items()}
    cols = {f: [abs(v) if v is not None else None for v in vals] for f, vals in cols.items()}
    if quantity:
        quantity = [abs(q) if q is not None else None for q in quantity]
    fixes: dict[str, dict[int, float]] = {f: {} for f in cols}
    review: dict[str, set[int]] = {f: set() for f in cols}
    weak: dict[str, set[int]] = {f: set() for f in cols}
    n = max((len(v) for v in cols.values()), default=0)
    med = {f: _median([v for v in vals if _dinar_like(v)]) or _median(vals) for f, vals in cols.items()}

    ref: dict[str, dict[str, float]] = {}
    if products:
        for f, vals in cols.items():
            groups: dict[str, list[float]] = {}
            for ri, v in enumerate(vals):
                k = products[ri] if ri < len(products) else None
                if k and _dinar_like(v):
                    groups.setdefault(k, []).append(v)
            ref[f] = {k: statistics.median(vs) for k, vs in groups.items() if len(vs) >= 2}

    def first_pass(f: str, ri: int) -> float | None:
        v = cols[f][ri]
        k = products[ri] if products and ri < len(products) else None
        r = ref.get(f, {}).get(k) if k else None
        return _by_ref(v, r) if r else _by_median(v, med[f])

    for f in ("unit_price", "cost", "carton_price", "discount", "tax"):
        if f not in cols:
            continue
        for ri in range(n):
            got = first_pass(f, ri)
            if got is not None:
                fixes[f][ri] = got
                k = products[ri] if products and ri < len(products) else None
                if not (k and ref.get(f, {}).get(k)):
                    weak[f].add(ri)

    def now(f: str, ri: int) -> float | None:
        if f not in cols:
            return None
        return fixes[f].get(ri, cols[f][ri])

    if "cost" in cols and "unit_price" in cols:
        for ri in range(n):
            c0, p0 = cols["cost"][ri], cols["unit_price"][ri]
            fc, fp = ri in fixes["cost"], ri in fixes["unit_price"]
            if fc != fp and c0 and p0 and _sane_pair(c0, p0):
                fixes["cost" if fc else "unit_price"].pop(ri)
                continue
            for f in ("cost", "unit_price"):
                if ri in fixes[f] and not _sane_pair(now("cost", ri), now("unit_price", ri)):
                    fixes[f].pop(ri)
            cost, price = now("cost", ri), now("unit_price", ri)
            if _sane_pair(cost, price):
                continue
            for f in ("cost", "unit_price"):
                v = cols[f][ri]
                if ri in fixes[f] or v is None or v < MIN_FILS or not _whole(v):
                    continue
                trial = (v / 1000, price) if f == "cost" else (cost, v / 1000)
                if _sane_pair(*trial):
                    fixes[f][ri] = v / 1000
                    break

    if "total" in cols:
        for ri in range(n):
            v = cols["total"][ri]
            q, p = (quantity[ri] if quantity and ri < len(quantity) else None), now("unit_price", ri)
            expected = q * p if q and p and q > 0 else None
            got = _by_ref(v, expected) if expected else _by_median(v, med["total"])
            if got is not None:
                fixes["total"][ri] = got
                if not expected:
                    weak["total"].add(ri)

    for f, vals in cols.items():
        m = med[f]
        if not m:
            continue
        for ri, v in enumerate(vals):
            if v is not None and ri not in fixes[f] and v >= m * OUTLIER and v >= MIN_FILS:
                review[f].add(ri)
    return {f: {ri: v * signs[f][ri] for ri, v in d.items()} for f, d in fixes.items()}, review, weak
