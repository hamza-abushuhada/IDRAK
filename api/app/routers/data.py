import asyncio
import datetime as dt
import re
import uuid
from collections import defaultdict

from fastapi import APIRouter, Depends, File, HTTPException, Request, UploadFile
from pydantic import BaseModel, Field

from .. import db, heavy, paging
from ..auth import Ctx, require
from ..cleaning import engine
from ..cleaning.context import load_context
from ..cleaning import learning, safety
from ..cleaning import sector as SEC
from ..cleaning.fields import ENTITIES, ENTITY_KEY, ENTITY_LABELS, FIELDS, LABELS, entity_state, field_signature
from ..cleaning.result import blocks
from ..cleaning.io import MAX_ROWS, TooLarge, gunzip
from ..services import columns
from ..services.imports import apply, batches, editing, undo, uploads
from ..services.imports.values import BLOCKED

router = APIRouter(prefix="/data", tags=["data"])


@router.get("/fields")
async def fields():
    return {"fields": uploads.field_catalog(), "entities": {k: {"en": v[0], "ar": v[1]} for k, v in ENTITY_LABELS.items()}}


@router.post("/uploads")
async def upload(file: UploadFile = File(...), ctx: Ctx = Depends(require("upload_data"))):
    data = await file.read()
    if len(data) > 4 * 1024 * 1024:
        raise HTTPException(413, "File too large for direct upload (max 4MB)")
    return await uploads.create_upload(ctx, file.filename or "upload.csv", data)


PART_BYTES = 4 * 1024 * 1024
MAX_PARTS = 64


@router.post("/transfers/{transfer_id}/parts/{seq}")
async def upload_part(transfer_id: uuid.UUID, seq: int, request: Request, ctx: Ctx = Depends(require("upload_data"))):
    if not 0 <= seq < MAX_PARTS:
        raise HTTPException(413, {"en": "This file is too large.", "ar": "الملف كبير كثير."})
    data = await request.body()
    if not data or len(data) > PART_BYTES:
        raise HTTPException(413, "Each part must be 1 byte to 4 MB")
    if seq == 0:
        await db.execute("delete from upload_parts where created_at < now() - interval '1 day'")
    await db.execute("""insert into upload_parts(transfer_id, seq, org_id, data) values($1,$2,$3,$4)
                        on conflict (transfer_id, seq) do update set data=excluded.data, created_at=now()
                        where upload_parts.org_id=excluded.org_id""", transfer_id, seq, ctx.org_id, data)
    return {"ok": True}


class FinishIn(BaseModel):
    file_name: str
    parts: int
    batch_id: str | None = None


@router.post("/transfers/{transfer_id}/finish")
async def finish_transfer(transfer_id: uuid.UUID, body: FinishIn, ctx: Ctx = Depends(require("upload_data"))):
    recs = await db.fetch("select seq, data from upload_parts where transfer_id=$1 and org_id=$2 order by seq",
                          transfer_id, ctx.org_id)
    if not 0 < body.parts <= MAX_PARTS or [r["seq"] for r in recs] != list(range(body.parts)):
        raise HTTPException(409, {"en": "Part of the file didn't arrive. Upload it again.",
                                  "ar": "جزء من الملف ما وصل. ارفعه مرة ثانية."})
    data = b"".join(bytes(r["data"]) for r in recs)
    del recs
    await db.execute("delete from upload_parts where transfer_id=$1 and org_id=$2", transfer_id, ctx.org_id)
    if data[:2] == bytes((0x1F, 0x8B)):
        try:
            data = await heavy.run(len(data) > heavy.LARGE_BYTES, gunzip, data)
        except TooLarge as e:
            raise uploads.too_big(e) from e
        except Exception as e:
            raise HTTPException(422, {"en": "The file arrived damaged. Upload it again.",
                                      "ar": "الملف وصل تالف. ارفعه مرة ثانية."}) from e
    name = (body.file_name or "").strip()[:200] or "upload"
    if body.batch_id:
        return await batches.add_file(ctx, body.batch_id, name, data)
    return await uploads.create_upload(ctx, name, data)


