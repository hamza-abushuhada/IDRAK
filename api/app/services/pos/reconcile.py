"""Reconciliation and webhook health — recovery without a human.

Reconciliation re-reads a trailing window on the source's own updated_at axis and
compares **receipt identity and version**, not totals: equal counts never hide a
missing or stale receipt. What is missing or behind is recovered through the
ordinary pipeline (same queue, lease, rate budget, resolver and source records),
so recovery cannot duplicate a sale or a stock movement, and the incremental
cursor is never rewound. Receipts already awaiting merchant review are counted
and left alone rather than re-imported on every pass.

Webhook health re-asserts our own receipts.update webhook. Loyverse documents
GET/POST /webhooks/ and GET/DELETE /webhooks/{id} and no update operation, so a
disabled hook cannot be re-enabled: the verified IDRAK-owned hook is deleted by
the id we stored and replaced. No other merchant webhook is ever touched.
"""

from __future__ import annotations

import datetime as dt

import anyio

from ... import db
from . import model, sync_logic
from .adapter import AdapterContext

DEFAULT_WINDOW_HOURS = 48
MAX_WINDOW_HOURS = 24 * 14
# A bounded pass: more than this in one window is reported and picked up by the
# next run rather than turning maintenance into an unbounded import.
MAX_RECOVERED = 100


def window_for(config: dict, now: dt.datetime) -> tuple[dt.datetime, dt.datetime]:
    """The trailing window in UTC, never reaching before the client's import floor."""
    hours = config.get("reconcile_window_hours") or DEFAULT_WINDOW_HOURS
    try:
        hours = max(1, min(MAX_WINDOW_HOURS, int(hours)))
    except (TypeError, ValueError):
        hours = DEFAULT_WINDOW_HOURS
    end = now.astimezone(dt.timezone.utc)
    start = end - dt.timedelta(hours=hours)
    since = config.get("import_since")
    if since:
        try:
            floor = model._to_utc(since)
            start = max(start, floor)
        except Exception:
            pass
    return start, end


async def _source_events(connection: dict, org_id: str, start: dt.datetime) -> list:
    """Read the window through the normal adapter: same token, same rate budget.

    fetch_changes stops at the source's current time, so the window end is now.
    Its returned cursor is deliberately discarded — see the module docstring.
    """
    from . import pipeline

    adapter = await pipeline._adapter_for(connection, org_id)
    # A worker's lease narrows the adapter to one window per run, so the queue
    # cannot be starved by one busy shop. Reconciliation must not inherit that:
    # its window is two days and a source window is one, so a leased pass read
    # the older day, found nothing, and filed the shop as healthy without having
    # looked at the day the merchant is actually selling in. Production filed
    # exactly that report — expected 0 for a shop with four receipts that
    # afternoon. The pass stays bounded by its own window, by MAX_RECOVERED and
    # by the rate budget, which the lease keeps charging either way.
    if hasattr(adapter, "single_window"):
        adapter.single_window = False
    ctx = AdapterContext(org_id=org_id, config=connection.get("config") or {},
                         cursor={"updated_at_min": start.strftime("%Y-%m-%dT%H:%M:%S.") + f"{start.microsecond // 1000:03d}Z"})
    events, _ = await anyio.to_thread.run_sync(lambda: adapter.fetch_changes(ctx))
    if connection["provider_code"] == "woocommerce":
        # A balance is read afresh each time and has its own pass; here the
        # question is whether every order and refund is in the books.
        events = await pipeline.known_withdrawals(org_id, connection, [
            ev for ev in events if ev.type != model.EVENT_INVENTORY])
    return list(events)


async def _compare(c, org_id, connection, events: list) -> dict:
    """Split the window's receipts into present, stale, missing and conflicted."""
    wanted = {}
    unimportable = 0
    for ev in events:
        if not getattr(ev, "external_id", None):
            unimportable += 1
            continue
        try:
            ev.validate()
        except model.InvalidEvent:
            # Already recorded as a reviewable sync error by the import itself.
            unimportable += 1
            continue
        key = (ev.entity(), ev.external_id)
        known = wanted.get(key)
        if known is None or ev.version_key() >= known.version_key():
            wanted[key] = ev
    stored = {
        (r["entity"], r["external_id"]): (r["source_version"] or "", r["content_hash"])
        for r in await c.fetch(
            """select entity, external_id, source_version, content_hash from pos_source_records
               where org_id=$1 and provider_code=$2 and account_ref=$3 and external_id = any($4::text[])""",
            org_id, connection["provider_code"], connection["account_ref"],
            [external_id for _, external_id in wanted])
    }
    open_conflicts = {
        r["external_id"] for r in await c.fetch(
            """select external_id from pos_conflicts where org_id=$1 and connection_id=$2
               and status='open' and external_id = any($3::text[])""",
            org_id, connection["id"], [external_id for _, external_id in wanted])
    }
    missing, stale, conflicted, settled = [], [], [], []
    for key, ev in wanted.items():
        record = stored.get(key)
        if ev.external_id in open_conflicts:
            conflicted.append(ev)
        elif record is None:
            missing.append(ev)
        elif _is_stale(record, ev):
            stale.append(ev)
        else:
            # Stored, current, and nothing awaiting a decision: whatever once
            # went wrong with this receipt has been put right.
            settled.append(ev.external_id)
    return {"wanted": wanted, "missing": missing, "stale": stale, "settled": settled,
            "conflicted": conflicted, "present": len(stored), "unimportable": unimportable}


