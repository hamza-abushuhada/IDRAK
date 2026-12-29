import asyncio
import datetime as dt
import uuid
from collections import defaultdict
from contextlib import asynccontextmanager

import asyncpg
from fastapi import HTTPException

from ... import db, heavy
from ...auth import Ctx
from ...cleaning import engine, safety
from ...cleaning.arabic import PAYMENT_LOOKUP, match_key
from ...cleaning.context import KIND_ALIAS
from ...cleaning.fields import FIELDS, entity_state, kind_of
from ...cleaning.result import blocks, materialize
from .. import branches as branch_upkeep
from . import customers, products, purchases, sales
from .job import Job
from .records import Records
from .sheet import Sheet
from .values import BLOCKED, IMPORTED

WRITERS = {"sales": sales.write, "purchases": purchases.write, "customers": customers.write,
           "products": products.write, "supplier_prices": products.write}
DEFERRED = ("sales", "purchases")
MERGE_RULES = {"product_match", "person_match", "branch_map", "value_merge", "payment_map", "city_map"}
MOST_LEARNED = 150
MOST_SKIPPED = 500
SAMPLE = 20
WAIT_FOR_ANOTHER = 45
TRY_EVERY = 0.3
UNDO_KEYS = ("old_costs", "old_prices", "purchase_ids", "old_stock", "old_reorder", "old_batches", "batches_written")
PRIVATE_STATS = (*UNDO_KEYS, "aliases_added")
WHY_HELD = {
    "missing_total": ("Line total is missing", "إجمالي السطر ناقص"),
    "total_mismatch": ("Line total does not match quantity × unit price", "إجمالي السطر لا يطابق الكمية × سعر الوحدة"),
    "invalid_date": ("Date can't be read", "تاريخ غير مفهوم"),
    "invalid_number": ("Number can't be read", "رقم غير مفهوم"),
    "unknown_payment": ("Unknown payment method", "طريقة دفع غير معروفة"),
    "unknown_product": ("Product not in your catalog", "صنف غير موجود بقائمتك"),
    "missing_required": ("A required value is missing", "قيمة أساسية ناقصة"),
    "future_date": ("Date is in the future", "تاريخ بالمستقبل"),
    "possible_fils": ("Amount looks like fils — fix it or confirm the value", "المبلغ شكله بالفلس — صحّحه أو أكّد القيمة"),
}


async def _read_run(run_id: str, org_id: str) -> dict:
    run = await db.fetchrow("""select r.*, u.columns, u.mapping, u.entity, u.file_name, u.batch_id,
                                      to_jsonb(u) ->> 'content_hash' as content_hash,
                                      (select b.id from branches b where b.org_id=r.org_id and b.id::text=u.mapping->'__folder_branch__'->>'id') folder_branch
                               from cleaning_runs r join uploads u on u.id=r.upload_id
                               where r.id=$1 and r.org_id=$2""", run_id, org_id)
    if not run:
        raise HTTPException(404)
    if run["imported_at"] and not run["reverted_at"]:
        raise HTTPException(409, IMPORTED)
    if entity_state(run["columns"] or [], run["mapping"])["blocked"]:
        raise HTTPException(409, BLOCKED)
    stats = run["stats"] or {}
    bad = (stats.get("contract") or {}).get("violations") or []
    if bad:
        raise HTTPException(409, {
            "code": "ingestion_contract",
            "en": f"Import stopped: most values in {', '.join(v['column'] for v in bad)} couldn't be read after cleaning. "
                  "Check the column mapping in step 1, then clean again.",
            "ar": f"توقّف الاستيراد: أغلب قيم ({'، '.join(v['column'] for v in bad)}) ما انقرت بعد التنظيف. "
                  "راجع ربط الأعمدة بالخطوة الأولى وبعدين نظّف من جديد.",
            "violations": bad})
    if stats.get("entity") and stats["entity"] != run["entity"]:
        raise HTTPException(409, {"en": "The file type changed after this file was cleaned. Clean it again before importing.",
                                  "ar": "نوع الملف تغيّر بعد التنظيف. نظّفه مرة ثانية قبل الاستيراد."})
    return run


