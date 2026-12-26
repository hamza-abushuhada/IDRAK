from __future__ import annotations

SAFE_AUTO = "safe_auto"
REVIEW_REQUIRED = "review_required"
BLOCKED = "blocked"

REVIEW: frozenset[str] = frozenset({
    "product_match", "person_match", "branch_map", "value_merge", "payment_map", "city_map",
    "duplicate_row",
    "fils_detected",
})

BLOCK: frozenset[str] = frozenset({
    "identity_conflict",
})


def tier(rule: str | None) -> str:
    if rule in BLOCK:
        return BLOCKED
    if rule in REVIEW:
        return REVIEW_REQUIRED
    return SAFE_AUTO


def applies(rule: str | None, status: str) -> bool:
    if status == "rejected":
        return False
    t = tier(rule)
    if t == BLOCKED:
        return False
    if t == REVIEW_REQUIRED:
        return status == "approved"
    return True


ALL_OR_NOTHING: frozenset[str] = frozenset({"fils_detected"})


def consistent(changes: list[dict]) -> list[dict]:
    groups: dict[str, list[dict]] = {}
    for ch in changes:
        if ch["rule"] in ALL_OR_NOTHING and ch.get("group_key"):
            groups.setdefault(ch["group_key"], []).append(ch)
    partial = {k for k, g in groups.items() if not all(applies(c["rule"], c["status"]) for c in g)}
    if not partial:
        return changes
    return [ch for ch in changes
            if not (ch["rule"] in ALL_OR_NOTHING and ch.get("group_key") in partial)]


def tiers() -> dict[str, str]:
    out = {r: BLOCKED for r in BLOCK}
    out.update({r: REVIEW_REQUIRED for r in REVIEW})
    return out