async def _clear_settled(c, org_id, connection_id, settled: list) -> int:
    """Retire errors recorded against receipts that are now correct.

    An error is a thing a merchant is asked to act on. Once the receipt it was
    raised for is stored, current, and has no question of its own awaiting an
    answer, there is nothing left to act on — and an unactionable error is not
    harmless: open_errors holds the whole connection at "update delayed", so the
    screen reports a problem the shop cannot find and cannot clear.

    Production had exactly that. Receipts 1-0007 and 1-0008 were imported by
    webhook, once each, into the right branch; a later pass re-read them while
    branch_map was missing and refused both with unmapped_store. The mapping was
    then settled, but the two errors could not clear: the import path clears an
    error only when the same event imports or updates, and a receipt that is
    already correct is skipped before it gets there — and these two had fallen
    behind the incremental cursor, so no ordinary pass would read them again.
    Reconciliation does read them, because it re-reads a trailing window on the
    source's own axis. So it is reconciliation that says so.

    Conflicts are deliberately left alone: a conflict is a question for a person,
    and answering it quietly would be worse than leaving it open.
    """
    if not settled:
        return 0
    return await c.fetchval(
        """with done as (
             update pos_sync_errors set status='resolved', resolved_at=now()
              where org_id=$1 and connection_id=$2 and status='open'
                and external_id = any($3::text[])
              returning 1)
           select count(*) from done""", org_id, connection_id, settled) or 0


def _is_stale(record: tuple[str, str], ev) -> bool:
    """Stored, but behind what the source now serves.

    The same decision the import would make, so reconciliation never reports a
    receipt the import would skip: a literal redelivery is current, a receipt
    whose stored fingerprint predates the identifiers added in T1.3 is current,
    and an older version arriving late is not a gap.
    """
    version, content_hash = record
    if content_hash == ev.content_hash():
        return False
    if isinstance(ev.payload, model.Sale) and content_hash == ev.content_hash(legacy_receipt=True):
        return False
    return sync_logic.decide(sync_logic.ExistingRecord(content_hash, version),
                             ev.content_hash(), ev.version_key()) == sync_logic.UPDATE


async def _clear_imported(c, org_id, connection) -> int:
    """Retire every open error on this connection whose record is demonstrably
    stored and has no question of its own awaiting an answer.

    _clear_settled can only speak for the receipts this window re-read. An error
    raised against a record that has since fallen behind the cursor is read by
    no ordinary pass and by no window either, so it could stay open for ever
    while the record it names sat imported and correct the whole time --
    production held two of those, and open_errors reports the connection as
    "update delayed" for as long as they live.

    So this asks the question the other way round: not "what did the source just
    say", but "of the errors still open, which name a record we can show is
    already in". Membership is proven from our own tables, under the
    key the import itself writes and the source-record table is unique on: the
    account the connection reads, the event's type, and the source's own id.
    Nothing is inferred from it, so a new event type needs no change here.

    Two things keep a genuine error open. A record that was never stored has
    nothing to show, so an event that has only ever failed stays failed. And an
    open conflict is a question for a person: while one stands, the error beside
    it stands too.
    """
    return await c.fetchval(
        """with done as (
             update pos_sync_errors e set status='resolved', resolved_at=now()
              where e.org_id=$1 and e.connection_id=$2 and e.status='open'
                and exists (
                    select 1 from pos_source_records r
                     where r.org_id=e.org_id and r.provider_code=$3
                       and r.account_ref=$4 and r.external_id=e.external_id
                       and r.event_type=e.event_type)
                and not exists (
                    select 1 from pos_conflicts x
                     where x.org_id=e.org_id and x.connection_id=e.connection_id
                       and x.external_id=e.external_id and x.status='open')
              returning 1)
           select count(*) from done""",
        org_id, connection["id"], connection["provider_code"], connection["account_ref"]) or 0