def _prepare(run: dict, headers: list[str], raw_rows: list[list], changes: list[dict]) -> tuple[dict, dict, Sheet]:
    fields = {h: ((run["mapping"] or {}).get(h) or {}).get("field") for h in headers}
    rows = materialize(headers, raw_rows, changes)
    return (_score(headers, rows, fields, run["entity"]), _held_back(changes),
            Sheet(headers, rows, run["mapping"], _kept_rows(changes, len(raw_rows)), _blocked_rows(run, changes, fields)))


def _require_answers(changes: list[dict]) -> None:
    unanswered = sum(1 for ch in changes if ch["rule"] in safety.ALL_OR_NOTHING and ch["status"] == "proposed")
    if unanswered:
        raise HTTPException(409, {
            "code": "amounts_unanswered",
            "en": f"Amounts that look like fils: {unanswered}. On the fix \"Amounts written in fils\", "
                  "press ✓ to convert them to dinars or ✕ to keep them as written. Then import.",
            "ar": f"مبالغ شكلها بالفلس: {unanswered}. عند \"مبالغ مكتوبة بالفلس\" "
                  "اضغط ✓ لتحويلها لدينار أو ✕ لتبقى متل ما هي، وبعدين استورد.",
            "count": unanswered})


def _score(headers: list[str], rows: list[list], fields: dict, entity: str) -> dict:
    pay = {i for i, h in enumerate(headers) if fields[h] == "payment_method"}
    read = [[PAYMENT_LOOKUP.get(match_key(v), v) if i in pay else v for i, v in enumerate(r)] for r in rows]
    return engine.score(headers, read, fields, entity, dt.date.today(), cleaned=True)


def _held_back(changes: list[dict]) -> dict[str, int]:
    held: dict[str, int] = defaultdict(int)
    for ch in changes:
        if ch["status"] == "proposed" and safety.tier(ch["rule"]) == safety.REVIEW_REQUIRED:
            held[ch["rule"]] += 1
    return dict(held)


def _kept_rows(changes: list[dict], count: int) -> list[int]:
    removed = {c["row_index"] for c in changes if c["column_name"] == "*" and safety.applies(c["rule"], c["status"])}
    return [i for i in range(count) if i not in removed]


def _blocked_rows(run: dict, changes: list[dict], fields: dict) -> dict[int, tuple[str, str]]:
    if run["entity"] != "sales":
        return {}
    stats = run["stats"] or {}
    if "blocking_all" in stats:
        flags = [{"row": row, "column": column, "reason": why} for row, column, why in stats["blocking_all"]]
    else:
        flags = stats.get("blocking_flags", [])
    approved = {(c["row_index"], c["column_name"]) for c in changes
                if c["status"] == "approved" and c["new_value"] not in (None, "")}
    blocked: dict[int, tuple[str, str]] = {}
    for f in flags:
        if (f.get("row"), f.get("column")) not in approved and blocks(f, fields.get):
            blocked.setdefault(f.get("row"), WHY_HELD.get(f.get("reason"), (f.get("reason"), f.get("reason"))))
    return blocked


async def _lock(c, run_id: str, org_id: str) -> bool:
    """False while another file of this business is being imported."""
    try:
        locked = await c.fetchrow("select imported_at, reverted_at from cleaning_runs where id=$1 and org_id=$2 for update nowait",
                                  run_id, org_id)
    except asyncpg.exceptions.LockNotAvailableError:
        raise HTTPException(409, {"code": "import_running",
                                  "en": "This file is already being imported. Wait for it to finish, then refresh the page.",
                                  "ar": "هالملف عم ينستورد هلأ. استنى لحد ما يخلص وبعدين حدّث الصفحة."}) from None
    if locked and locked["imported_at"] and not locked["reverted_at"]:
        raise HTTPException(409, IMPORTED)
    return await c.fetchval("select pg_try_advisory_xact_lock(hashtextextended($1, 0))", f"{org_id}:imports") is not False


