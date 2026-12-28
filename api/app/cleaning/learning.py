from __future__ import annotations

import datetime as dt
import hashlib
import re

from .arabic import clean_text, to_western_digits
from .fields import ENTITIES, FIELDS, _EXACT, field_signature, header_key, left_out
from .profile import MIN_VALUES, MISMATCH_BELOW, column_sample, fit, profile

MIN_ORGS = 3
AGREEMENT = 0.8
MAX_KEY_CHARS = 40
MAX_KEY_WORDS = 6
FIT_DROP = 0.25

_DIGIT_RUN = re.compile(r"\d[\d\s().+-]{5,}\d")
_GENERIC = re.compile(r"(column|col|unnamed|field|عمود)( \d+)*")


def shareable_key(key: str) -> bool:
    if not key or len(key) < 2 or len(key) > MAX_KEY_CHARS or len(key.split()) > MAX_KEY_WORDS:
        return False
    if re.fullmatch(r"[\d ]+", key) or _GENERIC.fullmatch(key):
        return False
    return not re.search(r"\d{5,}", key.replace(" ", ""))


def shareable(header) -> str | None:
    raw = to_western_digits(clean_text(header))
    if "@" in raw or _DIGIT_RUN.search(raw):
        return None
    key = header_key(header)
    return key if shareable_key(key) else None


def votes(headers: list[str], before: dict[str, dict], chosen: dict[str, str | None]) -> list[tuple[str, str]]:
    out: dict[str, str] = {}
    clash: set[str] = set()
    for h, f in chosen.items():
        if h not in headers:
            continue
        f = f if f in FIELDS else ""
        prev = before.get(h) or {}
        if (prev.get("field") or "") == f and not prev.get("review"):
            continue
        key = shareable(h)
        if key is None or key in _EXACT:
            continue
        if out.get(key, f) != f:
            clash.add(key)
        out[key] = f
    return [(k, f) for k, f in out.items() if k not in clash]


def promote(counts: list[dict]) -> dict[str, str]:
    best: dict[str, dict] = {}
    for r in counts:
        k = r.get("header_key")
        if not isinstance(k, str):
            continue
        if k not in best or (r.get("orgs") or 0) > (best[k].get("orgs") or 0):
            best[k] = r
    out = {}
    for k, r in best.items():
        field, orgs, voters, total = r.get("field"), r.get("orgs") or 0, r.get("voters") or 0, r.get("total") or 0
        if (field in FIELDS and shareable_key(k) and k not in _EXACT
                and orgs >= MIN_ORGS and voters >= MIN_ORGS and orgs >= AGREEMENT * total):
            out[k] = field
    return out


def fingerprint(headers: list[str]) -> str | None:
    keys = [header_key(h) for h in headers]
    if not keys or len(set(keys)) != len(keys):
        return None
    return hashlib.sha256("\x1f".join(sorted(keys)).encode()).hexdigest()


def _fit_of(rows: list[list], index: int, field: str) -> float | None:
    p = profile(column_sample(rows, index))
    if not p or p.get("n", 0) < MIN_VALUES:
        return None
    share = fit(FIELDS[field][0], p)
    return None if share is None else round(share, 2)


def _key_signature(headers: list[str], mapping: dict[str, dict]) -> list[list[str]]:
    return sorted([header_key(h), m["field"]] for h in headers if (m := mapping.get(h) or {}).get("field"))


def file_memory(headers: list[str], rows: list[list], mapping: dict, state: dict) -> tuple[str, dict] | None:
    fp = fingerprint(headers)
    if fp is None:
        return None
    cols = {}
    for i, h in enumerate(headers):
        m = mapping.get(h) or {}
        if m.get("review"):
            return None
        f = m.get("field") if m.get("field") in FIELDS else None
        cols[header_key(h)] = {"field": f, "fit": _fit_of(rows, i, f) if f else None}
    entity = state.get("confirmed") if state.get("confirmed") in ENTITIES else None
    return fp, {"columns": cols, "entity": entity, "signature": _key_signature(headers, mapping) if entity else None}


def stock_read_as_sold(header: str, field: str | None, held: set) -> bool:
    return field == "quantity" and _EXACT.get(header_key(header)) == "stock" and not held & {"stock", "date", "invoice_number"}


def apply_file_memory(headers: list[str], rows: list[list], saved: dict | None) -> tuple[dict[str, dict], set[str]] | None:
    cols = (saved or {}).get("columns")
    if not isinstance(cols, dict):
        return None
    out: dict[str, dict] = {}
    unused: set[str] = set()
    taken: set[str] = set()
    held = {e.get("field") for e in cols.values() if isinstance(e, dict)}
    for i, h in enumerate(headers):
        entry = cols.get(header_key(h))
        if not isinstance(entry, dict):
            return None
        f = entry.get("field")
        if stock_read_as_sold(h, f, held):
            taken.add("stock")
            out[h] = {"field": "stock", "confidence": 0.8, "source": "memory", "via": "file", "review": True, "evidence": None}
            continue
        if f is None or (f not in FIELDS and left_out(h)):
            out[h] = {"field": None, "confidence": 1.0, "source": "memory", "via": "file", "review": False, "evidence": None}
            unused.add(h)
            continue
        if f not in FIELDS or f in taken:
            return None
        taken.add(f)
        now = _fit_of(rows, i, f)
        before = entry.get("fit")
        changed = (now is not None and now < MISMATCH_BELOW
                   and (not isinstance(before, (int, float)) or now <= before - FIT_DROP))
        out[h] = {"field": f, "confidence": round(0.55 + 0.45 * now, 2) if changed else 1.0,
                  "source": "memory", "via": "file", "review": changed,
                  "evidence": {"type": "mismatch", "kind": FIELDS[f][0], "share": now} if changed else None}
    return out, unused


def carried_entity(headers: list[str], mapping: dict[str, dict], saved: dict | None) -> dict | None:
    saved = saved or {}
    entity = saved.get("entity")
    if entity not in ENTITIES or not saved.get("signature"):
        return None
    if any((mapping.get(h) or {}).get("review") for h in headers):
        return None
    if _key_signature(headers, mapping) != [pair for pair in saved["signature"] if pair[1] in FIELDS]:
        return None
    cols = {h: mapping.get(h) or {} for h in headers}
    return {"entity": entity, "fields": field_signature(cols), "by": saved.get("confirmed_by"),
            "at": dt.datetime.now(dt.timezone.utc).isoformat(), "via": "file"}