async def run(connection: dict, *, now: dt.datetime | None = None) -> dict:
    """One reconciliation pass for one connection."""
    from . import jobs, pipeline

    org_id = str(connection["org_id"])
    config = connection.get("config") or {}
    start, end = window_for(config, now or dt.datetime.now(dt.timezone.utc))
    events = await _source_events(connection, org_id, start)
    async with db.pool().acquire() as c:
        found = await _compare(c, org_id, connection, events)
        cleared = await _clear_settled(c, org_id, connection["id"], found["settled"])
        cleared += await _clear_imported(c, org_id, connection)
    recoverable = (found["missing"] + found["stale"])[:MAX_RECOVERED]
    report = {"expected": len(found["wanted"]), "present": found["present"],
              "missing": len(found["missing"]), "stale": len(found["stale"]),
              "conflicted": len(found["conflicted"]), "recovered": 0,
              "cleared": cleared}
    applied = {}
    if recoverable:
        applied = await pipeline.apply_events(org_id, connection, recoverable)
        report["recovered"] = applied.get("imported", 0) + applied.get("updated", 0)
    gap = sync_logic.reconcile(report["expected"], report["present"] + report["recovered"])
    status = "healthy"
    if report["recovered"]:
        status = "recovered"
    if not gap["ok"] and (report["missing"] + report["stale"]) > report["recovered"]:
        status = "gap"
    detail = None
    if found["unimportable"]:
        detail = f"{found['unimportable']} receipt(s) the source serves cannot be imported"
    elif report["conflicted"]:
        detail = f"{report['conflicted']} receipt(s) await review"
    readmitted = await jobs.readmit_parked(connection["org_id"], connection["id"])
    await _record(org_id, connection["id"], "reconcile", status, report,
                  window=(start, end), detail=detail, readmitted=readmitted)
    await db.audit(org_id, None, "pos.reconciled", "pos_connection", str(connection["id"]),
                   {"status": status, "readmitted": readmitted, **report})
    return {"status": "success", "report": {"kind": "reconcile", "state": status,
                                            "readmitted": readmitted, **report}}


async def check_webhook(connection: dict) -> dict:
    """Assert that our own webhooks still exist and are enabled."""
    from . import loyverse_oauth, woocommerce_webhooks

    org_id = str(connection["org_id"])
    if connection["provider_code"] == "woocommerce":
        outcome = await woocommerce_webhooks.assert_webhooks(connection, org_id)
    elif connection["provider_code"] == "loyverse":
        outcome = await loyverse_oauth.assert_webhook(connection, org_id)
    else:
        outcome = {"state": "skipped", "detail": "no webhook to assert for this provider"}
    if outcome["state"] in ("skipped", "consent_needed"):
        await _record(org_id, connection["id"], "webhook_health", "skipped", {}, detail=outcome["detail"])
        return {"status": "success", "report": {"kind": "webhook_health", "state": outcome["state"]}}
    status = {"healthy": "healthy", "recreated": "recovered", "replaced": "recovered"}.get(outcome["state"], "failed")
    await _record(org_id, connection["id"], "webhook_health", status,
                  {"recovered": 1 if status == "recovered" else 0}, detail=outcome.get("detail"))
    await db.audit(org_id, None, "pos.webhook_health", "pos_connection", str(connection["id"]),
                   {"state": outcome["state"]})
    # A refusal is an answer: asking again in a minute will not change it, and
    # the next scheduled check asks anyway.
    retry = status == "failed" and not outcome.get("final")
    return {"status": "failed" if retry else "success",
            "error": "temporarily_unavailable" if retry else None,
            "report": {"kind": "webhook_health", "state": outcome["state"]}}


async def _record(org_id, connection_id, kind, status, report: dict, *,
                  window=None, detail=None, readmitted=False) -> None:
    start, end = window or (None, None)
    await db.execute(
        """insert into pos_reconcile_runs(org_id,connection_id,kind,window_start,window_end,
               expected,present,missing,stale,conflicted,recovered,readmitted,status,detail)
           values($1,$2,$3,$4,$5,$6,$7,$8,$9,$10,$11,$12,$13,$14)""",
        org_id, connection_id, kind, start, end,
        report.get("expected", 0), report.get("present", 0), report.get("missing", 0),
        report.get("stale", 0), report.get("conflicted", 0), report.get("recovered", 0),
        readmitted, status, detail)


async def last_run(org_id, connection_id, kind="reconcile") -> dict | None:
    return await db.fetchrow(
        """select kind, status, window_start, window_end, expected, present, missing, stale,
                  conflicted, recovered, readmitted, detail, checked_at
           from pos_reconcile_runs where org_id=$1 and connection_id=$2 and kind=$3
           order by checked_at desc limit 1""", org_id, connection_id, kind)
