from . import safety

BLOCKING = {"invalid_date", "missing_required", "future_date"}
ESSENTIAL_NUMBERS = {"quantity", "unit_price"}


def materialize(headers, raw, changes):
    rows = [["" if v is None else str(v) for v in r] for r in raw]
    removed = set()
    for c in safety.consistent(list(changes)):
        if not safety.applies(c["rule"], c["status"]):
            continue
        if c["column_name"] == "*":
            removed.add(c["row_index"])
            continue
        ci = headers.index(c["column_name"])
        rows[c["row_index"]][ci] = c["new_value"] or ""
    return [r for i, r in enumerate(rows) if i not in removed]


def blocks(flag: dict, field_of) -> bool:
    reason, field = flag.get("reason"), field_of(flag.get("column"))
    if reason == "future_date":
        return field != "expiry_date"
    if reason in BLOCKING:
        return True
    if reason == "possible_fils":
        return field in {"unit_price", "total"}
    return reason == "invalid_number" and field in ESSENTIAL_NUMBERS