class BatchContract(BaseModel):
    currency: str = "JOD"


@router.post("/batches")
async def create_batch(ctx: Ctx = Depends(require("upload_data"))):
    contract = BatchContract().model_dump(mode="json")
    batch_id = await db.fetchval("insert into import_batches(org_id,created_by,contract) values($1,$2,$3) returning id",
                                 ctx.org_id, ctx.user.id, contract)
    await db.audit(ctx.org_id, ctx.user.id, "batch.started", "import_batch", str(batch_id))
    return await get_batch(str(batch_id), ctx)


@router.post("/batches/{batch_id}/finalize")
async def finalize_batch(batch_id: str, ctx: Ctx = Depends(require("clean_data"))):
    count = await db.fetchval("select count(*) from uploads where batch_id=$1 and org_id=$2", batch_id, ctx.org_id)
    if count < 2:
        raise HTTPException(422, "An import batch needs at least two files")
    report = await batches.build_report(batch_id, ctx.org_id)
    result = await db.execute("update import_batches set status='review',link_report=$3,updated_at=now() where id=$1 and org_id=$2",
                              batch_id, ctx.org_id, report)
    if result.endswith(" 0"):
        raise HTTPException(404, "Import batch not found")
    await db.audit(ctx.org_id, ctx.user.id, "batch.finalized", "import_batch", batch_id,
                   {"files": count, "rows": report["rows"]})
    return await get_batch(batch_id, ctx)


@router.get("/batches/{batch_id}")
async def get_batch(batch_id: str, ctx: Ctx = Depends(require("view_finance"))):
    batch = await db.fetchrow("select * from import_batches where id=$1 and org_id=$2", batch_id, ctx.org_id)
    if not batch:
        raise HTTPException(404, "Import batch not found")
    batch["uploads"] = await db.fetch("""select id,file_name,entity,row_count,status,health_before,health_after,
                                           (select id from cleaning_runs r where r.upload_id=uploads.id order by started_at desc limit 1) last_run_id
                                         from uploads where batch_id=$1 and org_id=$2 order by created_at""", batch_id, ctx.org_id)
    return batch


@router.get("/uploads")
async def list_uploads(offset: int = 0, limit: int = paging.PAGE, ctx: Ctx = Depends(require("view_finance"))):
    start, size = paging.bounds(offset, limit)
    total, items = await asyncio.gather(
        db.fetchval("select count(*) from uploads where org_id=$1", ctx.org_id),
        db.fetch("""select u.id, u.batch_id, u.file_name, u.file_size, u.source, u.entity, u.row_count, u.column_count, u.status, u.health_before, u.health_after,
                                    u.imported_rows, u.created_at, p.full_name uploaded_by_name,
                                    (select id from cleaning_runs r where r.upload_id=u.id order by started_at desc limit 1) last_run_id,
                                    exists(select 1 from upload_data d where d.upload_id=u.id) has_data
                             from uploads u left join profiles p on p.id=u.uploaded_by where u.org_id=$1
                             order by u.created_at desc, u.id offset $2 limit $3""", ctx.org_id, start, size))
    return {"total": total, "items": items}


@router.get("/uploads/{upload_id}")
async def get_upload(upload_id: str, ctx: Ctx = Depends(require("view_finance"))):
    return await uploads.get_upload(upload_id, ctx)


class MappingIn(BaseModel):
    mapping: dict[str, str | None]
    entity: str | None = None
    sector: str | None = None


