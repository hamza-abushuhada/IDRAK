"""How far a cleaning rule may go on its own: the three tiers the import enforces.

Every change the engine proposes used to be applied unless the user rejected it.
"Apply & import" was read as a yes to all of them, merges included, so a wrong
guess (two different milks under one name, a real sale line dropped as a
duplicate) reached the data because nobody had opened the review tab.

  SAFE_AUTO        formatting that cannot change a business fact: digits, spaces,
                   placeholders, date and number shapes, phone and email, casing,
                   empty rows. Applied on import unless rejected.
  REVIEW_REQUIRED  anything that joins or drops records, or restates an amount:
                   entity merges, possible duplicate rows, a guessed fils→JOD
                   conversion. Applied ONLY where the user approved that change
                   or its group.
  BLOCKED          a merge across a conflict of identity (two barcodes, two SKUs,
                   two sizes/strengths/colours). Never proposed and never applied;
                   the entities stay apart and the conflict is reported.

tier() is the single source of truth, used by the engine (what it may propose
silently) and by the import (what it may materialize). The UI reads it from the
run, it does not define it.
"""
from __future__ import annotations

SAFE_AUTO = "safe_auto"
REVIEW_REQUIRED = "review_required"
BLOCKED = "blocked"

# Rules that join records, drop records, or restate a money value.
REVIEW: frozenset[str] = frozenset({
    "product_match", "person_match", "branch_map", "value_merge", "payment_map", "city_map",
    "duplicate_row",   # identical rows are not proven to be one transaction
    "fils_detected",   # Idrak's own guess that an amount is written in fils
})

# Never proposed by the engine, never applied by the import.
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
    """Whether a stored change may be written into the data."""
    if status == "rejected":
        return False
    t = tier(rule)
    if t == BLOCKED:
        return False
    if t == REVIEW_REQUIRED:
        return status == "approved"
    return True


# Changes that only mean anything together: every amount on one line is in one unit.
# Approving the price and not the total would read as a 1000x discount on that line.
ALL_OR_NOTHING: frozenset[str] = frozenset({"fils_detected"})


def consistent(changes: list[dict]) -> list[dict]:
    """The changes to write, with every all-or-nothing group settled one way.

    A group is written only if every change in it was approved; one rejected or
    unanswered amount holds the whole line in the unit the file wrote it in.
    """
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
    """rule -> tier, for the run payload the review screen reads."""
    out = {r: BLOCKED for r in BLOCK}
    out.update({r: REVIEW_REQUIRED for r in REVIEW})
    return out