@asynccontextmanager
async def _our_turn(run_id: str, org_id: str):
    """The transaction an import writes in. Between tries it lets go of the connection, so files waiting
    in a line don't keep every page waiting too; the run is read again each time."""
    for tried in range(round(WAIT_FOR_ANOTHER / TRY_EVERY)):
        if tried:
            await asyncio.sleep(TRY_EVERY)
        async with db.transaction() as c:
            if await _lock(c, run_id, org_id):
                yield c
                return
    raise HTTPException(409, {"code": "import_running",
                              "en": "Another file is being imported. Wait for it to finish, then try again.",
                              "ar": "في ملف ثاني عم ينستورد هلأ. استنى لحد ما يخلص وجرّب مرة ثانية."})


def _read_as(mapping: dict | None, headers: list[str]) -> dict:
    return {h: ((mapping or {}).get(h) or {}).get("field") for h in headers if ((mapping or {}).get(h) or {}).get("field") in FIELDS}


async def _all_in_already(c, run: dict, org_id: str, changes: list[dict]) -> dict | None:
    """The same list imported before. Reading it again would only put old prices and stock back.
    Sales and purchases don't stop here: they are compared receipt by receipt."""
    if not run.get("content_hash") or run["entity"] in DEFERRED or any(ch["rule"] == "memory" and ch["status"] == "approved" for ch in changes):
        return None
    headers = run["columns"]
    for twin in await c.fetch("""select u.file_name, u.mapping, r.imported_at
                                 from cleaning_runs r join uploads u on u.id=r.upload_id
                                 where r.org_id=$1 and u.content_hash = $2 and u.id <> $3 and u.entity = $4
                                   and r.imported_at is not null and r.reverted_at is null
                                   and not (coalesce(r.stats->'import', '{}'::jsonb) ? 'same_as')
                                 order by r.imported_at""", org_id, run["content_hash"], run["upload_id"], run["entity"]):
        if _read_as(twin["mapping"], headers) == _read_as(run["mapping"], headers):
            return {"file_name": twin["file_name"], "imported_at": twin["imported_at"].date().isoformat()}
    return None


async def _learn(c, run: dict, changes: list[dict], ctx: Ctx) -> int:
    def kind(column: str):
        return kind_of((run["mapping"].get(column) or {}).get("field"))

    pairs = {(ch["column_name"], ch["old_value"], ch["new_value"]) for ch in changes
             if ch["rule"] in MERGE_RULES and ch["status"] == "approved"}
    learned = [(ctx.org_id, kind(column), old, new, ctx.user.id) for column, old, new in list(pairs)[:MOST_LEARNED]
               if kind(column) and old and new and match_key(old) != match_key(new)]
    if learned:
        await c.executemany("""insert into cleaning_rules(org_id,column_kind,match_value,replace_value,created_by) values($1,$2,$3,$4,$5)
                               on conflict (org_id,column_kind,match_value) do update set times_applied = cleaning_rules.times_applied + 1,
                                   replace_value = case when excluded.column_kind = 'branch' and not exists (
                                       select 1 from branches b where b.org_id = excluded.org_id and cleaning_rules.replace_value in (b.name, b.name_ar))
                                     then excluded.replace_value else cleaning_rules.replace_value end""", learned)
    used = {(kind(ch["column_name"]), match_key(ch["old_value"])) for ch in changes
            if ch["rule"] == "memory" and ch["status"] != "rejected" and ch["old_value"]}
    if used:
        rules = {(KIND_ALIAS.get(r["column_kind"], r["column_kind"]), match_key(r["match_value"])): r["id"]
                 for r in await c.fetch("select id, column_kind, match_value from cleaning_rules"
                                        " where org_id=$1 and column_kind<>'column'", ctx.org_id)}
        bumps = [(rules[k],) for k in used if k in rules]
        if bumps:
            await c.executemany("update cleaning_rules set times_applied = times_applied + 1 where id=$1", bumps)
    return len(learned)


def _public(stats: dict) -> dict:
    return {k: v for k, v in stats.items() if k not in PRIVATE_STATS}