@router.put("/uploads/{upload_id}/mapping")
async def set_mapping(upload_id: str, m: MappingIn, ctx: Ctx = Depends(require("upload_data"))):
    u = await db.fetchrow("select columns,mapping,batch_id from uploads where id=$1 and org_id=$2", upload_id, ctx.org_id)
    if not u:
        raise HTTPException(404)
    if m.entity is not None and m.entity not in ENTITIES:
        raise HTTPException(422, f"Unknown file type: {m.entity}")
    if m.sector is not None and m.sector != "auto" and m.sector not in SEC.SECTORS:
        raise HTTPException(422, f"Unknown business type: {m.sector}")
    headers = u["columns"] or []
    cur = u["mapping"] or {}
    before = {h: dict(cur.get(h) or {}) for h in headers}
    learned = []
    for h, f in m.mapping.items():
        if h not in headers:
            continue
        cur[h] = {**(cur.get(h) or {}), "field": f if f in FIELDS else None, "source": "user", "confidence": 1.0,
                  "review": False, "evidence": None}
        learned.append((ctx.org_id, "column", h, f if f in FIELDS else "", ctx.user.id))
    if learned:
        async with db.transaction() as c:
            await c.executemany("""insert into cleaning_rules(org_id,column_kind,match_value,replace_value,created_by)
                                   values($1,$2,$3,$4,$5)
                                   on conflict (org_id,column_kind,match_value) do update set replace_value=excluded.replace_value""", learned)
    if m.entity is not None:
        cur[ENTITY_KEY] = {"entity": m.entity, "fields": field_signature({h: cur.get(h) or {} for h in headers}),
                           "by": str(ctx.user.id), "at": dt.datetime.now(dt.timezone.utc).isoformat()}
    if m.sector is not None:
        saved = dict(cur.get(SEC.SECTOR_KEY) or {})
        if m.sector == "auto":
            saved.pop("sector", None)
        else:
            saved.update(sector=m.sector, by=str(ctx.user.id), at=dt.datetime.now(dt.timezone.utc).isoformat())
        cur[SEC.SECTOR_KEY] = saved
    state = entity_state(headers, cur)
    entity = state["entity"]
    await db.execute("update uploads set mapping=$3, entity=$4 where id=$1 and org_id=$2", upload_id, ctx.org_id, cur, entity)
    if u.get("batch_id"):
        report = await batches.build_report(u["batch_id"], ctx.org_id)
        await db.execute("update import_batches set link_report=$2,updated_at=now() where id=$1", u["batch_id"], report)
    await columns.record_votes(ctx, learning.votes(headers, before, m.mapping))
    return {"ok": True, "entity": entity, "entity_check": state,
            "sector_check": SEC.sector_state(headers, [], cur)}


