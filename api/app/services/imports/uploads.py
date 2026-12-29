import hashlib
import json
import logging
import time

from fastapi import HTTPException

from ... import db, heavy
from ...auth import Ctx
from ...cleaning import sector as SEC
from ...cleaning.fields import ENTITY_KEY, ENTITY_LABELS, FIELDS, LABELS, NEEDS, entity_state
from ...cleaning.io import MAX_BYTES, MAX_ROWS, TooLarge, TooManyRows, read_table
from .. import columns
from .values import whole

log = logging.getLogger(__name__)
FOLDER_BRANCH = "__folder_branch__"
HIDDEN_KEYS = {ENTITY_KEY, SEC.SECTOR_KEY, FOLDER_BRANCH}
_HASH_COLUMN: tuple[bool, float] | None = None
_HASH_RECHECK = 60.0


def field_catalog():
    return [{"key": k, "kind": v[0], "en": LABELS[k][0], "ar": LABELS[k][1]} for k, v in FIELDS.items()]


def too_big(e: Exception) -> HTTPException:
    if isinstance(e, TooManyRows):
        return HTTPException(413, {"en": f"This file has {e.rows:,} rows. Idrak takes up to {MAX_ROWS:,} rows per file.",
                                   "ar": f"الملف فيه {e.rows:,} صف، وإدراك بياخد لحد {MAX_ROWS:,} صف بالملف الواحد."})
    mb = MAX_BYTES // (1024 * 1024)
    return HTTPException(413, {"en": f"This file is larger than {mb} MB.", "ar": f"الملف أكبر من {mb} ميغا."})


async def uploads_have_hash() -> bool:
    global _HASH_COLUMN
    if _HASH_COLUMN is None or (not _HASH_COLUMN[0] and time.monotonic() - _HASH_COLUMN[1] > _HASH_RECHECK):
        found = bool(await db.fetchval("select 1 from information_schema.columns"
                                      " where table_name='uploads' and column_name='content_hash'"))
        if not found:
            log.warning("uploads.content_hash is missing (migration 017 not applied yet): "
                        "the same file can be imported twice until it is")
        _HASH_COLUMN = (found, time.monotonic())
    return _HASH_COLUMN[0]


def content_hash(headers: list[str], rows: list[list]) -> str:
    h = hashlib.sha256()
    h.update("\u0000".join(str(x or "").strip() for x in headers).encode("utf-8"))
    for r in rows:
        h.update(b"\n")
        h.update("\u0000".join("" if v is None else str(v).strip() for v in r).encode("utf-8"))
    return h.hexdigest()


def _stored(rows: list[list]) -> str:
    """The rows as JSON text, one row at a time: a single call for a large file would hold up every other thread."""
    return "[" + ",".join(json.dumps([v if isinstance(v, (int, float, str)) or v is None else str(v) for v in r]) for r in rows) + "]"


async def create_upload(ctx: Ctx, filename: str, data: bytes, source: str = "upload", batch_id: str | None = None):
    try:
        headers, rows, sheets = await heavy.run(len(data) > heavy.LARGE_BYTES, read_table, filename, data)
    except (TooManyRows, TooLarge) as e:
        raise too_big(e) from e
    except Exception as e:
        raise HTTPException(422, {"en": f"Could not read this file: {e}",
                                  "ar": "ما قدرنا نقرأ هالملف. ارفع ملف CSV أو Excel سليم."}) from e
    if not headers:
        raise HTTPException(422, {"en": "No header row found", "ar": "ما لقينا صف عناوين بالملف."})
    if not rows:
        raise HTTPException(422, {"en": "This file has column headings but no rows under them.",
                                  "ar": "الملف فيه عناوين أعمدة بس ما فيه ولا صف تحتها."})
    for reserved in HIDDEN_KEYS & set(headers):
        raise HTTPException(422, {"en": f"A column can't be named {reserved}",
                                  "ar": f"ما بصير يكون اسم عمود {whole(reserved)}."})
    mapping = await columns.read(ctx, headers, rows)
    large = len(rows) > heavy.LARGE_ROWS
    entity = entity_state(headers, mapping)["entity"]
    prior = await columns.industry(ctx.org_id)
    mapping[SEC.SECTOR_KEY] = {"detected": SEC.detect(headers, rows, prior)}
    cols = "org_id,uploaded_by,batch_id,file_name,file_size,source,entity,sheet_name,row_count,column_count,columns,mapping,status"
    vals = "$1,$2,$3,$4,$5,$6,$7,$8,$9,$10,$11,$12,'mapped'"
    extra: tuple = ()
    if await uploads_have_hash():
        cols, vals, extra = cols + ",content_hash", vals + ",$13", (await heavy.run(large, content_hash, headers, rows),)
    uid = await db.fetchval(f"insert into uploads({cols}) values({vals}) returning id",
                            ctx.org_id, ctx.user.id, batch_id, filename, len(data), source, entity, sheets[0] if sheets else None, len(rows), len(headers), headers, mapping,
                            *extra)
    await db.execute("insert into upload_data(upload_id, org_id, raw_rows) values($1,$2,$3::text::jsonb)", uid, ctx.org_id,
                     await heavy.run(large, _stored, rows))
    await db.audit(ctx.org_id, ctx.user.id, "upload.created", "upload", str(uid), {"file": filename, "rows": len(rows)})
    return await get_upload(str(uid), ctx)


async def get_upload(upload_id: str, ctx: Ctx):
    u = await db.fetchrow("select * from uploads where id=$1 and org_id=$2", upload_id, ctx.org_id)
    if not u:
        raise HTTPException(404, "Upload not found")
    d = await db.fetchrow(
        "select (select coalesce(jsonb_agg(e), '[]'::jsonb)"
        "          from (select e from jsonb_array_elements(raw_rows) e limit 25) t) preview"
        " from upload_data where upload_id=$1", upload_id)
    u["preview"] = (d["preview"] if d else []) or []
    u["fields"] = field_catalog()
    u["entity_check"] = entity_state(u["columns"] or [], u["mapping"])
    u["sector_check"] = SEC.sector_state(u["columns"] or [], u["preview"], u["mapping"])
    u["mapping"] = {h: m for h, m in (u["mapping"] or {}).items() if h not in HIDDEN_KEYS}
    u["entities"] = {k: {"en": v[0], "ar": v[1], "needs": NEEDS[k]} for k, v in ENTITY_LABELS.items()}
    u["entity_label"] = ENTITY_LABELS.get(u["entity"], ENTITY_LABELS["unknown"])
    u["last_run_id"] = await db.fetchval("select id from cleaning_runs where upload_id=$1 order by started_at desc limit 1", upload_id)
    return u
