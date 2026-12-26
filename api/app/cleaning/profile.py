from __future__ import annotations

import datetime as dt
import re
from collections import Counter

from .arabic import CITY_LOOKUP, JORDAN_CITIES, PAYMENT_LOOKUP, clean_text, is_null, match_key, to_western_digits
from .fields import FIELDS
from .parsers import map_city, map_payment, parse_date, parse_email, parse_number, parse_phone, parse_time
from .sector import _ORDER_TYPES, _SIZE_VALUE

SAMPLE = 200
MIN_VALUES = 5
REVIEW_BELOW = 0.85
MISMATCH_BELOW = 0.6
SWITCH_BELOW = 0.4
CLEAR_KIND = 0.8

_TIME_STRICT = re.compile(r"(\d{1,2}):\d{2}(:\d{2})?\s*(am|pm|ص|م)?")
_GENDER = {match_key(g) for g in ("male", "female", "ذكر", "انثى", "أنثى", "رجل", "امرأة", "سيدة")}

DISCOVERABLE = {
    "phone": ("phone", "phone"),
    "email": ("email", "email"),
    "time": ("sale_time", "time"),
    "payment_exact": ("payment_method", "payment"),
    "city_exact": ("city", "city"),
    "gtin": ("barcode", "barcode"),
    "gender": ("gender", "gender"),
    "size": ("size", "size"),
    "order_type": ("order_type", "order_type"),
    "future_date": ("expiry_date", "expiry"),
    "date_strict": ("date", "date"),
}
FUTURE_DAYS = 30
TAX_RATES_PCT = {0, 4, 8, 10, 16}
_CURRENCY = re.compile(r"(jod|jd|د\.?\s?أ|د\.?\s?ا|دينار)")
_PURE_NUMBER = re.compile(r"[-+]?\d+(\.\d+)?")


def _gtin_ok(d: str) -> bool:
    if len(d) not in (8, 12, 13, 14):
        return False
    body = [int(x) for x in d[:-1]][::-1]
    total = sum(x * (3 if i % 2 == 0 else 1) for i, x in enumerate(body))
    return (10 - total % 10) % 10 == int(d[-1])