@router.post("/uploads/{upload_id}/clean")
async def clean(upload_id: str, ctx: Ctx = Depends(require("clean_data"))):
    u = await db.fetchrow("select * from uploads where id=$1 and org_id=$2", upload_id, ctx.org_id)
    d = await db.fetchrow("select raw_rows from upload_data where upload_id=$1", upload_id)
    if not u or not d:
        raise HTTPException(404, "Upload data not found")
    headers = u["columns"]
    if len(d["raw_rows"]) > MAX_ROWS:
        raise HTTPException(413, {
            "en": f"This file has {len(d['raw_rows']):,} rows. Idrak cleans up to {MAX_ROWS:,} rows per file — "
                  "split it by month (e.g. one file per month) and upload them separately.",
            "ar": f"الملف فيه {len(d['raw_rows']):,} صف، وإدراك بينظّف لحد {MAX_ROWS:,} صف بالملف. "
                  "قسّمه (مثلاً ملف لكل شهر) وارفع كل واحد لحاله."})
    state = entity_state(headers, u["mapping"])
    if state["blocked"]:
        raise HTTPException(409, BLOCKED)
    mapping = {h: ((u["mapping"] or {}).get(h) or {}).get("field") for h in headers}
    ctxk = await load_context(ctx.org_id, u.get("created_at"))
    prior = await columns.industry(ctx.org_id)
    sector = SEC.sector_state(headers, d["raw_rows"][:SEC.SAMPLE_ROWS], u["mapping"], prior)["sector"]
    res = await heavy.run(len(d["raw_rows"]) > heavy.LARGE_ROWS, engine.run, headers, d["raw_rows"], mapping, ctxk,
                          entity=state["entity"], sector=sector)
    memory_hits = sum(1 for c in res["changes"] if c["rule"] == "memory")
    res["flags"].sort(key=lambda f: f["reason"] == "unknown_product")
    blocking_flags = [f for f in res["flags"] if blocks(f, mapping.get)]
    stats = {"rows_before": res["rows_before"], "rows_after": res["rows_after"], "issues": res["issues"], "clusters": res["clusters"],
             "conflicts": res["conflicts"],
             "flags": res["flags"][:500], "flag_count": len(res["flags"]),
             "blocking_flags": blocking_flags[:500], "blocking_flag_count": len(blocking_flags),
             "blocking_all": [[f["row"], f["column"], f["reason"]] for f in blocking_flags],
             "entity": res["entity"], "sector": res["sector"], "contract": res["contract"], "memory_hits": memory_hits,
             "removed_rows": res["removed_rows"]}
    async with db.transaction() as c:
        run_id = await c.fetchval("""insert into cleaning_runs(org_id,upload_id,status,score_before,score_after,stats,created_by,finished_at)
                                     values($1,$2,'review',$3,$4,$5,$6,now()) returning id""", ctx.org_id, upload_id, res["score_before"], res["score_after"], stats, ctx.user.id)
        recs = [(ctx.org_id, run_id, ch["row"], ch["column"], ch["old"][:500], (ch["new"] or "")[:500], ch["rule"], ch["category"], ch["confidence"], ch["group"], "proposed")
                for ch in res["changes"]]
        if recs:
            import uuid
            await c.copy_records_to_table("cleaning_changes", records=[(uuid.uuid4(), *r) for r in recs],
                                          columns=["id", "org_id", "run_id", "row_index", "column_name", "old_value", "new_value", "rule", "category", "confidence", "group_key", "status"])
        await c.execute("update uploads set status='cleaned', health_before=$2, health_after=$3, entity=$4 where id=$1",
                        upload_id, res["score_before"]["score"], res["score_after"]["score"], res["entity"])
    await db.audit(ctx.org_id, ctx.user.id, "cleaning.run", "upload", upload_id, {"before": res["score_before"]["score"], "after": res["score_after"]["score"]})
    await columns.remember(ctx, headers, d["raw_rows"], u["mapping"] or {}, state)
    return await get_run(str(run_id), ctx)


_HIDDEN_STATS = ("blocking_all",)


@router.get("/runs/{run_id}")
async def get_run(run_id: str, ctx: Ctx = Depends(require("view_finance"))):
    r = await db.fetchrow("""select r.*, u.file_name, u.columns, u.mapping, u.row_count, u.entity, u.batch_id from cleaning_runs r join uploads u on u.id=r.upload_id
                             where r.id=$1 and r.org_id=$2""", run_id, ctx.org_id)
    if not r:
        raise HTTPException(404, "Run not found")
    r["mapping"] = {h: m for h, m in (r["mapping"] or {}).items() if h not in uploads.HIDDEN_KEYS}
    if r["stats"]:
        r["stats"] = {k: v for k, v in r["stats"].items() if k not in _HIDDEN_STATS}
    counts = await db.fetch("select rule, status, count(*) n from cleaning_changes where run_id=$1 group by 1,2", run_id)
    by_rule = defaultdict(lambda: {"proposed": 0, "approved": 0, "rejected": 0, "reverted": 0})
    for c in counts:
        by_rule[c["rule"]][c["status"]] += c["n"]
    r["rule_status"] = by_rule
    r["totals"] = {s: sum(v[s] for v in by_rule.values()) for s in ("proposed", "approved", "rejected", "reverted")}
    r["rules_meta"] = {k: {"en": v[0], "ar": v[1], "category": v[2], "tier": safety.tier(k)} for k, v in engine.RULES.items()}
    r["safety_tiers"] = safety.tiers()
    r["needs_approval"] = sum(v["proposed"] for k, v in by_rule.items() if safety.tier(k) == safety.REVIEW_REQUIRED)
    r["flags_meta"] = {k: {"en": v[0], "ar": v[1]} for k, v in engine.FLAGS.items()}
    r["labels"] = {k: {"en": v[0], "ar": v[1]} for k, v in LABELS.items()}
    return r


