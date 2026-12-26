from __future__ import annotations

from dataclasses import dataclass

INSERT = "insert"
UPDATE = "update"
SKIP_DUPLICATE = "skip_duplicate"
SKIP_STALE = "skip_stale"


@dataclass(frozen=True)
class ExistingRecord:
    content_hash: str
    source_version: str = ""


def _version_lt(incoming: str, existing: str) -> bool:
    if incoming.isdigit() and existing.isdigit():
        return int(incoming) < int(existing)
    return incoming < existing


def decide(existing: ExistingRecord | None, incoming_hash: str, incoming_version: str = "") -> str:
    if existing is None:
        return INSERT
    if existing.content_hash == incoming_hash:
        return SKIP_DUPLICATE
    ev, iv = (existing.source_version or ""), (incoming_version or "")
    if ev and iv and _version_lt(iv, ev):
        return SKIP_STALE
    return UPDATE


@dataclass
class SyncCounts:
    imported: int = 0
    updated: int = 0
    skipped: int = 0
    failed: int = 0

    def record(self, action: str) -> None:
        if action == INSERT:
            self.imported += 1
        elif action == UPDATE:
            self.updated += 1
        elif action in (SKIP_DUPLICATE, SKIP_STALE):
            self.skipped += 1

    def as_dict(self) -> dict:
        return {"imported": self.imported, "updated": self.updated,
                "skipped": self.skipped, "failed": self.failed}

    def status(self) -> str:
        if self.failed and (self.imported or self.updated or self.skipped):
            return "partial"
        if self.failed:
            return "failed"
        return "success"


def reconcile(expected: int | None, present: int) -> dict:
    if expected is None:
        return {"expected": None, "present": present, "missing": 0, "ok": True}
    missing = max(0, expected - present)
    return {"expected": expected, "present": present, "missing": missing, "ok": missing == 0}