def column_sample(rows: list[list], index: int) -> list:
    step = max(1, len(rows) // (SAMPLE * 2))
    out = []
    for r in rows[::step]:
        if index < len(r):
            v = r[index]
            if v is None or is_null(v):
                continue
            out.append(v)
            if len(out) >= SAMPLE:
                break
    return out


def profile(values: list) -> dict[str, float] | None:
    if not values:
        return None
    today = dt.date.today()
    c: Counter[str] = Counter()
    for v in values:
        s = clean_text(v)
        low = to_western_digits(s).lower()
        key = match_key(s)
        if parse_number(v)[0] is not None:
            c["number"] += 1
        if low.endswith("%"):
            c["percent"] += 1
        if re.search(r"[^\W\d_]", s):
            c["text"] += 1
        phone, _ = parse_phone(v)
        if phone and (phone.startswith("+9627") or low[:1] in ("+", "0")):
            c["phone"] += 1
        if parse_email(v)[0]:
            c["email"] += 1
        t = _TIME_STRICT.fullmatch(low)
        if t and int(t.group(1)) < 24:
            c["time"] += 1
        if parse_time(v)[0]:
            c["time_loose"] += 1
        d = None if t else parse_date(v)[0]
        if d is not None:
            c["date"] += 1
            if not isinstance(v, (int, float)) and not _PURE_NUMBER.fullmatch(low):
                c["date_strict"] += 1
                if d.date() > today + dt.timedelta(days=FUTURE_DAYS):
                    c["future_date"] += 1
                elif d.date() <= today:
                    c["past_date"] += 1
        if _SIZE_VALUE.fullmatch(low.strip()):
            c["size_letters"] += 1
        elif re.fullmatch(r"\d{2}", low.strip()) and 24 <= int(low.strip()) <= 60:
            c["size_num"] += 1
        if key and any(key == t_ or key.startswith(t_) for t_ in _ORDER_TYPES):
            c["order_type"] += 1
        if _CURRENCY.search(low) and parse_number(v)[0] is not None:
            c["currency"] += 1
        if low.endswith("%"):
            try:
                if float(low[:-1].strip()) in TAX_RATES_PCT:
                    c["tax_rate_pct"] += 1
            except ValueError:
                pass
        if key in PAYMENT_LOOKUP:
            c["payment_exact"] += 1
        if map_payment(v)[0]:
            c["payment"] += 1
        if key in CITY_LOOKUP:
            c["city_exact"] += 1
        if map_city(v)[0] in JORDAN_CITIES:
            c["city"] += 1
        digits = re.sub(r"[\s-]", "", low)
        if re.fullmatch(r"\d{8,14}", digits):
            c["digits"] += 1
            if _gtin_ok(digits):
                c["gtin"] += 1
        if key in _GENDER:
            c["gender"] += 1
    n = len(values)
    out = {k: cnt / n for k, cnt in c.items()}
    out["n"] = n
    out["size"] = out.get("size_letters", 0) + out.get("size_num", 0) if out.get("size_letters", 0) >= 0.3 else 0.0
    return out


def fit(kind: str, p: dict | None) -> float | None:
    if not p:
        return None

    def g(k: str) -> float:
        return p.get(k, 0.0)

    if kind == "date":
        return g("date")
    if kind == "time":
        return g("time_loose")
    if kind in ("phone", "email", "gender"):
        return g(kind)
    if kind == "money":
        return min(1.0, g("number") + g("percent"))
    if kind == "quantity":
        return g("number")
    if kind == "payment":
        return g("payment")
    if kind == "city":
        return max(g("city"), 0.6 * g("text"))
    if kind == "barcode":
        return max(g("gtin"), g("digits"))
    if kind in ("person", "product", "branch", "category", "company", "area"):
        return g("text")
    return None


def _clear_kind(p: dict | None, allow_date: bool = False) -> tuple[str, str, float] | None:
    if not p or p.get("n", 0) < MIN_VALUES:
        return None
    keys = [k for k in DISCOVERABLE if allow_date or k != "date_strict"]
    best = max(((k, p.get(k, 0.0)) for k in keys), key=lambda kv: kv[1])
    if best[1] < CLEAR_KIND:
        return None
    field, shown = DISCOVERABLE[best[0]]
    return field, shown, best[1]


def refine_with_values(headers: list[str], rows: list[list], mapping: dict[str, dict]) -> dict[str, dict]:
    used = {m["field"] for m in mapping.values() if m.get("field")}
    profiles = [profile(column_sample(rows, i)) for i in range(len(headers))]
    out = {h: {**mapping[h], "review": False, "evidence": None} for h in headers}

    def take(m: dict, field: str, shown: str, share: float) -> None:
        used.add(field)
        m.update(field=field, confidence=round(0.5 + 0.3 * share, 2), source="values", review=True,
                 evidence={"type": "discovered", "kind": shown, "share": round(share, 2)})

    def date_allowed() -> bool:
        return "invoice_number" in used and "date" not in used

    for i, h in enumerate(headers):
        m, p = out[h], profiles[i]
        field = m.get("field")
        if not field:
            continue
        if (field == "sku" and p and p.get("n", 0) >= MIN_VALUES and p.get("gtin", 0) >= CLEAR_KIND
                and "barcode" not in used):
            used.discard("sku")
            take(m, "barcode", "barcode", p["gtin"])
            continue
        enough = bool(p) and p.get("n", 0) >= MIN_VALUES
        if field == "date" and enough and p.get("future_date", 0) >= CLEAR_KIND and "expiry_date" not in used:
            used.discard("date")
            take(m, "expiry_date", "expiry", p["future_date"])
            continue
        if field == "expiry_date" and enough and p.get("past_date", 0) >= 0.95 and "date" not in used \
                and "invoice_number" in used:
            used.discard("expiry_date")
            take(m, "date", "date", p["past_date"])
            continue
        kind = FIELDS[field][0]
        share = fit(kind, p)
        if share is None:
            m["review"] = m["confidence"] < REVIEW_BELOW
            continue
        alt = _clear_kind(p, date_allowed())
        if share < SWITCH_BELOW and alt and alt[0] != field and alt[0] not in used:
            used.discard(field)
            take(m, *alt)
            continue
        conf = round(m["confidence"] * (0.55 + 0.45 * share), 2)
        m.update(confidence=conf, review=conf < REVIEW_BELOW)
        if share < MISMATCH_BELOW:
            m["evidence"] = {"type": "mismatch", "kind": kind, "share": round(share, 2)}

    for i, h in enumerate(headers):
        m = out[h]
        if m.get("field"):
            continue
        alt = _clear_kind(profiles[i], date_allowed())
        if alt and alt[0] not in used:
            take(m, *alt)

    for i, h in enumerate(headers):
        m, p = out[h], profiles[i]
        if m.get("field") or not p or p.get("n", 0) < MIN_VALUES:
            continue
        if p.get("percent", 0) >= CLEAR_KIND:
            tax_like = p.get("tax_rate_pct", 0) >= CLEAR_KIND and len({clean_text(v) for v in column_sample(rows, i)}) <= 2
            field = ("tax" if tax_like else "discount")
            if field in used:
                field = "discount" if field == "tax" else "tax"
            if field not in used:
                take(m, field, "percent", p["percent"])
        elif p.get("currency", 0) >= CLEAR_KIND:
            field = next((f for f in ("unit_price", "total") if f not in used), None)
            if field:
                take(m, field, "money", p["currency"])

    col = {m["field"]: i for i, m in enumerate(out[h] for h in headers) if m.get("field")}
    if "total" not in col and {"unit_price", "quantity"} <= col.keys() and ({"product", "category"} & col.keys()):
        item = col.get("product", col.get("category"))
        share = line_total_share(rows, col["unit_price"], col["quantity"], item)
        if share is not None and share >= CLEAR_KIND:
            m = out[headers[col["unit_price"]]]
            m.update(field="total", confidence=0.8, source="values", review=True,
                     evidence={"type": "line_total", "kind": "money", "share": round(share, 2)})
    return out


LINE_TOTAL_ROWS = 5000


def line_total_share(rows: list[list], price_i: int, qty_i: int, item_i: int) -> float | None:
    step = max(1, len(rows) // LINE_TOTAL_ROWS)
    seen: dict[str, dict[float, list[float]]] = {}
    for r in rows[::step]:
        if max(price_i, qty_i, item_i) >= len(r):
            continue
        q, p = parse_number(r[qty_i])[0], parse_number(r[price_i])[0]
        key = match_key(str(r[item_i] or ""))
        if key and q and p and q > 0 and p > 0 and float(q).is_integer():
            seen.setdefault(key, {}).setdefault(q, []).append(p)
    total_like = unit_like = 0
    for by_qty in seen.values():
        if len(by_qty) < 2:
            continue
        med = {q: sorted(ps)[len(ps) // 2] for q, ps in by_qty.items()}
        per_unit = [p / q for q, p in med.items()]
        raw = list(med.values())
        if max(per_unit) - min(per_unit) <= 0.01 * max(per_unit) and max(raw) - min(raw) > 0.2 * max(raw):
            total_like += 1
        elif max(raw) - min(raw) <= 0.01 * max(raw):
            unit_like += 1
    judged = total_like + unit_like
    return total_like / judged if judged >= 3 else None