_PAST_ANY_ROW = 2 ** 30  # Postgres picks rows by a number of at most 31 bits


@router.get("/runs/{run_id}/grid")
async def run_grid(run_id: str, offset: int = 0, limit: int = 100, only_changed: bool = False, ctx: Ctx = Depends(require("view_finance"))):
    r = await db.fetchrow("select r.upload_id, r.stats, u.columns from cleaning_runs r join uploads u on u.id=r.upload_id where r.id=$1 and r.org_id=$2", run_id, ctx.org_id)
    if not r:
        raise HTTPException(404)
    offset, limit = max(0, min(int(offset), _PAST_ANY_ROW)), max(1, min(int(limit), 200))
    if only_changed:
        asked = sorted({f["row"] for f in (r["stats"] or {}).get("flags", []) if f["reason"] != "unknown_product"})
        rows_q = "select row_index from cleaning_changes where run_id=$1 union select unnest($2::int[])"
        total = await db.fetchval(f"select count(*) from ({rows_q}) t", run_id, asked)
        idxs = [x["row_index"] for x in await db.fetch(
            f"select row_index from ({rows_q}) t order by 1 offset $3 limit $4", run_id, asked, offset, limit)]
    else:
        idxs = range(offset, offset + limit)
    # Postgres picks these rows out of the file itself. A row past the end is passed over.
    kept = await db.fetchrow("""select jsonb_array_length(raw_rows) n, jsonb_path_query_array(raw_rows, $2::text::jsonpath) picked
                                from upload_data where upload_id=$1""", r["upload_id"], f"$[{','.join(map(str, idxs))}]") if idxs else None
    length, picked = (kept["n"], kept["picked"]) if kept else (0, [])
    raw = dict(zip([i for i in idxs if i < length], picked))
    if not only_changed:
        total, idxs = length, list(raw)
    ch = await db.fetch("""select id,row_index,column_name,old_value,new_value,rule,status,confidence from cleaning_changes
                           where run_id=$1 and row_index = any($2::int[])""", run_id, idxs) if idxs else []
    by_row = defaultdict(dict)
    for c in ch:
        by_row[c["row_index"]][c["column_name"]] = c
    flags = defaultdict(dict)
    for f in (r["stats"] or {}).get("flags", []):
        flags[f["row"]][f["column"]] = f["reason"]
    out = []
    for i in idxs:
        row = raw.get(i) or []
        cells = []
        for ci, h in enumerate(r["columns"]):
            c = by_row[i].get(h)
            v = row[ci] if ci < len(row) else None
            cells.append({"v": "" if v is None else str(v), "change": c, "flag": flags[i].get(h)})
        out.append({"i": i, "cells": cells, "row_change": by_row[i].get("*")})
    return {"columns": r["columns"], "total": total, "rows": out}


class Decision(BaseModel):
    status: str
    ids: list[str] | None = None
    rule: str | None = None
    group: str | None = None
    all: bool = False


@router.post("/runs/{run_id}/decide")
async def decide(run_id: str, d: Decision, ctx: Ctx = Depends(require("clean_data"))):
    if d.status not in ("approved", "rejected", "proposed"):
        raise HTTPException(422)
    where, args = "run_id=$1 and org_id=$2", [run_id, ctx.org_id, d.status]
    if d.ids:
        args.append(d.ids)
        where += f" and id = any(${len(args)}::uuid[])"
    elif d.rule:
        args.append(d.rule)
        where += f" and rule=${len(args)}"
    elif d.group:
        args.append(d.group)
        where += f" and group_key=${len(args)}"
    elif not d.all:
        raise HTTPException(422, "Nothing selected")
    res = await db.execute(f"update cleaning_changes set status=$3 where {where}", *args)
    return {"ok": True, "updated": int(res.split()[-1])}