async def _finish(job: Job, run_id: str, learned: int, score_after: dict) -> None:
    c, stats, records, skipped = job.c, job.stats, job.records, job.sheet.skipped
    await c.execute("update cleaning_changes set status='approved'"
                    " where run_id=$1 and status='proposed' and not (rule = any($2::text[]))",
                    run_id, sorted(safety.REVIEW | safety.BLOCK))
    await branch_upkeep.retire_placeholder(c, job.org_id)
    await c.execute(
        "update cleaning_runs set status='imported', imported_at=now(), reverted_at=null, score_after=$3, stats = stats || $2 where id=$1",
        run_id, {"import": _public(stats), "learned_rules": learned,
                 **{k: stats.get(k, []) for k in (*UNDO_KEYS, "suppliers_created")},
                 "skipped": {"count": len(skipped), "items": skipped[:MOST_SKIPPED]},
                 "identity_conflicts": records.identity_conflicts,
                 "customer_conflicts": records.customer_conflicts,
                 "aliases_added": records.aliases_added,
                 "branches_created": records.branches_created, "branch_ids_created": records.branch_ids,
                 "employees_created": records.employees_created, "employee_ids_created": records.employee_ids,
                 "categories_created": records.categories_created, "category_ids_created": records.category_ids,
                 "returns": job.returns_report()}, score_after)
    imported = (stats["sales"] or stats["customers"] or stats.get("purchase_lines", 0)
                or (stats["products_created"] + stats["products_updated"]))
    await c.execute("update uploads set status='imported', imported_rows=$2, health_after=$3 where id=$1",
                    job.upload_id, imported, score_after["score"])


async def apply_run(run_id: str, ctx: Ctx) -> dict:
    run = await _read_run(run_id, ctx.org_id)
    upload_id, entity, headers = run["upload_id"], run["entity"], run["columns"]
    raw_rows = (await db.fetchrow("select raw_rows from upload_data where upload_id=$1", upload_id))["raw_rows"]
    changes = await db.fetch("select * from cleaning_changes where run_id=$1", run_id)
    _require_answers(changes)
    score_after, held_back, sheet = await heavy.run(len(raw_rows) > heavy.LARGE_ROWS, _prepare, run, headers, raw_rows, changes)
    stats = {"sales": 0, "lines": 0, "customers": 0, "products_created": 0, "products_updated": 0,
             "products_no_cost": 0, "not_applied": held_back}
    async with _our_turn(run_id, ctx.org_id) as c:
        records = Records(c, ctx.org_id, upload_id, stats, sheet.usual_costs, entity in DEFERRED)
        await records.load()
        job = Job(c, ctx.org_id, upload_id, entity, sheet, records, stats, branch=uuid.UUID(str(run["folder_branch"])) if run.get("folder_branch") else None)
        twin = await _all_in_already(c, run, ctx.org_id, changes)
        if twin:
            stats.update(same_as=twin, already_imported=len(sheet.rows))
        elif entity in WRITERS:
            await WRITERS[entity](job)
        await records.flush()
        learned = await _learn(c, run, changes, ctx)
        await _finish(job, run_id, learned, score_after)
    db.cache_clear()
    skipped = sheet.skipped
    await db.audit(ctx.org_id, ctx.user.id, "cleaning.applied", "upload", str(upload_id),
                   {"file": run["file_name"], "skipped": len(skipped), **_public(stats)})
    await db.execute("insert into notifications(org_id,kind,title,link) values($1,'cleaning',$2,$3)", ctx.org_id,
                     f"{run['file_name']} cleaned & imported: {run['score_before']['score']:.0f} → {score_after['score']:.0f}",
                     f"/app/data/runs/{run_id}")
    return {"ok": True, "imported": _public(stats), "learned_rules": learned,
            "skipped": {"count": len(skipped), "sample": skipped[:SAMPLE]},
            "identity_conflicts": {"count": stats.get("identity_conflicts", 0), "sample": records.identity_conflicts[:SAMPLE]},
            "customer_conflicts": {"count": stats.get("customer_conflicts", 0), "sample": records.customer_conflicts[:SAMPLE]},
            "not_applied": held_back,
            "branches_created": records.branches_created,
            "employees_created": records.employees_created,
            "categories_created": records.categories_created,
            "returns": job.returns_report()}