class EditIn(BaseModel):
    row: int
    column: str
    value: str
    remember: bool = True


@router.post("/runs/{run_id}/edit")
async def edit_cell(run_id: str, e: EditIn, ctx: Ctx = Depends(require("clean_data"))):
    return await editing.edit_cell(run_id, e.row, e.column, e.value, e.remember, ctx)


@router.post("/runs/{run_id}/apply")
async def apply_run(run_id: str, ctx: Ctx = Depends(require("clean_data"))):
    return await apply.apply_run(run_id, ctx)


@router.post("/runs/{run_id}/undo")
async def undo_run(run_id: str, ctx: Ctx = Depends(require("clean_data"))):
    return await undo.undo_run(run_id, ctx)


class ClearIn(BaseModel):
    shop_name: str = Field(default="", max_length=300)


@router.post("/clear-all")
async def clear_all_data(body: ClearIn = ClearIn(), ctx: Ctx = Depends(require("manage_org"))):
    return await undo.clear_all_data(ctx, body.shop_name)


@router.delete("/uploads/{upload_id}")
async def delete_upload(upload_id: str, ctx: Ctx = Depends(require("upload_data"))):
    return await undo.delete_upload(upload_id, ctx)


@router.delete("/batches/{batch_id}")
async def delete_batch(batch_id: str, ctx: Ctx = Depends(require("upload_data"))):
    return await undo.delete_batch(batch_id, ctx)


@router.get("/runs/{run_id}/skipped.csv")
async def skipped_csv(run_id: str, ctx: Ctx = Depends(require("view_finance"))):
    import csv
    import io

    from fastapi.responses import StreamingResponse

    run = await db.fetchrow(
        "select stats, (select file_name from uploads where id=upload_id) fn from cleaning_runs where id=$1 and org_id=$2",
        run_id, ctx.org_id)
    if not run:
        raise HTTPException(404)
    items = ((run["stats"] or {}).get("skipped") or {}).get("items") or []
    cols = []
    seen = set()
    for it in items:
        for k in (it.get("data") or {}).keys():
            if k not in seen:
                seen.add(k)
                cols.append(k)
    buf = io.StringIO()
    buf.write("﻿")
    w = csv.writer(buf)
    w.writerow(["row_index", "reason_ar", "reason_en", *cols])
    for it in items:
        data = it.get("data") or {}
        row = it.get("row")
        w.writerow([row + 1 if isinstance(row, int) else "", it.get("reason_ar", ""), it.get("reason", ""),
                    *(data.get(c, "") for c in cols)])
    buf.seek(0)
    fn = (run["fn"] or "import").rsplit(".", 1)[0]
    ascii_name = re.sub(r"[^A-Za-z0-9_.-]+", "_", fn).strip("_") or "import"
    from urllib.parse import quote
    disposition = (f'attachment; filename="skipped_{ascii_name}.csv"; '
                   f"filename*=UTF-8''{quote('skipped_' + fn + '.csv')}")
    return StreamingResponse(iter([buf.getvalue()]), media_type="text/csv; charset=utf-8",
                             headers={"content-disposition": disposition})


@router.get("/rules")
async def rules(offset: int = 0, limit: int = paging.PAGE, ctx: Ctx = Depends(require("view_finance"))):
    start, size = paging.bounds(offset, limit)
    total, items = await asyncio.gather(
        db.fetchval("select count(*) from cleaning_rules where org_id=$1", ctx.org_id),
        db.fetch("""select r.*, p.full_name created_by_name from cleaning_rules r left join profiles p on p.id=r.created_by
                    where r.org_id=$1 order by r.times_applied desc, r.created_at desc, r.id offset $2 limit $3""", ctx.org_id, start, size))
    return {"total": total, "items": items}


@router.delete("/rules/{rule_id}")
async def delete_rule(rule_id: str, ctx: Ctx = Depends(require("clean_data"))):
    await db.execute("delete from cleaning_rules where id=$1 and org_id=$2", rule_id, ctx.org_id)
    return {"ok": True}
