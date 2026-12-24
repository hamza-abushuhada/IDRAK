from functools import lru_cache
import datetime as dt
import hashlib
import time
import json
import logging
import re
import uuid
from collections import Counter, defaultdict
from decimal import Decimal, InvalidOperation, ROUND_HALF_UP

import asyncpg
import httpx
from rapidfuzz import fuzz
from fastapi import APIRouter, Depends, File, HTTPException, Request, UploadFile
from pydantic import BaseModel

from .. import db
from ..auth import Ctx, require
from ..cleaning import engine
from ..cleaning import parsers as cleaning_parsers
from ..cleaning.arabic import PAYMENT_LOOKUP, match_key, place_key
from ..cleaning.context import KIND_ALIAS, load_context
from ..cleaning import learning, receipt_tax, referee, safety
from ..cleaning import sector as SEC
from ..cleaning.fields import (ENTITIES, ENTITY_KEY, ENTITY_LABELS, FIELDS, LABELS, LINE_ATTRS, NEEDS, SALE_ATTRS, auto_map,
                               entity_state, field_signature, kind_of, remembered_entity)
from ..cleaning.io import MAX_BYTES, MAX_ROWS, TooLarge, TooManyRows, gunzip, read_table
from ..services import ai
from ..services import branches as branch_upkeep

router = APIRouter(prefix="/data", tags=["data"])
log = logging.getLogger(__name__)
MERGE_RULES = {"product_match", "person_match", "branch_map", "value_merge", "payment_map", "city_map"}
# Keys inside uploads.mapping that are not columns.
_HIDDEN_KEYS = {ENTITY_KEY, SEC.SECTOR_KEY}


def _field_catalog():
    return [{"key": k, "kind": v[0], "en": LABELS[k][0], "ar": LABELS[k][1]} for k, v in FIELDS.items()]


async def _ai_referee(ctx: Ctx, headers: list[str], rows: list[list], mapping: dict[str, dict],
                      skip: set[str]) -> dict[str, dict]:
    """Let the AI referee the uncertain columns (cleaning/referee.py). Fails open.

    Goes through the org's daily AI budget like the assistant: over the cap, the
    mapping stays as the rules left it. The call's cost is tracked by ai.track().
    """
    if not ai.available() or not referee.candidates(headers, mapping, skip):
        return mapping
    if not await ai.budget_reserve(ctx.org_id):
        return mapping
    try:
        return await referee.arbitrate(
            headers, rows, mapping,
            lambda judge, decided: ai.map_columns(judge, decided, ctx.org_id, ctx.user.id), skip=skip)
    finally:
        await ai.budget_release(ctx.org_id)


# ── Phase 3: what companies confirmed (cleaning/learning.py). Every DB step
# here fails open: on any error the mapping works exactly as it did before. ──

_SHARED_TTL = 600  # seconds; a newly promoted header reaches uploads within 10 minutes
# Counts only, never which org voted: header, field, how many orgs and users
# chose it, and how many orgs voted on the header at all. Demo orgs don't count.
_SHARED_SQL = """select header_key, field, orgs, voters, total from (
                   select v.header_key, v.field, count(*) orgs, count(distinct v.voted_by) voters,
                          sum(count(*)) over (partition by v.header_key) total
                     from mapping_votes v join organizations o on o.id = v.org_id
                    where not o.is_demo
                    group by v.header_key, v.field) t
                  where orgs >= $1"""


async def _shared_synonyms() -> dict[str, str]:
    """header_key -> field that enough companies agree on; cached, {} on any error."""
    hit = db.cache_get(("shared_synonyms",), _SHARED_TTL)
    if hit is not None:
        return hit
    try:
        shared = learning.promote(await db.fetch(_SHARED_SQL, learning.MIN_ORGS))
    except Exception:
        log.warning("shared synonyms unavailable", exc_info=True)
        shared = {}  # cached too, so a missing table isn't queried on every upload
    return db.cache_set(("shared_synonyms",), shared)


async def _record_votes(ctx: Ctx, votes: list[tuple[str, str]]) -> None:
    """One vote per org per header (an org changing its mind replaces its vote)."""
    if not votes:
        return
    try:
        async with db.transaction() as c:
            await c.executemany("""insert into mapping_votes(org_id,header_key,field,voted_by) values($1,$2,$3,$4)
                                   on conflict (org_id,header_key) do update
                                   set field=excluded.field, voted_by=excluded.voted_by, updated_at=now()""",
                                [(ctx.org_id, k, f, ctx.user.id) for k, f in votes])
    except Exception:
        log.warning("mapping votes not saved", exc_info=True)


async def _load_file_memory(org_id: str, headers: list[str]) -> dict | None:
    fp = learning.fingerprint(headers)
    if fp is None:
        return None
    try:
        return await db.fetchrow("select columns, entity, signature, confirmed_by from mapping_fingerprints"
                                 " where org_id=$1 and fingerprint=$2", org_id, fp)
    except Exception:
        log.warning("file memory unavailable", exc_info=True)
        return None


async def _forget_file_memory(org_id: str, column_lists: list[list[str]]) -> None:
    """Forget the remembered format of deleted files, unless another upload still has those columns.

    Deleting a file and uploading it again brought back the type confirmed the first
    time, even when that first choice was the wrong one.
    """
    try:
        gone = {fp for cols in column_lists if (fp := learning.fingerprint(cols or []))}
        if not gone:
            return
        for r in await db.fetch("select columns from uploads where org_id=$1", org_id):
            gone.discard(learning.fingerprint(r["columns"] or []))
        if gone:
            await db.execute("delete from mapping_fingerprints where org_id=$1 and fingerprint = any($2::text[])",
                             org_id, list(gone))
    except Exception:
        log.warning("file memory not forgotten", exc_info=True)


async def _remember_file(ctx: Ctx, headers: list[str], rows: list[list], mapping: dict, state: dict) -> None:
    """Save this file's confirmed mapping and type under its fingerprint (cleaning/learning.py)."""
    try:
        rec = learning.file_memory(headers, rows, mapping, state)
        if rec is None:
            return
        fp, saved = rec
        await db.execute("""insert into mapping_fingerprints(org_id,fingerprint,columns,entity,signature,confirmed_by)
                            values($1,$2,$3,$4,$5,$6)
                            on conflict (org_id,fingerprint) do update
                            set columns=excluded.columns, entity=excluded.entity, signature=excluded.signature,
                                confirmed_by=excluded.confirmed_by, updated_at=now()""",
                         ctx.org_id, fp, saved["columns"], saved["entity"], saved["signature"],
                         ctx.user.id if saved["entity"] else None)
    except Exception:
        log.warning("file memory not saved", exc_info=True)


async def _industry_prior(org_id: str) -> str | None:
    """The shop's own industry as a business type, used unless the file clearly says otherwise. Fails open."""
    try:
        return SEC.from_industry(await db.fetchval("select industry from organizations where id=$1", org_id))
    except Exception:
        log.warning("industry unavailable for sector detection", exc_info=True)
        return None


_BLOCKED = {"en": "Confirm the file type first: Idrak isn't sure what this file is "
                  "(sales, customers, products, supplier prices or a generic table). "
                  "Choose it on the column mapping step, then clean again.",
            "ar": "أكّد نوع الملف أول: إدراك مش متأكد شو هالملف "
                  "(مبيعات، زبائن، أصناف، أسعار موردين أو جدول عام). "
                  "اختاره بخطوة ربط الأعمدة وبعدين نظّف من جديد."}


def _whole(value) -> str:
    """A name, number or date inside an Arabic sentence, kept in its own reading order."""
    return f"\u2068{value}\u2069"


_SHEET_CLOSED = {"en": "Couldn't open the sheet. Make sure sharing is set to 'Anyone with the link'.",
                 "ar": "ما قدرنا نفتح الشيت. تأكد إنه مشارك كـ «أي حدا معه الرابط»."}
_IMPORTED = {"en": "This file is already imported.", "ar": "هذا الملف مستورد من قبل."}


def _too_big(e: Exception) -> HTTPException:
    if isinstance(e, TooManyRows):
        return HTTPException(413, {"en": f"This file has {e.rows:,} rows. Idrak takes up to {MAX_ROWS:,} rows per file.",
                                   "ar": f"الملف فيه {e.rows:,} صف، وإدراك بياخد لحد {MAX_ROWS:,} صف بالملف الواحد."})
    mb = MAX_BYTES // (1024 * 1024)
    return HTTPException(413, {"en": f"This file is larger than {mb} MB.", "ar": f"الملف أكبر من {mb} ميغا."})


async def _create_upload(ctx: Ctx, filename: str, data: bytes, source: str = "upload", batch_id: str | None = None):
    try:
        headers, rows, sheets = read_table(filename, data)
    except (TooManyRows, TooLarge) as e:
        raise _too_big(e) from e
    except Exception as e:
        raise HTTPException(422, {"en": f"Could not read this file: {e}",
                                  "ar": "ما قدرنا نقرأ هالملف. ارفع ملف CSV أو Excel سليم."}) from e
    if not headers:
        raise HTTPException(422, {"en": "No header row found", "ar": "ما لقينا صف عناوين بالملف."})
    if not rows:            # else it is scored 0 and offered for import, with nothing in it
        raise HTTPException(422, {"en": "This file has column headings but no rows under them.",
                                  "ar": "الملف فيه عناوين أعمدة بس ما فيه ولا صف تحتها."})
    for reserved in _HIDDEN_KEYS & set(headers):
        raise HTTPException(422, {"en": f"A column can't be named {reserved}",
                                  "ar": f"ما بصير يكون اسم عمود {_whole(reserved)}."})
    # بصمة الملف: نفس أعمدة ملف نظّفته الشركة قبل؟ ربطه المؤكَّد بيرجع فوراً
    # (source=memory, via=file) بلا ذكاء اصطناعي، والقيم بتنفحص: عمود تغيّرت
    # قيمه عن آخر مرة بيرجع أصفر للمراجعة.
    saved = await _load_file_memory(ctx.org_id, headers)
    from_file = learning.apply_file_memory(headers, rows, saved) if saved else None
    if from_file:
        mapping, explicit_unused = from_file
    else:
        # نمرّر الصفوف: الربط يعتمد على اسم العمود وعلى شكل قيمه معاً، والأعمدة
        # الضعيفة تُعلَّم "review" فيطلب منها الواجهة تأكيداً قبل التنظيف.
        # والأسماء اللي أكّدتها ≥3 شركات (مرادفات مشتركة) بتنقرأ قبل التقريبية.
        mapping = auto_map(headers, rows, shared=await _shared_synonyms())
        # ربط الأعمدة اللي عدّله المستخدم قبل تنحفظ كقواعد، فملف الشهر الجاي
        # من نفس نظام الكاشير بينربط لحاله. القيمة الفاضية = "لا تستخدم"
        # صراحةً، فما نخلّي الذكاء الاصطناعي يرجّعها.
        remembered = {r["match_value"]: (r["replace_value"] or "")
                      for r in await db.fetch(
                          "select match_value, replace_value from cleaning_rules"
                          " where org_id=$1 and column_kind='column'", ctx.org_id)}
        explicit_unused = set()
        used_rules = [h for h in headers if h in remembered]
        if used_rules:
            # The "applied" counter on the data page; it only moved when a rule was re-learned.
            await db.execute("update cleaning_rules set times_applied = times_applied + 1"
                             " where org_id=$1 and column_kind='column' and match_value = any($2::text[])",
                             ctx.org_id, used_rules)
        for h in headers:
            if h not in remembered:
                continue
            want = remembered[h]
            if want == "":
                mapping[h] = {"field": None, "confidence": 1.0, "source": "memory"}
                explicit_unused.add(h)
            elif want in FIELDS:
                mapping[h] = {"field": want, "confidence": 1.0, "source": "memory"}
        held = {m.get("field") for m in mapping.values()}
        for h in used_rules:
            if learning.stock_read_as_sold(h, mapping[h]["field"], held):
                mapping[h] = {"field": "stock", "confidence": 0.8, "source": "memory", "review": True}
        seen_fields: set[str] = set()
        for h in headers:
            f = mapping[h]["field"]
            if f and f in seen_fields:
                mapping[h] = {"field": None, "confidence": 0.0, "source": None}
            elif f:
                seen_fields.add(f)
    # الذكاء الاصطناعي حَكَم: يُسأل عن الأعمدة الفاضية والمعلّمة "review"
    # فقط، وما بيغيّر عموداً متأكدين منه (cleaning/referee.py). بياخد ثواني
    # وأحياناً يعلّق والرفع كله واقف عليه، فمهلته قصيرة؛ تأخّر أو فشل،
    # نكمّل بالربط كما هو وبنفس علامات المراجعة.
    mapping = await _ai_referee(ctx, headers, rows, mapping, explicit_unused)
    # نوع الملف المؤكَّد على آخر ملف بنفس الأعمدة بينتقل، بس إذا ولا عمود
    # رجع للمراجعة وكل عمود محافظ على حقله (نفس قاعدة field_signature).
    if from_file and (carried := learning.carried_entity(headers, mapping, saved)):
        mapping[ENTITY_KEY] = remembered_entity(headers, mapping, carried)
    entity = entity_state(headers, mapping)["entity"]
    # The business type, read from the headers and the first rows; the user can change it on the mapping step.
    prior = await _industry_prior(ctx.org_id)
    mapping[SEC.SECTOR_KEY] = {"detected": SEC.detect(headers, rows, prior)}
    cols = "org_id,uploaded_by,batch_id,file_name,file_size,source,entity,sheet_name,row_count,column_count,columns,mapping,status"
    vals = "$1,$2,$3,$4,$5,$6,$7,$8,$9,$10,$11,$12,'mapped'"
    extra: tuple = ()
    if await uploads_have_hash():
        cols, vals, extra = cols + ",content_hash", vals + ",$13", (content_hash(headers, rows),)
    uid = await db.fetchval(f"insert into uploads({cols}) values({vals}) returning id",
                            ctx.org_id, ctx.user.id, batch_id, filename, len(data), source, entity, sheets[0] if sheets else None, len(rows), len(headers), headers, mapping,
                            *extra)
    safe_rows = [[v if isinstance(v, (int, float, str)) or v is None else str(v) for v in r] for r in rows]
    await db.execute("insert into upload_data(upload_id, org_id, raw_rows) values($1,$2,$3)", uid, ctx.org_id, safe_rows)
    await db.audit(ctx.org_id, ctx.user.id, "upload.created", "upload", str(uid), {"file": filename, "rows": len(rows)})
    return await get_upload(str(uid), ctx)


@router.get("/fields")
async def fields():
    return {"fields": _field_catalog(), "entities": {k: {"en": v[0], "ar": v[1]} for k, v in ENTITY_LABELS.items()}}


@router.post("/uploads")
async def upload(file: UploadFile = File(...), ctx: Ctx = Depends(require("upload_data"))):
    data = await file.read()
    if len(data) > 4 * 1024 * 1024:
        raise HTTPException(413, "File too large for direct upload (max 4MB)")
    return await _create_upload(ctx, file.filename or "upload.csv", data)


# ── Large files: sent in parts ────────────────────────────────────────────────
# Vercel refuses any request over 4.5 MB before it reaches the API, and the browser
# showed that as "network". The site gzips the file, sends it in parts of up to
# 4 MB (one request each, kept in upload_parts), then asks to finish: the parts
# are joined, unpacked and uploaded like any other file.
PART_BYTES = 4 * 1024 * 1024
MAX_PARTS = 64


@router.post("/transfers/{transfer_id}/parts/{seq}")
async def upload_part(transfer_id: uuid.UUID, seq: int, request: Request, ctx: Ctx = Depends(require("upload_data"))):
    if not 0 <= seq < MAX_PARTS:
        raise HTTPException(413, {"en": "This file is too large.", "ar": "الملف كبير كثير."})
    data = await request.body()
    if not data or len(data) > PART_BYTES:
        raise HTTPException(413, "Each part must be 1 byte to 4 MB")
    if seq == 0:  # parts of uploads that never finished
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
    if data[:2] == bytes((0x1F, 0x8B)):  # gzipped by the browser
        try:
            data = gunzip(data)
        except TooLarge as e:
            raise _too_big(e) from e
        except Exception as e:
            raise HTTPException(422, {"en": "The file arrived damaged. Upload it again.",
                                      "ar": "الملف وصل تالف. ارفعه مرة ثانية."}) from e
    name = (body.file_name or "").strip()[:200] or "upload"
    if body.batch_id:
        return await _add_batch_file(ctx, body.batch_id, name, data)
    return await _create_upload(ctx, name, data)


def _column_values(upload: dict, field: str) -> list[str]:
    for index, header in enumerate(upload["columns"]):
        if (upload["mapping"].get(header) or {}).get("field") == field:
            return [str(row[index]).strip() for row in upload["raw_rows"] if index < len(row) and row[index] not in (None, "")]
    return []


def _column_index(upload: dict, field: str) -> int | None:
    return next((index for index, header in enumerate(upload["columns"])
                 if (upload["mapping"].get(header) or {}).get("field") == field), None)


def _valid_barcode(value: str) -> bool:
    digits = re.sub(r"\D", "", value)
    return 8 <= len(digits) <= 14 and len(set(digits)) > 1


def same_person(stored: str | None, given: str | None, phone: str | None = None) -> bool:
    """Whether one phone number's two names are one customer.

    A phone is good evidence, not proof: a shop, a family and a delivery desk share
    one number, and a sales file that puts a different name against it is telling us
    so. Linking the sale anyway hangs one person's history on another. A side with no
    real name of its own (blank, or the number used as the name) never contradicts.
    """
    a, b = str(stored or "").strip(), str(given or "").strip()
    ph = str(phone or "").strip()
    if not a or not b or a == ph or b == ph:
        return True
    ka, kb = match_key(a), match_key(b)
    if not ka or not kb or ka == kb:
        return True
    # A longer form of the same name ("Ali Hassan" / "Ali Hassan Omar"), or a spelling
    # slip, is the same person; two different names are not.
    return engine.subset_match(ka, kb) or fuzz.token_sort_ratio(ka, kb) >= 85


# Whether uploads.content_hash exists yet (db/migrations/017_import_safety.sql).
# The code must not depend on the deploy order: released before the migration, an
# INSERT naming the column would fail and NO FILE COULD BE UPLOADED AT ALL. So the
# column is asked for once and the duplicate-file guard simply stays off until it is
# there. A negative answer is re-checked a minute later, so the guard starts working
# as soon as the migration runs, without a restart.
_HASH_COLUMN: tuple[bool, float] | None = None
_HASH_RECHECK = 60.0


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
    """A fingerprint of what the file says, not of its bytes or its name.

    Excel rewrites bytes on every save and people rename exports ("sales (1).xlsx"),
    so neither identifies a file. The parsed table does: the same export, renamed or
    re-saved, hashes the same and the import refuses to write it twice.
    """
    h = hashlib.sha256()
    h.update("\u0000".join(str(x or "").strip() for x in headers).encode("utf-8"))
    for r in rows:
        h.update(b"\n")
        h.update("\u0000".join("" if v is None else str(v).strip() for v in r).encode("utf-8"))
    return h.hexdigest()


# SKUs a file writes where it has none: they identify nothing and must never join items.
_SKU_PLACEHOLDERS = {"", "0", "00", "000", "NA", "N/A", "NONE", "NULL", "-", "--", "#N/A"}


def _sku_key(value: str | None) -> str:
    """An item code as an identity key, or "" when it cannot be one."""
    k = re.sub(r"\s+", "", str(value or "")).upper()
    if k in _SKU_PLACEHOLDERS or len(k) < 2 or set(k) <= {"0"}:
        return ""
    return k


async def _build_batch_report(batch_id: str, org_id: str) -> dict:
    uploads = await db.fetch("""select u.id,u.file_name,u.entity,u.row_count,u.columns,u.mapping,d.raw_rows
                                from uploads u join upload_data d on d.upload_id=u.id
                                where u.batch_id=$1 and u.org_id=$2 order by u.created_at""", batch_id, org_id)
    catalog_names: set[str] = set()
    sales_names: set[str] = set()
    catalog_barcodes: dict[str, set[str]] = defaultdict(set)
    customer_phones: set[str] = set()
    sales_phones: set[str] = set()
    files = []

    for upload in uploads:
        files.append({k: upload[k] for k in ("id", "file_name", "entity", "row_count")})
        names = _column_values(upload, "product")
        if upload["entity"] in ("products", "supplier_prices", "purchases"):
            catalog_names.update(match_key(v) for v in names if match_key(v))
            name_index = _column_index(upload, "product")
            barcode_index = _column_index(upload, "barcode")
            if name_index is not None and barcode_index is not None:
                for row in upload["raw_rows"]:
                    if name_index >= len(row) or barcode_index >= len(row):
                        continue
                    name, barcode = str(row[name_index] or "").strip(), str(row[barcode_index] or "").strip()
                    if name and _valid_barcode(barcode):
                        catalog_barcodes[re.sub(r"\D", "", barcode)].add(match_key(name))
        elif upload["entity"] == "sales":
            sales_names.update(match_key(v) for v in names if match_key(v))
            for value in _column_values(upload, "phone"):
                phone, _ = cleaning_parsers.parse_phone(value)
                if phone:
                    sales_phones.add(phone)
        elif upload["entity"] == "customers":
            for value in _column_values(upload, "phone"):
                phone, _ = cleaning_parsers.parse_phone(value)
                if phone:
                    customer_phones.add(phone)

    exact_products = sales_names & catalog_names
    unmatched_products = sales_names - catalog_names
    barcode_conflicts = sum(1 for names in catalog_barcodes.values() if len(names) > 1)
    warnings = []
    if sales_names and not catalog_names:
        warnings.append({"code": "missing_product_catalog", "count": len(sales_names)})
    if unmatched_products:
        warnings.append({"code": "unmatched_products", "count": len(unmatched_products)})
    if barcode_conflicts:
        warnings.append({"code": "barcode_conflicts", "count": barcode_conflicts})
    customer_matches = len(sales_phones & customer_phones)
    if sales_phones and customer_phones and customer_matches < len(sales_phones) * 0.5:
        warnings.append({"code": "low_customer_matches", "count": len(sales_phones) - customer_matches})
    unknown_files = sum(1 for upload in uploads if upload["entity"] == "unknown")
    if unknown_files:
        warnings.append({"code": "unknown_files", "count": unknown_files})

    rank = {"products": 1, "supplier_prices": 2, "purchases": 2, "customers": 3, "sales": 4, "unknown": 5}
    return {
        "files": files,
        "rows": sum(upload["row_count"] for upload in uploads),
        "recommended_order": [f["id"] for f in sorted(files, key=lambda f: rank.get(f["entity"], 5))],
        "relationships": {
            "sales_products": len(sales_names),
            "catalog_products": len(catalog_names),
            "exact_product_matches": len(exact_products),
            "unmatched_products": len(unmatched_products),
            "sales_customer_phones": len(sales_phones),
            "customer_phone_matches": customer_matches,
        },
        "review_samples": {"unmatched_products": sorted(unmatched_products)[:20]},
        "warnings": warnings,
    }


class BatchContract(BaseModel):
    currency: str = "JOD"


@router.post("/batches")
async def create_batch(ctx: Ctx = Depends(require("upload_data"))):
    contract = BatchContract().model_dump(mode="json")
    batch_id = await db.fetchval("insert into import_batches(org_id,created_by,contract) values($1,$2,$3) returning id",
                                 ctx.org_id, ctx.user.id, contract)
    await db.audit(ctx.org_id, ctx.user.id, "batch.started", "import_batch", str(batch_id))
    return await get_batch(str(batch_id), ctx)


@router.post("/batches/{batch_id}/files")
async def add_batch_file(batch_id: str, file: UploadFile = File(...), ctx: Ctx = Depends(require("upload_data"))):
    name, data = file.filename or "upload.csv", await file.read()
    if len(data) > 4 * 1024 * 1024:
        raise HTTPException(413, "File too large for direct upload (max 4MB)")
    return await _add_batch_file(ctx, batch_id, name, data)


async def _add_batch_file(ctx: Ctx, batch_id: str, name: str, data: bytes):
    batch = await db.fetchrow("select status from import_batches where id=$1 and org_id=$2", batch_id, ctx.org_id)
    if not batch:
        raise HTTPException(404, "Import batch not found")
    count = await db.fetchval("select count(*) from uploads where batch_id=$1 and org_id=$2", batch_id, ctx.org_id)
    if count >= 8:
        raise HTTPException(422, "A batch supports up to 8 files")
    uploaded = await _create_upload(ctx, name, data, source="batch", batch_id=batch_id)
    report = await _build_batch_report(batch_id, ctx.org_id)
    await db.execute("update import_batches set link_report=$2,updated_at=now() where id=$1", batch_id, report)
    return uploaded


@router.post("/batches/{batch_id}/finalize")
async def finalize_batch(batch_id: str, ctx: Ctx = Depends(require("clean_data"))):
    count = await db.fetchval("select count(*) from uploads where batch_id=$1 and org_id=$2", batch_id, ctx.org_id)
    if count < 2:
        raise HTTPException(422, "An import batch needs at least two files")
    report = await _build_batch_report(batch_id, ctx.org_id)
    result = await db.execute("update import_batches set status='review',link_report=$3,updated_at=now() where id=$1 and org_id=$2",
                              batch_id, ctx.org_id, report)
    if result.endswith(" 0"):
        raise HTTPException(404, "Import batch not found")
    await db.audit(ctx.org_id, ctx.user.id, "batch.finalized", "import_batch", batch_id,
                   {"files": count, "rows": report["rows"]})
    return await get_batch(batch_id, ctx)


@router.get("/batches/{batch_id}")
async def get_batch(batch_id: str, ctx: Ctx = Depends(require("view_dashboard"))):
    batch = await db.fetchrow("select * from import_batches where id=$1 and org_id=$2", batch_id, ctx.org_id)
    if not batch:
        raise HTTPException(404, "Import batch not found")
    batch["uploads"] = await db.fetch("""select id,file_name,entity,row_count,status,health_before,health_after,
                                           (select id from cleaning_runs r where r.upload_id=uploads.id order by started_at desc limit 1) last_run_id
                                         from uploads where batch_id=$1 and org_id=$2 order by created_at""", batch_id, ctx.org_id)
    return batch


class UrlIn(BaseModel):
    url: str


# المضيفات المسموح بها للوجهة النهائية بعد إعادة التوجيه. الرابط الأصلي مثبّت
# على docs.google.com، لكن export يعيد التوجيه أحياناً إلى googleusercontent.com.
# نتحقّق أن الرحلة كلها تبقى داخل جوجل كدفاع عمق ضد إساءة إعادة التوجيه للوصول
# لموارد داخلية (SSRF).
_SHEET_HOST_SUFFIXES = (".google.com", ".googleusercontent.com")


@router.post("/import-url")
async def import_url(u: UrlIn, ctx: Ctx = Depends(require("upload_data"))):
    m = re.search(r"docs\.google\.com/spreadsheets/d/([\w-]+)", u.url)
    if not m:
        raise HTTPException(422, {"en": "Paste a Google Sheets share link (Anyone with the link can view)",
                                  "ar": "الصق رابط مشاركة من Google Sheets (أي حدا معه الرابط بيقدر يشوف)."})
    gid = re.search(r"gid=(\d+)", u.url)
    url = f"https://docs.google.com/spreadsheets/d/{m.group(1)}/export?format=csv" + (f"&gid={gid.group(1)}" if gid else "")
    try:
        async with httpx.AsyncClient(timeout=30, follow_redirects=True, max_redirects=5) as cx:
            r = await cx.get(url)
    except httpx.HTTPError as e:
        # خطأ شبكة أو تجاوز لعدد إعادات التوجيه: نردّ 422 لطيفة بدل 500.
        raise HTTPException(422, _SHEET_CLOSED) from e
    final_host = (r.url.host or "").lower()
    if not any(final_host.endswith(s) for s in _SHEET_HOST_SUFFIXES):
        raise HTTPException(422, _SHEET_CLOSED)
    if r.status_code != 200 or "text/html" in r.headers.get("content-type", ""):
        raise HTTPException(422, _SHEET_CLOSED)
    return await _create_upload(ctx, "google-sheet.csv", r.content, source="google_sheet")


@router.get("/uploads")
async def list_uploads(ctx: Ctx = Depends(require("view_dashboard"))):
    return await db.fetch("""select u.id, u.batch_id, u.file_name, u.file_size, u.source, u.entity, u.row_count, u.column_count, u.status, u.health_before, u.health_after,
                                    u.imported_rows, u.created_at, p.full_name uploaded_by_name,
                                    (select id from cleaning_runs r where r.upload_id=u.id order by started_at desc limit 1) last_run_id,
                                    exists(select 1 from upload_data d where d.upload_id=u.id) has_data
                             from uploads u left join profiles p on p.id=u.uploaded_by where u.org_id=$1 order by u.created_at desc""", ctx.org_id)


@router.get("/uploads/{upload_id}")
async def get_upload(upload_id: str, ctx: Ctx = Depends(require("view_dashboard"))):
    u = await db.fetchrow("select * from uploads where id=$1 and org_id=$2", upload_id, ctx.org_id)
    if not u:
        raise HTTPException(404, "Upload not found")
    d = await db.fetchrow(
        "select (select coalesce(jsonb_agg(e), '[]'::jsonb)"
        "          from (select e from jsonb_array_elements(raw_rows) e limit 25) t) preview"
        " from upload_data where upload_id=$1", upload_id)
    u["preview"] = (d["preview"] if d else []) or []
    u["fields"] = _field_catalog()
    # نوع الملف: المكتشف، أسباب طلب التأكيد، وتأكيد المستخدم إن وُجد.
    u["entity_check"] = entity_state(u["columns"] or [], u["mapping"])
    u["sector_check"] = SEC.sector_state(u["columns"] or [], u["preview"], u["mapping"])
    u["mapping"] = {h: m for h, m in (u["mapping"] or {}).items() if h not in _HIDDEN_KEYS}
    u["entities"] = {k: {"en": v[0], "ar": v[1], "needs": NEEDS[k]} for k, v in ENTITY_LABELS.items()}
    u["entity_label"] = ENTITY_LABELS.get(u["entity"], ENTITY_LABELS["unknown"])
    u["last_run_id"] = await db.fetchval("select id from cleaning_runs where upload_id=$1 order by started_at desc limit 1", upload_id)
    return u


class MappingIn(BaseModel):
    mapping: dict[str, str | None]
    # نوع الملف اللي أكّده أو اختاره المستخدم (sales / customers / ...).
    entity: str | None = None
    # نوع النشاط (supermarket / restaurant / pharmacy / clothing / general)؛ "auto" يرجّع الاكتشاف التلقائي.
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
    before = {h: dict(cur.get(h) or {}) for h in headers}  # as the screen showed it, for the shared votes
    learned = []
    for h, f in m.mapping.items():
        # أعمدة الملف فقط: مفتاح غريب (مثل مفتاح تأكيد النوع) لا يُكتب ولا يُحفظ كقاعدة.
        if h not in headers:
            continue
        cur[h] = {**(cur.get(h) or {}), "field": f if f in FIELDS else None, "source": "user", "confidence": 1.0,
                  "review": False, "evidence": None}
        # نحفظ اختيار المستخدم لاسم العمود نفسه، فيرجع يتطبّق تلقائياً
        # على كل ملف جاي من نفس نظام الكاشير.
        learned.append((ctx.org_id, "column", h, f if f in FIELDS else "", ctx.user.id))
    if learned:
        async with db.transaction() as c:
            await c.executemany("""insert into cleaning_rules(org_id,column_kind,match_value,replace_value,created_by)
                                   values($1,$2,$3,$4,$5)
                                   on conflict (org_id,column_kind,match_value) do update set replace_value=excluded.replace_value""", learned)
    if m.entity is not None:
        # التأكيد مربوط بهذا الربط بالذات: لو تغيّر عمود بعدين، يُطلب من جديد.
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
        report = await _build_batch_report(u["batch_id"], ctx.org_id)
        await db.execute("update import_batches set link_report=$2,updated_at=now() where id=$1", u["batch_id"], report)
    # الأعمدة اللي المستخدم غيّرها أو أكّدها وهي صفراء = صوت لهالشركة على
    # اسم العمود المطبَّع. ≥3 شركات متفقة → مرادف مشترك للكل (learning.py).
    await _record_votes(ctx, learning.votes(headers, before, m.mapping))
    return {"ok": True, "entity": entity, "entity_check": state,
            "sector_check": SEC.sector_state(headers, [], cur)}


@router.post("/uploads/{upload_id}/clean")
async def clean(upload_id: str, ctx: Ctx = Depends(require("clean_data"))):
    u = await db.fetchrow("select * from uploads where id=$1 and org_id=$2", upload_id, ctx.org_id)
    d = await db.fetchrow("select raw_rows from upload_data where upload_id=$1", upload_id)
    if not u or not d:
        raise HTTPException(404, "Upload data not found")
    headers = u["columns"]
    # التنظيف يعمل داخل الطلب. الملفات الكبيرة جداً تتجاوز مهلة الاستضافة
    # فيقطع الاتصال برسالة "network" بلا تفسير. نرفض بلطف ونطلب التقسيم.
    if len(d["raw_rows"]) > MAX_ROWS:
        raise HTTPException(413, {
            "en": f"This file has {len(d['raw_rows']):,} rows. Idrak cleans up to {MAX_ROWS:,} rows per file — "
                  "split it by month (e.g. one file per month) and upload them separately.",
            "ar": f"الملف فيه {len(d['raw_rows']):,} صف، وإدراك بينظّف لحد {MAX_ROWS:,} صف بالملف. "
                  "قسّمه (مثلاً ملف لكل شهر) وارفع كل واحد لحاله."})
    # نوع ملف غير مؤكَّد (مشتريات بشكل مبيعات، سجل هدر، أعمدة ناقصة...) لا
    # يُنظَّف حتى يؤكّده المستخدم. الواجهة تمنع الزر، وهذا يمنع أي مسار آخر.
    state = entity_state(headers, u["mapping"])
    if state["blocked"]:
        raise HTTPException(409, _BLOCKED)
    mapping = {h: ((u["mapping"] or {}).get(h) or {}).get("field") for h in headers}
    ctxk = await load_context(ctx.org_id)
    prior = await _industry_prior(ctx.org_id)
    sector = SEC.sector_state(headers, d["raw_rows"][:SEC.SAMPLE_ROWS], u["mapping"], prior)["sector"]
    res = engine.run(headers, d["raw_rows"], mapping, ctxk, entity=state["entity"], sector=sector)
    memory_hits = sum(1 for c in res["changes"] if c["rule"] == "memory")
    # The stored list is cut at 500. A new catalogue's items filled it, and the one
    # unreadable date after them was counted but never marked in the grid.
    res["flags"].sort(key=lambda f: f["reason"] == "unknown_product")
    # الصنف غير الموجود ليس سبباً لتخطّي الصف: الاستيراد ينشئه.
    # كان هنا فكانت كل صفوف ملف فيه أصناف جديدة تُتخطّى.
    blocking_flags = [f for f in res["flags"] if _blocks(f, mapping.get)]
    stats = {"rows_before": res["rows_before"], "rows_after": res["rows_after"], "issues": res["issues"], "clusters": res["clusters"],
             "conflicts": res["conflicts"],
             "flags": res["flags"][:500], "flag_count": len(res["flags"]),
             "blocking_flags": blocking_flags[:500], "blocking_flag_count": len(blocking_flags),
             # Every blocked cell, for the import. blocking_flags is cut at 500 for the
             # screen, and a big file's 501st future-dated row used to get imported.
             # Left out of what get_run sends (_HIDDEN_STATS).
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
    # الربط والنوع صاروا مؤكَّدين: نحفظهم تحت بصمة الملف للمرة الجاية.
    await _remember_file(ctx, headers, d["raw_rows"], u["mapping"] or {}, state)
    return await get_run(str(run_id), ctx)


# Kept on the run for the import, never sent: on a big file it outgrew what a
# response may carry (Vercel stops at 4.5 MB).
_HIDDEN_STATS = ("blocking_all",)


@router.get("/runs/{run_id}")
async def get_run(run_id: str, ctx: Ctx = Depends(require("view_dashboard"))):
    r = await db.fetchrow("""select r.*, u.file_name, u.columns, u.mapping, u.row_count, u.entity, u.batch_id from cleaning_runs r join uploads u on u.id=r.upload_id
                             where r.id=$1 and r.org_id=$2""", run_id, ctx.org_id)
    if not r:
        raise HTTPException(404, "Run not found")
    r["mapping"] = {h: m for h, m in (r["mapping"] or {}).items() if h not in _HIDDEN_KEYS}
    if r["stats"]:
        r["stats"] = {k: v for k, v in r["stats"].items() if k not in _HIDDEN_STATS}
    counts = await db.fetch("select rule, status, count(*) n from cleaning_changes where run_id=$1 group by 1,2", run_id)
    by_rule = defaultdict(lambda: {"proposed": 0, "approved": 0, "rejected": 0, "reverted": 0})
    for c in counts:
        by_rule[c["rule"]][c["status"]] += c["n"]
    r["rule_status"] = by_rule
    r["totals"] = {s: sum(v[s] for v in by_rule.values()) for s in ("proposed", "approved", "rejected", "reverted")}
    r["rules_meta"] = {k: {"en": v[0], "ar": v[1], "category": v[2], "tier": safety.tier(k)} for k, v in engine.RULES.items()}
    # The screen reads the tiers, it does not decide them: the import enforces the same
    # table (cleaning/safety.py), so a merge nobody approved is not written whatever
    # any client sends.
    r["safety_tiers"] = safety.tiers()
    r["needs_approval"] = sum(v["proposed"] for k, v in by_rule.items() if safety.tier(k) == safety.REVIEW_REQUIRED)
    r["flags_meta"] = {k: {"en": v[0], "ar": v[1]} for k, v in engine.FLAGS.items()}
    r["labels"] = {k: {"en": v[0], "ar": v[1]} for k, v in LABELS.items()}
    return r


@router.get("/runs/{run_id}/changes")
async def run_changes(run_id: str, rule: str | None = None, status: str | None = None, offset: int = 0, limit: int = 200,
                      ctx: Ctx = Depends(require("view_dashboard"))):
    where, args = "run_id=$1 and org_id=$2", [run_id, ctx.org_id]
    if rule:
        args.append(rule)
        where += f" and rule=${len(args)}"
    if status:
        args.append(status)
        where += f" and status=${len(args)}"
    total = await db.fetchval(f"select count(*) from cleaning_changes where {where}", *args)
    items = await db.fetch(f"select * from cleaning_changes where {where} order by row_index, column_name offset {int(offset)} limit {min(int(limit), 1000)}", *args)
    return {"total": total, "items": items}


@router.get("/runs/{run_id}/grid")
async def run_grid(run_id: str, offset: int = 0, limit: int = 100, only_changed: bool = False, ctx: Ctx = Depends(require("view_dashboard"))):
    r = await db.fetchrow("select r.upload_id, r.stats, u.columns from cleaning_runs r join uploads u on u.id=r.upload_id where r.id=$1 and r.org_id=$2", run_id, ctx.org_id)
    if not r:
        raise HTTPException(404)
    # Only the page's rows and their changes. It loaded the whole file and every
    # change for each page: 99,000 rows and 318,000 changes to show 60 rows.
    offset, limit = max(0, int(offset)), max(1, min(int(limit), 200))
    if only_changed:
        # Rows that need the user's eye too: one with nothing proposed was in neither
        # view, though the review tab sends people here to correct it.
        asked = sorted({f["row"] for f in (r["stats"] or {}).get("flags", []) if f["reason"] != "unknown_product"})
        rows_q = "select row_index from cleaning_changes where run_id=$1 union select unnest($2::int[])"
        total = await db.fetchval(f"select count(*) from ({rows_q}) t", run_id, asked)
        idxs = [x["row_index"] for x in await db.fetch(
            f"select row_index from ({rows_q}) t order by 1 offset $3 limit $4", run_id, asked, offset, limit)]
    else:
        total = await db.fetchval("select jsonb_array_length(raw_rows) from upload_data where upload_id=$1",
                                  r["upload_id"]) or 0
        idxs = list(range(offset, min(offset + limit, total)))
    raw = {x["i"]: x["e"] for x in await db.fetch(
        """select (t.ord - 1)::int i, t.e from upload_data d, jsonb_array_elements(d.raw_rows) with ordinality t(e, ord)
           where d.upload_id=$1 and t.ord - 1 = any($2::bigint[])""", r["upload_id"], idxs)} if idxs else {}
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


# Names a file repeats on every sale. Correcting one corrects the rows that spell it the
# same way: the rest of a misspelt branch would otherwise still open a branch of its own.
# Not a product or a person: two of them can share a name.
_SAME_EVERYWHERE = {"branch", "payment", "city", "area", "category", "company"}


def _after_edit(stats: dict, row: int, column: str, old: str, before: list[dict], after: list[dict],
                field_of, everywhere: bool, taxed_rows: set[int]) -> dict:
    """The run's open questions once a cell is corrected: answered ones leave, a bad answer is asked again.

    before/after: what the row's own check says with the old value and with the new one.
    """
    def answered(f: dict) -> bool:
        if f["row"] == row and (f["column"] == column or f["reason"] in engine.ROW_FLAGS):
            return True
        if f["reason"] == "missing_tax" and f["row"] in taxed_rows:
            return True
        return everywhere and f["column"] == column and f.get("value") == old

    kept, gone = [], []
    for f in stats.get("flags", []):
        (gone if answered(f) else kept).append(f)
    now = [{**f, "row": row} for f in after if f["reason"] in engine.ROW_FLAGS or f["column"] == column]
    flags = now + kept
    if stats.get("flag_count", 0) <= len(stats.get("flags", [])):
        count = Counter(f["reason"] for f in flags)
    else:  # the list was cut: only the difference this row makes is known
        count = Counter({i["key"]: i["count"] for i in stats.get("issues", []) if i["kind"] == "flag"})
        count.subtract(f["reason"] for f in before if f["reason"] in engine.ROW_FLAGS)
        count.subtract(f["reason"] for f in gone if f["reason"] not in engine.ROW_FLAGS)
        count.update(f["reason"] for f in now)
    shown = defaultdict(list)
    for f in flags:
        shown[f["reason"]].append(f)
    cards = {i["key"]: i for i in stats.get("issues", []) if i["kind"] == "flag"}
    issues = [i for i in stats.get("issues", []) if i["kind"] != "flag"]
    for reason, n in count.items():
        if n > 0:
            card = engine.flag_issue(reason, n, shown[reason])
            issues.append(card if shown[reason] else {**cards[reason], "count": n})
    out = {**stats, "flags": flags[:500], "flag_count": max(sum(n for n in count.values() if n > 0), 0),
           "issues": engine.by_weight(issues)}
    if "blocking_all" in stats:
        held = [x for x in stats["blocking_all"]
                if not (x[0] == row and (x[1] == column or x[2] in engine.ROW_FLAGS))]
        held += [[row, f["column"], f["reason"]] for f in now if _blocks(f, field_of)]
        out["blocking_all"], out["blocking_flag_count"] = held, len(held)
        out["blocking_flags"] = [f for f in flags if _blocks(f, field_of)][:500]
    return out


@router.post("/runs/{run_id}/edit")
async def edit_cell(run_id: str, e: EditIn, ctx: Ctx = Depends(require("clean_data"))):
    r = await db.fetchrow("""select r.upload_id, r.imported_at, r.reverted_at, r.stats->>'entity' entity, r.stats->>'sector' sector,
                                    u.columns, u.mapping
                             from cleaning_runs r join uploads u on u.id=r.upload_id where r.id=$1 and r.org_id=$2""", run_id, ctx.org_id)
    if not r:
        raise HTTPException(404)
    if r["imported_at"] and not r["reverted_at"]:
        raise HTTPException(409, _IMPORTED)
    d = await db.fetchrow("select raw_rows from upload_data where upload_id=$1", r["upload_id"])
    if e.column not in r["columns"] or not 0 <= e.row < len(d["raw_rows"]):
        raise HTTPException(404, "No such cell")
    ci = r["columns"].index(e.column)
    old = d["raw_rows"][e.row][ci]
    old = "" if old is None else str(old)
    fields = {h: ((r["mapping"] or {}).get(h) or {}).get("field") for h in r["columns"]}
    known = await load_context(ctx.org_id)

    async def row_flags():
        """What the row's own check says, as it would be imported now."""
        cells = ["" if v is None else str(v) for v in d["raw_rows"][e.row]]
        for ch in await db.fetch("""select column_name, new_value from cleaning_changes where run_id=$1 and row_index=$2
                                    and column_name<>'*' and status<>'rejected'""", run_id, e.row):
            cells[r["columns"].index(ch["column_name"])] = ch["new_value"] or ""
        return engine.run(r["columns"], [cells], fields, known, entity=r["entity"], sector=r["sector"])["flags"]

    before = await row_flags()
    await db.execute("delete from cleaning_changes where run_id=$1 and row_index=$2 and column_name=$3", run_id, e.row, e.column)
    await db.execute("""insert into cleaning_changes(org_id,run_id,row_index,column_name,old_value,new_value,rule,category,confidence,status)
                        values($1,$2,$3,$4,$5,$6,'memory','memory',1,'approved')""", ctx.org_id, run_id, e.row, e.column, old, e.value)
    learned, also = False, 0
    field = fields[e.column]
    kind = kind_of(field)
    # Only a name has other spellings. A corrected amount, date or receipt number is about
    # that one cell: carried to every equal value, it rewrote sales nobody had looked at.
    if e.remember and kind in engine.CATEGORICAL and old:
        await db.execute("""insert into cleaning_rules(org_id,column_kind,match_value,replace_value,created_by) values($1,$2,$3,$4,$5)
                            on conflict (org_id,column_kind,match_value) do update set replace_value=excluded.replace_value""", ctx.org_id, kind, old, e.value, ctx.user.id)
        learned = True
        also = _rowcount(await db.execute("""update cleaning_changes set new_value=$3, rule='memory', status='approved'
                                             where run_id=$1 and column_name=$2 and old_value=$4 and row_index<>$5""",
                                          run_id, e.column, e.value, old, e.row))
        if kind in _SAME_EVERYWHERE:
            also += _rowcount(await db.execute(
                """insert into cleaning_changes(org_id,run_id,row_index,column_name,old_value,new_value,rule,category,confidence,status)
                   select $1,$2,(t.ord-1)::int,$3,$4,$5,'memory','memory',1,'approved'
                   from upload_data d, jsonb_array_elements(d.raw_rows) with ordinality t(e, ord)
                   where d.upload_id=$6 and t.e->>$7::int = $4
                     and not exists (select 1 from cleaning_changes c where c.run_id=$2 and c.column_name=$3 and c.row_index=t.ord-1)""",
                ctx.org_id, run_id, e.column, old, e.value, r["upload_id"], ci))
    after = await row_flags()
    taxed_rows: set[int] = set()
    inv = next((i for i, h in enumerate(r["columns"]) if fields[h] == "invoice_number"), None)
    if field == "tax" and e.value.strip() and inv is not None:
        number = d["raw_rows"][e.row][inv]
        taxed_rows = {i for i, x in enumerate(d["raw_rows"]) if number and x[inv] == number}
    async with db.transaction() as c:  # two quick corrections must not undo each other's count
        stats = await c.fetchval("select stats from cleaning_runs where id=$1 for update", run_id)
        if stats:
            await c.execute("update cleaning_runs set stats=$2 where id=$1", run_id, _after_edit(
                stats, e.row, e.column, old, before, after, fields.get, learned and kind in _SAME_EVERYWHERE, taxed_rows))
    return {"ok": True, "learned": learned, "also": also}


def _materialize(headers, raw, changes):
    """The rows as they will be imported: only what this run is allowed to write.

    A change that joins records, drops a row, or restates an amount (cleaning/safety.py:
    REVIEW_REQUIRED) is written only where the user approved that change or its group.
    Clicking "Apply & import" is not a yes to every merge Idrak guessed.
    """
    rows = [["" if v is None else str(v) for v in r] for r in raw]
    removed = set()
    # A line's amounts move to dinars together or stay as written: one unanswered
    # amount holds the whole line (cleaning/safety.py: consistent).
    for c in safety.consistent(list(changes)):
        if not safety.applies(c["rule"], c["status"]):
            continue
        if c["column_name"] == "*":
            removed.add(c["row_index"])
            continue
        ci = headers.index(c["column_name"])
        rows[c["row_index"]][ci] = c["new_value"] or ""
    return [r for i, r in enumerate(rows) if i not in removed]


@lru_cache(maxsize=200_000)
def _num(v, default=None):
    try:
        return float(v)
    except (TypeError, ValueError):
        return default


def _rowcount(res) -> int:
    """صيغة asyncpg لنتيجة execute: "DELETE 12" → 12."""
    try:
        return int(str(res).split()[-1])
    except (ValueError, IndexError):
        return 0


@lru_cache(maxsize=200_000)
def _money(v) -> Decimal | None:
    # Decimal(str(v)) من أغلى العمليات بالحلقة، والقيم نفسها تتكرر بكل سطر.
    try:
        return Decimal(str(v)).quantize(Decimal("0.001"), rounding=ROUND_HALF_UP)
    except (InvalidOperation, TypeError, ValueError):
        return None


# What keeps a sales row out of the import. A missing or mismatched line total, an
# unreadable cost or tax, or an unknown payment method don't: the import computes the
# line from quantity x price, takes a product's cost from its other rows and records
# the payment as "other". Each of those used to drop the whole invoice (408 rows of
# one restaurant file).
_BLOCKING = {"invalid_date", "missing_required", "future_date"}
_ESSENTIAL_NUMBERS = {"quantity", "unit_price"}
_PAYMENTS = ("cash", "card", "cliq", "wallet", "online")
# Kept with the run for undo/delete, left out of summaries shown or audited.
_PRIVATE_STATS = ("old_costs", "old_prices", "purchase_ids", "old_stock", "old_reorder", "old_batches",
                  "batches_written", "aliases_added")


async def _undo_staff_and_categories(c, org_id: str, run) -> dict[str, int]:
    """Take back the staff and categories this import created and nothing uses.

    By id, never by name: a till may since have added a cashier of the same name, and
    that person is not this file's to remove. An import from before the ids were kept
    is matched on the moment it ran (its rows carry the transaction's own time); its
    categories carry no time, so they stay.
    """
    st = run["stats"] or {}
    unused = "not exists (select 1 from sales s where s.employee_id=e.id)"
    if "employee_ids_created" in st:
        staff = await c.execute(f"delete from employees e where e.org_id=$1 and e.id = any($2::uuid[]) and {unused}",
                                org_id, st["employee_ids_created"])
    else:
        staff = await c.execute(f"""delete from employees e using cleaning_runs r
                                    where r.id=$2 and r.org_id=$1 and e.org_id=$1 and e.created_at = r.imported_at
                                      and e.full_name = any($3::text[]) and {unused}""",
                                org_id, run["id"], [n for n in st.get("employees_created") or [] if n])
    cats = await c.execute("""delete from categories cc where cc.org_id=$1 and cc.id = any($2::uuid[])
                                and not exists (select 1 from products p where p.category_id=cc.id)
                                and not exists (select 1 from categories sub where sub.parent_id=cc.id)""",
                           org_id, st.get("category_ids_created") or [])
    return {"employees_removed": _rowcount(staff), "categories_removed": _rowcount(cats)}


async def _remove_imported_purchases(c, org_id: str, run_stats: dict) -> int:
    """Delete a run's purchases and the suppliers it created that nothing uses any more.

    Purchases have no upload_id, so their ids are kept with the run (stats).
    """
    ids = [i for i in (run_stats.get("purchase_ids") or []) if i]
    n = _rowcount(await c.execute("delete from purchases where org_id=$1 and id = any($2::uuid[])", org_id, ids)) if ids else 0
    made = [s for s in (run_stats.get("suppliers_created") or []) if s]
    if made:
        await c.execute("""delete from suppliers s where s.org_id=$1 and s.name = any($2::text[])
                             and not exists (select 1 from purchases p where p.supplier_id=s.id)
                             and not exists (select 1 from products pr where pr.supplier_id=s.id)""", org_id, made)
    return n


def _blocks(flag: dict, field_of) -> bool:
    """Does this cleaning flag keep its row out of a sales import? field_of: column -> field."""
    reason, field = flag.get("reason"), field_of(flag.get("column"))
    if reason == "future_date":
        return field != "expiry_date"  # an expiry date is ahead of today by nature
    if reason in _BLOCKING:
        return True
    # An amount that looks like fils (and wasn't converted) would enter revenue a thousand times too big.
    if reason == "possible_fils":
        return field in {"unit_price", "total"}
    return reason == "invalid_number" and field in _ESSENTIAL_NUMBERS


class SkippedRow(Exception):
    """تُرفع داخليّاً لتخطّي صفّ واحد أثناء الاستيراد مع الاحتفاظ بالسبب.

    ترفع HTTPException كانت توقف الملف كاملاً عند أول غلط. SkippedRow
    تُلتقط في حلقة الصفوف، تُسجَّل، ويكمل الاستيراد.
    """

    def __init__(self, reason: str, reason_ar: str, row_index: int | None = None):
        self.reason = reason
        self.reason_ar = reason_ar
        self.row_index = row_index
        super().__init__(reason)


@router.post("/runs/{run_id}/apply")
async def apply_run(run_id: str, ctx: Ctx = Depends(require("clean_data"))):
    # to_jsonb(u) ->> reads the column if the table has it and gives null if it does
    # not, so this one statement works before and after migration 017.
    run = await db.fetchrow("""select r.*, u.columns, u.mapping, u.entity, u.file_name, u.batch_id,
                                      to_jsonb(u) ->> 'content_hash' as content_hash
                               from cleaning_runs r join uploads u on u.id=r.upload_id
                               where r.id=$1 and r.org_id=$2""", run_id, ctx.org_id)
    if not run:
        raise HTTPException(404)
    if run["imported_at"] and not run["reverted_at"]:
        raise HTTPException(409, _IMPORTED)
    # نفس حارس clean: تشغيلات قديمة (قبل هذا الحارس) أو ربط تغيّر بعد التنظيف.
    if entity_state(run["columns"] or [], run["mapping"])["blocked"]:
        raise HTTPException(409, _BLOCKED)
    # العقد: عمود مالي أو تاريخ تعذّرت قراءة أكثر من 30% من قيمه بعد التنظيف = ربط خاطئ غالباً.
    # نوقف الاستيراد ونرجّع المستخدم لخطوة الربط بدل ما نملأ الداشبورد أصفاراً.
    bad = ((run["stats"] or {}).get("contract") or {}).get("violations") or []
    if bad:
        names = "، ".join(v["column"] for v in bad)
        raise HTTPException(409, {
            "code": "ingestion_contract",
            "en": f"Import stopped: most values in {', '.join(v['column'] for v in bad)} couldn't be read after cleaning. "
                  "Check the column mapping in step 1, then clean again.",
            "ar": f"توقّف الاستيراد: أغلب قيم ({names}) ما انقرت بعد التنظيف. راجع ربط الأعمدة بالخطوة الأولى وبعدين نظّف من جديد.",
            "violations": bad})
    cleaned_as = (run["stats"] or {}).get("entity")
    if cleaned_as and cleaned_as != run["entity"]:
        raise HTTPException(409, {"en": "The file type changed after this file was cleaned. Clean it again before importing.",
                                  "ar": "نوع الملف تغيّر بعد التنظيف. نظّفه مرة ثانية قبل الاستيراد."})
    d = await db.fetchrow("select raw_rows from upload_data where upload_id=$1", run["upload_id"])
    changes = await db.fetch("select * from cleaning_changes where run_id=$1", run_id)
    # An amount that looks like fils is a question, and importing is not an answer to it:
    # left open, 8950 went in as JD 8,950 and one test day of JD 676 showed JD 35,760.
    # Converting them unasked would be a guess too, so the import waits for a yes or a no.
    unanswered = sum(1 for ch in changes if ch["rule"] in safety.ALL_OR_NOTHING and ch["status"] == "proposed")
    if unanswered:
        raise HTTPException(409, {
            "code": "amounts_unanswered",
            "en": f"Amounts that look like fils: {unanswered}. On the fix \"Amounts written in fils\", "
                  "press ✓ to convert them to dinars or ✕ to keep them as written. Then import.",
            "ar": f"مبالغ شكلها بالفلس: {unanswered}. عند \"مبالغ مكتوبة بالفلس\" "
                  "اضغط ✓ لتحويلها لدينار أو ✕ لتبقى متل ما هي، وبعدين استورد.",
            "count": unanswered})
    headers = run["columns"]
    rows = _materialize(headers, d["raw_rows"], changes)
    # The score shown until now was the engine's estimate, from before any answer was given.
    # This one is of the rows being imported, so an approved duplicate counts as gone.
    fields_of = {h: ((run["mapping"] or {}).get(h) or {}).get("field") for h in headers}
    pay = {i for i, h in enumerate(headers) if fields_of[h] == "payment_method"}
    score_after = engine.score(headers, [[PAYMENT_LOOKUP.get(match_key(v), v) if i in pay else v for i, v in enumerate(r)] for r in rows],
                               fields_of, run["entity"], dt.date.today(), cleaned=True)
    # Merges and row drops nobody approved: not written, and said so in the result
    # instead of passing silently as "cleaned".
    held_back: dict[str, int] = defaultdict(int)
    for ch in changes:
        if ch["status"] == "proposed" and safety.tier(ch["rule"]) == safety.REVIEW_REQUIRED:
            held_back[ch["rule"]] += 1
    # _materialize تحذف الصفوف المعلَّمة بالحذف، فترقيم rows ما يطابق
    # ترقيم الملف الأصلي. نحتاج الخريطة لأن أعلام المشاكل المالية
    # مسجّلة بترقيم الملف الأصلي.
    _removed_idx = {c["row_index"] for c in changes
                    if c["column_name"] == "*" and safety.applies(c["rule"], c["status"])}
    row_map = [i for i in range(len(d["raw_rows"])) if i not in _removed_idx]
    # الصفوف اللي فيها مشكلة مالية (تاريخ مستقبلي، إجمالي ناقص، إجمالي
    # ما يطابق الكمية×السعر...) كانت توقف الملف كامل بـ 422 ولا في طريقة
    # لإكمالها من الواجهة — الشاشة تعرض "فشل الاستيراد" وبس.
    # الحين: الصفوف المتأثرة تُتخطّى وتظهر بقائمة الصفوف المتخطّاة مع
    # السبب، وباقي الملف ينستورد. لو كانت كلها فيها مشاكل، النتيجة
    # imported=0 مع القائمة كاملة — أوضح من رسالة خطأ بلا مخرج.
    blocked_reasons: dict[int, tuple[str, str]] = {}
    if run["entity"] == "sales":
        approved_cells = {(c["row_index"], c["column_name"]) for c in changes
                          if c["status"] == "approved" and c["new_value"] not in (None, "")}
        reason_labels = {
            "missing_total": ("Line total is missing", "إجمالي السطر ناقص"),
            "total_mismatch": ("Line total does not match quantity × unit price",
                               "إجمالي السطر لا يطابق الكمية × سعر الوحدة"),
            "invalid_date": ("Date can't be read", "تاريخ غير مفهوم"),
            "invalid_number": ("Number can't be read", "رقم غير مفهوم"),
            "unknown_payment": ("Unknown payment method", "طريقة دفع غير معروفة"),
            "unknown_product": ("Product not in your catalog", "صنف غير موجود بقائمتك"),
            "missing_required": ("A required value is missing", "قيمة أساسية ناقصة"),
            "future_date": ("Date is in the future", "تاريخ بالمستقبل"),
            "possible_fils": ("Amount looks like fils — fix it or confirm the value", "المبلغ شكله بالفلس — صحّحه أو أكّد القيمة"),
        }
        def field_of(col):
            return ((run["mapping"] or {}).get(col) or {}).get("field")

        stats0 = run["stats"] or {}
        if "blocking_all" in stats0:
            every = [{"row": r_, "column": c_, "reason": why} for r_, c_, why in stats0["blocking_all"]]
        else:  # runs cleaned before the full list was kept
            every = stats0.get("blocking_flags", [])
        for f in every:
            if (f.get("row"), f.get("column")) in approved_cells:
                continue
            if not _blocks(f, field_of):  # runs cleaned before these rules stored more flags
                continue
            entry = reason_labels.get(f.get("reason"), (f.get("reason"), f.get("reason")))
            blocked_reasons.setdefault(f.get("row"), entry)
    fmap = {(run["mapping"].get(h) or {}).get("field"): i for i, h in enumerate(headers) if (run["mapping"].get(h) or {}).get("field")}

    def g(r, f):
        i = fmap.get(f)
        return r[i].strip() if i is not None and i < len(r) and r[i] else None

    upload_id = run["upload_id"]
    entity = run["entity"]
    stats = {"sales": 0, "lines": 0, "customers": 0, "products_created": 0, "products_updated": 0,
             "products_no_cost": 0, "not_applied": dict(held_back)}
    # لو الملف ما فيه عمود تكلفة، لا نرمي الصفوف: ننشئ الصنف بتكلفة 0
    # ونعدّها، وننبّه إن الربح ما بينحسب إلا بعد ما تُدخل التكاليف.
    has_product_col = "product" in fmap

    def item_name(r):
        # A file of sales by category has no item column: the category is the item.
        return g(r, "product") if has_product_col else g(r, "category")

    def row_cost(r):
        """A unit's cost: the cost column, else worked out from the line's profit."""
        cost = _num(g(r, "cost"))
        if cost is not None or "profit" not in fmap:
            return cost
        q, profit = _num(g(r, "quantity")), _num(g(r, "profit"))
        if not q or q <= 0 or profit is None:
            return None
        p, t = _num(g(r, "unit_price")), _num(g(r, "total"))
        line = t if t is not None else (p * q if p is not None else None)
        if line is None or line - profit < 0:
            return None
        return (line - profit) / q

    # A product's cost from all its rows in this file. A new product whose row had
    # no cost ("غير محدد") dropped that row, though its other rows had one.
    file_costs: dict[str, Decimal] = {}
    if "cost" in fmap or "profit" in fmap:
        by_name: dict[str, list[Decimal]] = defaultdict(list)
        for r in rows:
            nm, cv = item_name(r), _money(row_cost(r))
            if nm and cv is not None and cv >= 0:
                by_name[match_key(nm)].append(cv)
        file_costs = {k: sorted(v)[len(v) // 2] for k, v in by_name.items()}
    # الفروع اللي أنشأها الاستيراد تلقائياً (اسم الفرع ظهر بالملف وما كان موجود).
    branches_created: list[str] = []
    branch_ids: list[str] = []
    # المرتجعات (كمية سالبة) لا تُستورد: قيمتها سالبة وتقلب الإيراد والربح،
    # والمحل يحتاج يشوفها بحسابه على حدة. نعدّها ونبلّغ عنها بصراحة.
    returns = {"lines": 0, "invoices": 0, "value": Decimal("0")}
    taxed = {"receipts": 0, "value": Decimal("0"), "unread": 0, "unread_sample": [],
             "missing": 0, "missing_sample": []}
    # الصفوف المتخطّاة: لا نرفض الملف، نجمعها ونعرضها للمستخدم.
    skipped: list[dict] = []

    def _skip(row_index: int | None, row_data, reason: str, reason_ar: str):
        snapshot = {}
        if row_data is not None:
            for h in headers:
                try:
                    val = row_data[headers.index(h)] if headers.index(h) < len(row_data) else ""
                    if val:
                        snapshot[h] = str(val)[:120]
                except (ValueError, IndexError):
                    continue
        skipped.append({"row": row_index, "reason": reason, "reason_ar": reason_ar, "data": snapshot})
    async with db.transaction() as c:
        # One import per run at a time. The "already imported" check above reads the run before
        # this transaction, so two requests (a second click, a retry after a timeout) both passed
        # it and both wrote the file: a slow import on a big file made ten of them. The row lock
        # is taken first, before any work, and the state is read again under it.
        try:
            locked = await c.fetchrow("select imported_at, reverted_at from cleaning_runs where id=$1 and org_id=$2 for update nowait",
                                      run_id, ctx.org_id)
        except asyncpg.exceptions.LockNotAvailableError:
            raise HTTPException(409, {"code": "import_running",
                                      "en": "This file is already being imported. Wait for it to finish, then refresh the page.",
                                      "ar": "هالملف عم ينستورد هلأ. استنى لحد ما يخلص وبعدين حدّث الصفحة."}) from None
        if locked and locked["imported_at"] and not locked["reverted_at"]:
            raise HTTPException(409, _IMPORTED)
        # The same file a second time, whatever it is called now (routers/data.py:
        # content_hash). The advisory lock is per organization and per content, so two
        # clicks or two tabs cannot both pass this check and both write the file; and
        # because it is taken inside the transaction, the twin it looks for is either
        # committed or not there at all.
        if run.get("content_hash"):
            await c.execute("select pg_advisory_xact_lock(hashtextextended($1, 0))",
                            f"{ctx.org_id}:{run['content_hash']}")
            # The column itself here, so the partial index on (org_id, content_hash) is
            # used; a run only carries a hash once the migration has added it.
            twin = await c.fetchrow("""select u.file_name, r.imported_at
                                       from cleaning_runs r join uploads u on u.id=r.upload_id
                                       where r.org_id=$1 and u.content_hash = $2 and u.id <> $3
                                         and r.imported_at is not null and r.reverted_at is null
                                       order by r.imported_at limit 1""",
                                    ctx.org_id, run.get("content_hash"), run["upload_id"])
            if twin:
                when = twin["imported_at"].date().isoformat()
                sales = run["entity"] == "sales"
                raise HTTPException(409, {
                    "code": "duplicate_file",
                    "en": f"This file holds exactly the same rows as \"{twin['file_name']}\", imported on {when}. "
                          + ("Importing it again would double those sales. " if sales else "Everything in it is already in. ")
                          + "Undo that import first, or upload the new rows only.",
                    "ar": f"هذا الملف نفس صفوف \"{_whole(twin['file_name'])}\" اللي انستورد بتاريخ {_whole(when)}. "
                          + ("استيراده مرة تانية بيضاعف نفس المبيعات. " if sales else "كل اللي فيه انضاف من قبل. ")
                          + "تراجع عن الاستيراد الأول، أو ارفع الصفوف الجديدة بس.",
                    "file_name": twin["file_name"], "imported_at": when})
        # Keyed by place, so "فرع خلدا" in this file finds the existing "Khalda" branch
        # instead of creating a second one (cleaning/arabic.py: place_key).
        branches: dict[str, str] = {}
        for b in await c.fetch("select id,name,name_ar from branches where org_id=$1 order by created_at", ctx.org_id):
            for nm in (b["name"], b["name_ar"]):
                if nm:
                    branches.setdefault(place_key(nm), b["id"])
        emps = {match_key(e["full_name"]): e["id"] for e in await c.fetch("select id, full_name from employees where org_id=$1", ctx.org_id)}
        product_rows = [dict(p) for p in await c.fetch("select id,name,cost,price,barcode,sku,category_id from products where org_id=$1", ctx.org_id)]
        names: dict[str, list[dict]] = defaultdict(list)
        barcodes: dict[str, list[dict]] = defaultdict(list)
        skus: dict[str, list[dict]] = defaultdict(list)
        for product in product_rows:
            names[match_key(product["name"])].append(product)
            if product["barcode"] and _valid_barcode(product["barcode"]):
                barcodes[re.sub(r"\D", "", product["barcode"])].append(product)
            if _sku_key(product["sku"]):
                skus[_sku_key(product["sku"])].append(product)
        # Rows whose identity contradicts an existing item (two barcodes, two SKUs):
        # kept as separate items and reported, never merged on the name alone.
        identity_conflicts: list[dict] = []
        # phone -> (id, name). The name is kept so a file that puts another person
        # against a known number is not linked to them (routers/data.py: same_person).
        custs: dict[str, tuple] = {cu["phone"]: (cu["id"], cu["full_name"])
                                   for cu in await c.fetch("select id, phone, full_name from customers"
                                                           " where org_id=$1 and phone is not null", ctx.org_id)}
        customer_conflicts: list[dict] = []
        cats: dict[str, str] = {match_key(r["name"]): r["id"] for r in await c.fetch("select id,name from categories where org_id=$1", ctx.org_id)}
        alias_done: set[tuple[str, str]] = set()
        # Second names this import gave existing items; undo takes them off again.
        aliases_added: list[tuple] = []
        employees_created: list[str] = []
        categories_created: list[str] = []
        employee_ids: list[str] = []         # what undo takes back; the names above are for the reader
        category_ids: list[str] = []

        emp_branch_done: set[str] = set()

        async def employee_id(name: str, branch: str | None = None):
            """يرجّع معرّف الموظف، وينشئه لو ظهر بالملف وما كان مسجَّل.

            الكاشير اسمه جوّا كل فاتورة. لو ما كان مسجَّلاً، كان يضيع
            واسمه ما بينربط بأي مبيعات — صفحة الموظفين تبقى فاضية
            رغم إن الملف فيه أسماء. ننشئه بوظيفة "cashier" وبدون راتب،
            وصفحة الموظفين بتخلّي المالك يكمّل بياناته بعدين.
            """
            if not name:
                return None
            k = match_key(name)
            if k in emps:
                eid = emps[k]
                # موظف موجود بلا فرع: نربطه بأول فرع يظهر معه.
                if branch and eid not in emp_branch_done:
                    emp_branch_done.add(eid)
                    await c.execute(
                        "update employees set branch_id=$2 where id=$1 and branch_id is null",
                        eid, branch)
                return eid
            eid = await c.fetchval(
                "insert into employees(org_id,branch_id,full_name,full_name_ar,job_title)"
                " values($1,$2,$3,$3,'cashier') returning id",
                ctx.org_id, branch, name)
            emps[k] = eid
            emp_branch_done.add(eid)
            employees_created.append(name)
            employee_ids.append(str(eid))
            return eid

        async def category_id(name: str):
            """يرجّع معرّف الفئة، وينشئها لو ما كانت موجودة.

            عمود "الفئة" بملفات المبيعات كان يتجاهَل، فصفحة الأصناف
            تظهر كل شي بلا تصنيف و"أعلى فئة" بالداشبورد يبقى فاضي.
            """
            if not name:
                return None
            k = match_key(name)
            if k in cats:
                return cats[k]
            cid = await c.fetchval(
                "insert into categories(org_id,name,name_ar) values($1,$2,$2) returning id", ctx.org_id, name)
            cats[k] = cid
            categories_created.append(name)
            category_ids.append(str(cid))
            return cid

        async def branch_id(name: str):
            """يرجّع معرّف الفرع، وينشئه لو ظهر بالملف وما كان معرَّف.

            الرفض بـ "فرع غير معروف" كان يوقف الملف كامل. محل جديد ما
            عنده فروع مسجّلة بعد، أو فرع جديد فتح للتوّ — كلاهما وارد.
            الإنشاء هنا يحفظ الاسم كما ورد في الملف، والتنظيف يوحّد
            الأشكال المختلفة قبل الوصول لهنا.
            """
            k = place_key(name)
            if k in branches:
                return branches[k]
            bid = await c.fetchval(
                "insert into branches(org_id,name) values($1,$2) returning id", ctx.org_id, name)
            branch_ids.append(str(bid))
            branches[k] = bid
            branches_created.append(name)
            return bid

        suppliers: dict[str, str] = {}
        for s in await c.fetch("select id, name, name_ar from suppliers where org_id=$1 order by created_at", ctx.org_id):
            for nm in (s["name"], s["name_ar"]):
                if nm:
                    suppliers.setdefault(match_key(nm), s["id"])

        async def supplier_id(name: str):
            """The supplier's id, created when the file names a new one (purchases, a menu's default supplier).

            Imports never wrote suppliers, so the suppliers page stayed empty after a
            2,500-row purchases file.
            """
            k = match_key(name)
            if not k:
                return None
            if k not in suppliers:
                suppliers[k] = await c.fetchval("insert into suppliers(org_id,name) values($1,$2) returning id",
                                                ctx.org_id, name)
                stats.setdefault("suppliers_created", []).append(name)
            return suppliers[k]

        # A new product used to cost one round trip, and every alias another: 350 products and
        # their spellings made a 10,000-row file take minutes (each trip crosses to the database).
        # Sales and purchases only need the products to exist when their lines are copied in, so
        # for those the inserts are buffered and sent together (flush_products). A catalog import
        # writes stock against each product as it goes, so it keeps the immediate insert.
        defer_products = entity in ("sales", "purchases")
        pending_products: list[tuple] = []
        pending_aliases: list[tuple] = []
        pending_categories: list[tuple] = []

        async def flush_products():
            if pending_products:
                await c.copy_records_to_table("products", records=pending_products, columns=[
                    "id", "org_id", "name", "sku", "barcode", "price", "cost", "upload_id", "category_id"])
                pending_products.clear()
            if pending_categories:
                await c.executemany("update products set category_id=$2 where id=$1 and org_id=$3 and category_id is null",
                                    pending_categories)
                pending_categories.clear()
            if pending_aliases:
                await c.executemany("""insert into product_aliases(org_id,product_id,alias,source)
                                       select $1,$2,$3,'import' where not exists
                                       (select 1 from product_aliases where org_id=$1 and product_id=$2 and alias=$3)""",
                                    pending_aliases)
                pending_aliases.clear()

        async def insert_product(name, sku, barcode, price, cost, cid):
            if not defer_products:
                return await c.fetchval(
                    "insert into products(org_id,name,sku,barcode,price,cost,upload_id,category_id)"
                    " values($1,$2,$3,$4,$5,$6,$7,$8) returning id",
                    ctx.org_id, name, sku, barcode, price, cost, upload_id, cid)
            new_id = uuid.uuid4()
            pending_products.append((new_id, uuid.UUID(str(ctx.org_id)), name, sku, barcode, Decimal(str(price)),
                                     Decimal(str(cost)), uuid.UUID(str(upload_id)), cid))
            return new_id

        def _conflict(name, reason, **detail):
            if len(identity_conflicts) < 200:
                identity_conflicts.append({"product": str(name)[:120], "reason": reason, **detail})
            stats["identity_conflicts"] = stats.get("identity_conflicts", 0) + 1

        def find_product(name, barcode=None, sku=None):
            """The existing item this row is, or None when nothing says it is one.

            Identity comes from the file, in this order: barcode, item code, then the
            name. A name match is refused when the row's own barcode or code says it is
            a different item — the two stay apart until someone reviews the conflict,
            because joining them rewrites one item's sales, cost and stock as the
            other's. A code or barcode that resolves to more than one item resolves to
            none (it was already true of barcodes).
            """
            bkey = re.sub(r"\D", "", barcode) if barcode and _valid_barcode(barcode) else ""
            skey = _sku_key(sku)
            by_bar = barcodes.get(bkey, []) if bkey else []
            by_sku = skus.get(skey, []) if skey else []
            hit_bar = by_bar[0] if len(by_bar) == 1 else None
            hit_sku = by_sku[0] if len(by_sku) == 1 else None
            if hit_bar and hit_sku and hit_bar["id"] != hit_sku["id"]:
                _conflict(name, "barcode_and_sku_disagree", barcode=bkey, sku=skey)
                return None
            found = hit_bar or hit_sku
            if found is None and (by_bar or by_sku):
                # The key is in the catalogue twice: it identifies nothing on its own.
                _conflict(name, "ambiguous_identity", barcode=bkey, sku=skey)
                return None
            if found is None and not bkey and not skey:
                matches = names.get(match_key(name), [])
                found = matches[0] if len(matches) == 1 else None
            elif found is None:
                # A barcode or code the catalogue has never seen: a name match is not
                # enough to call it the same item, and the name may belong to an item
                # whose identity differs. Create it, keep both.
                matches = names.get(match_key(name), [])
                same = [p for p in matches
                        if (not bkey or not p["barcode"] or re.sub(r"\D", "", p["barcode"]) == bkey)
                        and (not skey or not _sku_key(p["sku"]) or _sku_key(p["sku"]) == skey)]
                if len(matches) == 1 and not same:
                    _conflict(name, "name_matches_another_identity", barcode=bkey, sku=skey)
                    return None
                found = same[0] if len(same) == 1 else None
            if found is not None:
                if bkey and found["barcode"] and re.sub(r"\D", "", found["barcode"]) != bkey:
                    _conflict(name, "barcode_differs", barcode=bkey, existing=re.sub(r"\D", "", found["barcode"]))
                    return None
                if skey and _sku_key(found["sku"]) and _sku_key(found["sku"]) != skey:
                    _conflict(name, "sku_differs", sku=skey, existing=_sku_key(found["sku"]))
                    return None
            return found

        async def product_id(name, price, cost=None, barcode=None, sku=None, category=None):
            k = match_key(name)
            existing = find_product(name, barcode, sku)
            if existing:
                # هذان التعديلان يُنفَّذان مرة واحدة لكل صنف، مش لكل سطر.
                pid_e = existing["id"]
                if k != match_key(existing["name"]) and (pid_e, name) not in alias_done:
                    alias_done.add((pid_e, name))
                    if defer_products:
                        pending_aliases.append((ctx.org_id, pid_e, name))
                    else:
                        await c.execute("""insert into product_aliases(org_id,product_id,alias,source)
                                           select $1,$2,$3,'import' where not exists
                                           (select 1 from product_aliases where org_id=$1 and product_id=$2 and alias=$3)""",
                                        ctx.org_id, pid_e, name)
                    aliases_added.append((str(pid_e), name))
                if category and not existing.get("category_id"):
                    cid = await category_id(category)
                    if cid:
                        if defer_products:
                            pending_categories.append((pid_e, cid, ctx.org_id))
                        else:
                            await c.execute(
                                "update products set category_id=$2 where id=$1 and org_id=$3 and category_id is null",
                                pid_e, cid, ctx.org_id)
                        existing["category_id"] = cid
                # التكلفة المكتوبة بالسطر هي كلفة البضاعة بهالبيعة بالذات.
                # تكلفة الصنف هي كلفة اليوم، ولمّا نرجّعها منعيد تسعير التاريخ
                # كله كل ما ملف مشتريات يحرّكها — فالسطر أولاً، والصنف احتياط.
                own = _money(cost) if cost is not None else None
                if own is None or own < 0:
                    if cost is not None:
                        stats["cost_unreadable"] = stats.get("cost_unreadable", 0) + 1
                    # The line itself has no cost, so the item's cost today stands in for
                    # it. That is an estimate, not this sale's historical cost: counted,
                    # so the summary can say how much of the margin rests on it.
                    stats["cost_estimated"] = stats.get("cost_estimated", 0) + 1
                    return pid_e, existing["cost"]
                return pid_e, own
            if cost is None:
                cost = file_costs.get(k)  # the same product's cost on its other rows
                if cost is not None:
                    stats["cost_estimated"] = stats.get("cost_estimated", 0) + 1
            if cost is None:
                # بلا تكلفة بالملف كله لهالصنف — ننشئه بتكلفة 0 ونكمل، والتنبيه
                # يطلع بالملخّص بدل ما نضيّع مبيعاته. (كان يتخطّى الصف لما يكون
                # بالملف عمود تكلفة، حتى لو القيمة بس ناقصة بهالسطر.)
                stored_barcode0 = re.sub(r"\D", "", barcode) if barcode and _valid_barcode(barcode) else None
                cid0 = await category_id(category) if category else None
                pid0 = await insert_product(name, sku, stored_barcode0, price or 0, 0, cid0)
                product = {"id": pid0, "name": name, "cost": 0, "price": price,
                           "barcode": stored_barcode0, "sku": sku, "category_id": cid0}
                names[k].append(product)
                if stored_barcode0:
                    barcodes[stored_barcode0].append(product)
                if _sku_key(sku):
                    skus[_sku_key(sku)].append(product)
                stats["products_created"] += 1
                stats["products_no_cost"] += 1
                return pid0, 0
            cost = _money(cost)
            if cost is None or cost < 0:
                raise SkippedRow(
                    f"Invalid cost for new product: {name}",
                    f"تكلفة غير صالحة لصنف جديد: {_whole(name)}",
                )
            stored_barcode = re.sub(r"\D", "", barcode) if barcode and _valid_barcode(barcode) else None
            cid = await category_id(category) if category else None
            pid = await insert_product(name, sku, stored_barcode, price or 0, cost, cid)
            product = {"id": pid, "name": name, "cost": cost, "price": price, "barcode": stored_barcode, "sku": sku, "category_id": cid}
            names[k].append(product)
            if stored_barcode:
                barcodes[stored_barcode].append(product)
            if _sku_key(sku):
                skus[_sku_key(sku)].append(product)
            stats["products_created"] += 1
            return pid, cost

        if entity == "sales":
            sale_recs, item_recs = [], []
            tax_docs: list[tuple[int, receipt_tax.Receipt]] = []  # (place in sale_recs, its tax as written)
            tax_gaps: dict[str, list[str]] = {"blank": [], "garbled": []}

            def note_tax(goods: Decimal, lines: list[receipt_tax.Line], shared: bool, invoice: str) -> None:
                """Keep the tax of the receipt about to be added to sale_recs, or say that none can be read."""
                hole = receipt_tax.gap(lines)
                if hole:
                    tax_gaps[hole].append(invoice)
                elif receipt_tax.has_tax(lines):
                    tax_docs.append((len(sale_recs), receipt_tax.Receipt(goods, lines, shared)))

            # Sector columns (size, colour, batch, order type...) kept with the line / the invoice.
            attr_recs: list[tuple] = []  # (kind, id, attributes as json)

            def _line_recs(sale_id, lines_):
                out = []
                for pid_, q_, p_, cost_, lt_, d_, la_ in lines_:
                    iid = uuid.uuid4()
                    out.append((iid, uuid.UUID(str(ctx.org_id)), sale_id, pid_, q_, p_, cost_, d_, lt_))
                    if la_:
                        attr_recs.append(("item", iid, json.dumps(la_, ensure_ascii=False)))
                return out

            new_custs: dict[uuid.UUID, list] = {}  # id -> [name, phone, first sale date]
            groups = defaultdict(list)
            for ri, r in enumerate(rows):
                invoice = g(r, "invoice_number")
                if not invoice:
                    _skip(ri, r, "Row has no invoice number",
                          "الصفّ بدون رقم فاتورة")
                    continue
                key = (invoice, (g(r, "date") or "")[:10], match_key(g(r, "branch") or ""))
                groups[key].append((ri, r))
            # Invoices this organization already has. Two files that overlap for a few
            # days are normal (a monthly export after a weekly one): the days already
            # imported are skipped with a reason instead of being written twice. The
            # same number on another day, at another branch or from another source is
            # another invoice and still imports — the number alone proves nothing.
            already: set[tuple] = set()
            if groups:
                for row in await c.fetch(
                        "select invoice_number, (sold_at at time zone interval '3 hours')::date d, branch_id"
                        " from sales where org_id=$1 and invoice_number = any($2::text[])",
                        ctx.org_id, sorted({k[0] for k in groups})):
                    already.add((row["invoice_number"], row["d"], row["branch_id"]))
            for _, lines in groups.items():
                ri0, r0 = lines[0]
                # لو أي سطر بالفاتورة عليه علم مالي (تاريخ مستقبلي/إجمالي
                # ناقص...) نتخطّى الفاتورة كاملة مع السبب، بدل ما توقف
                # الملف. فاتورة نصفها مشكوك فيه ما بتنستورد نصّها.
                held = [(row_map[ri] if ri < len(row_map) else ri, r) for ri, r in lines]
                wrong = [row for row, _r in held if row in blocked_reasons]
                if wrong:
                    # The whole receipt waits, so every row of it is listed: the ones to fix
                    # first, then the good ones that have to come back with them. Naming only
                    # the receipt's first row sent people to a row with nothing wrong in it,
                    # and re-uploading "just the fixed rows" lost the rest of the receipt.
                    for row, r in sorted(held, key=lambda x: x[0] not in blocked_reasons):
                        why = blocked_reasons.get(row) or (
                            f"Nothing wrong here: it waits with row {wrong[0] + 1} of the same receipt",
                            f"ما فيه غلط، بس ناطر مع الصف {wrong[0] + 1} من نفس الفاتورة")
                        _skip(row, r, why[0], why[1])
                    continue
                try:
                    inv = g(r0, "invoice_number")
                    ds = g(r0, "date")
                    if not ds:
                        raise SkippedRow(f"Invoice {inv} has no date",
                                         f"الفاتورة {inv} بدون تاريخ", ri0)
                    try:
                        sold = dt.datetime.fromisoformat(ds)
                    except ValueError as exc:
                        raise SkippedRow(f"Invoice {inv} has an invalid date: {ds}",
                                         f"الفاتورة {inv} فيها تاريخ غير صالح: {ds}", ri0) from exc
                    sold = sold.replace(tzinfo=dt.timezone(dt.timedelta(hours=3)))
                    # عمود وقت منفصل (Night/Afternoon/14:30) يُدمج مع التاريخ،
                    # وإلا ضاع وقت البيع وما بنقدر نحكي عن أوقات الذروة.
                    tm = g(r0, "sale_time")
                    if tm and ":" in tm:
                        try:
                            hh, mm = (int(x) for x in tm.split(":")[:2])
                            if 0 <= hh <= 23 and 0 <= mm <= 59:
                                sold = sold.replace(hour=hh, minute=mm)
                        except (ValueError, TypeError):
                            pass
                    branch_name = g(r0, "branch")
                    br = await branch_id(branch_name) if branch_name else None
                    if (inv, sold.date(), br) in already:
                        stats["already_imported"] = stats.get("already_imported", 0) + 1
                        raise SkippedRow(f"Invoice {inv} of {sold.date().isoformat()} is already in your data",
                                         f"الفاتورة {_whole(inv)} بتاريخ {_whole(sold.date().isoformat())} موجودة أصلاً ببياناتك", ri0)
                    emp = await employee_id(g(r0, "cashier"), br)
                    # The sale's customer, by phone. A phone not seen before is a new
                    # customer: sales used to link only to customers that already existed,
                    # so a sales file alone showed "0 known customers".
                    sale_attrs = {k: g(r0, k) for k in SALE_ATTRS if g(r0, k)}
                    phone = g(r0, "phone")
                    cust_name = g(r0, "customer_name")
                    known = custs.get(phone) if phone else None
                    cust = None
                    if known is not None:
                        if same_person(known[1], cust_name, phone):
                            cust = known[0]
                        else:
                            # One number, two names: a second customer rather than this
                            # sale hanging on the wrong person's history.
                            cust = uuid.uuid4()
                            new_custs[cust] = [cust_name or phone, phone, sold.date()]
                            if len(customer_conflicts) < 200:
                                customer_conflicts.append({"phone": phone, "existing": known[1], "file": cust_name})
                            stats["customer_conflicts"] = stats.get("customer_conflicts", 0) + 1
                    elif phone and cleaning_parsers.E164.match(phone):
                        cust = uuid.uuid4()
                        custs[phone] = (cust, cust_name or phone)
                        new_custs[cust] = [cust_name or phone, phone, sold.date()]
                    if cust in new_custs and sold.date() < new_custs[cust][2]:
                        new_custs[cust][2] = sold.date()
                    items, subtotal = [], Decimal("0")
                    ret_items, ret_total = [], Decimal("0")
                    tax_lines, ret_tax_lines = [], []
                    disc_lines, has_pct = Decimal("0"), False
                    for _ri, r in lines:
                        name = item_name(r)
                        q = _num(g(r, "quantity"))
                        p = _num(g(r, "unit_price"))
                        t = _num(g(r, "total"))
                        cost = row_cost(r)
                        if name and q is not None and -200 <= q < 0:
                            # A negative quantity is a return. It used to be dropped (and its
                            # value read from the raw total, fils and all: "183,155 JD").
                            # Now it's kept as a "returned" sale, valued at |quantity| x price.
                            rq = -q
                            rp = abs(p) if p is not None else (abs(t) / rq if t is not None else None)
                            rprice = _money(rp) if rp is not None else None
                            if rprice is None or rprice <= 0:
                                continue
                            rpid, rcost = await product_id(name, rprice, abs(cost) if cost is not None else None,
                                                          g(r, "barcode"), g(r, "sku"), g(r, "category"))
                            rlt = (Decimal(str(rq)) * rprice).quantize(Decimal("0.001"), rounding=ROUND_HALF_UP)
                            ret_items.append((rpid, Decimal(str(rq)), rprice, rcost, rlt, Decimal("0"),
                                              {k: g(r, k) for k in LINE_ATTRS if g(r, k)}))
                            ret_total += rlt
                            ret_tax_lines.append(receipt_tax.Line(rlt, g(r, "tax"), _money(g(r, "total"))))
                            continue
                        if not name or q is None or q <= 0 or q > 200:
                            if name and q:
                                # Left out of the receipt's total, so it's said out loud.
                                _skip(row_map[_ri] if _ri < len(row_map) else _ri, r,
                                      f"Quantity {q:g} is outside what Idrak reads on one row (200 at most)",
                                      f"الكمية {q:g} برّا الحد اللي بيقرأه إدراك بالصف الواحد (200 بالكثير)")
                            continue
                        if p is None and t is not None:
                            p = t / q
                        if p is None:
                            continue
                        price = _money(p)
                        if price is None:
                            raise SkippedRow(f"Invoice {inv}: invalid unit price {p}",
                                             f"الفاتورة {inv}: سعر وحدة غير صالح {p}", ri0)
                        pid, cost = await product_id(name, price, cost, g(r, "barcode"), g(r, "sku"), g(r, "category"))
                        lt = (Decimal(str(q)) * price).quantize(Decimal("0.001"), rounding=ROUND_HALF_UP)
                        # الخصم بالملفات قد يكون نسبة ("30%") أو مبلغاً (0.500).
                        d_raw = g(r, "discount")
                        d_amt = Decimal("0")
                        if d_raw:
                            if "%" in d_raw:
                                has_pct = True
                                try:
                                    pct = Decimal(re.sub(r"[^0-9.\-]", "", d_raw) or "0")
                                    d_amt = (lt * pct / Decimal("100")).quantize(Decimal("0.001"), rounding=ROUND_HALF_UP)
                                except (InvalidOperation, ValueError):
                                    d_amt = Decimal("0")
                            else:
                                d_amt = _money(d_raw) or Decimal("0")
                        disc_lines += d_amt
                        subtotal += lt
                        tax_lines.append(receipt_tax.Line(lt, g(r, "tax"), _money(g(r, "total"))))
                        items.append((pid, Decimal(str(q)), price, cost, lt, d_amt, {k: g(r, k) for k in LINE_ATTRS if g(r, k)}))
                    if not items and not ret_items:
                        continue
                    pm = g(r0, "payment_method")
                    if pm and pm not in _PAYMENTS:
                        # "Cash" or "كاش" with its spelling fix left unanswered is still cash.
                        pm = PAYMENT_LOOKUP.get(match_key(pm), pm)
                    if pm not in _PAYMENTS:
                        # A missing or unknown payment method is still a sale: it's
                        # kept as "other" (shown as "not recorded"), not dropped.
                        pm = "other"
                        stats["payment_other"] = stats.get("payment_other", 0) + 1
                    if ret_items:
                        rid = uuid.uuid4()
                        note_tax(ret_total, ret_tax_lines, bool(items), inv)
                        sale_recs.append((rid, uuid.UUID(str(ctx.org_id)), br, emp, cust, inv, sold, ret_total, Decimal("0"),
                                          Decimal("0"), ret_total, pm, "returned", upload_id))
                        item_recs.extend(_line_recs(rid, ret_items))
                        if sale_attrs:
                            attr_recs.append(("sale", rid, json.dumps(sale_attrs, ensure_ascii=False)))
                        returns["invoices"] += 1
                        returns["lines"] += len(ret_items)
                        returns["value"] += ret_total
                    if not items:
                        continue
                    sid = uuid.uuid4()
                    # لو الملف يحمل نسباً، مجموع خصومات البنود هو خصم الفاتورة.
                    discount = disc_lines if has_pct else (_money(g(r0, "discount") or 0) or Decimal("0"))
                    note_tax(subtotal - discount, tax_lines, bool(ret_items), inv)
                    sale_recs.append((sid, uuid.UUID(str(ctx.org_id)), br, emp, cust, inv, sold, subtotal, discount, Decimal("0"),
                                      subtotal - discount, pm, "completed", upload_id))
                    item_recs.extend(_line_recs(sid, items))
                    if sale_attrs:
                        attr_recs.append(("sale", sid, json.dumps(sale_attrs, ensure_ascii=False)))
                    stats["sales"] += 1
                    stats["lines"] += len(items)
                except SkippedRow as exc:
                    _skip(exc.row_index if exc.row_index is not None else ri0, r0, exc.reason, exc.reason_ar)
                    continue
            # The tax the file wrote, once every receipt has been read: whether prices hold
            # their tax is the file's habit, and a clear receipt settles an unclear one. Tax
            # inside the price stays inside the total; tax added at the till is added to it.
            # Net sales are total - tax either way (services/salesnet.py).
            for (at, _doc), found in zip(tax_docs, receipt_tax.read([doc for _at, doc in tax_docs])):
                rec = list(sale_recs[at])
                if found is None:
                    taxed["unread"] += 1
                    if len(taxed["unread_sample"]) < 20:
                        taxed["unread_sample"].append(rec[5])
                    continue
                tax, how = found
                rec[9] = tax
                if how == "added":
                    rec[10] += tax
                    if rec[12] == "returned":
                        returns["value"] += tax
                sale_recs[at] = tuple(rec)
                taxed["receipts"] += 1
                taxed["value"] += -tax if rec[12] == "returned" else tax
            # An empty tax cell means something only in a file that writes tax elsewhere.
            holes = tax_gaps["garbled"] + (tax_gaps["blank"] if tax_docs or tax_gaps["garbled"] else [])
            taxed["missing"], taxed["missing_sample"] = len(holes), holes[:20]
            await flush_products()
            if new_custs:
                # Before the sales that point at them. upload_id: deleting the file removes them too.
                await c.copy_records_to_table(
                    "customers", columns=["id", "org_id", "full_name", "phone", "first_seen", "upload_id"],
                    records=[(cid, uuid.UUID(str(ctx.org_id)), nm, ph, first, upload_id)
                             for cid, (nm, ph, first) in new_custs.items()])
                stats["customers"] += len(new_custs)
            if sale_recs:
                await c.copy_records_to_table("sales", records=sale_recs, columns=["id", "org_id", "branch_id", "employee_id", "customer_id", "invoice_number", "sold_at",
                                                                                   "subtotal", "discount", "tax", "total", "payment_method", "status", "upload_id"])
                await c.copy_records_to_table("sale_items", records=item_recs, columns=["id", "org_id", "sale_id", "product_id", "quantity", "unit_price", "unit_cost", "discount", "line_total"])
                if attr_recs:
                    # Through a temp table of text: COPY straight into jsonb depends on the connection's codecs.
                    await c.execute("create temp table _idrak_attrs(kind text, id uuid, attributes text) on commit drop")
                    await c.copy_records_to_table("_idrak_attrs", records=attr_recs, columns=["kind", "id", "attributes"])
                    await c.execute("update sale_items si set attributes = t.attributes::jsonb from _idrak_attrs t where t.kind='item' and si.id=t.id")
                    await c.execute("update sales s set attributes = t.attributes::jsonb from _idrak_attrs t where t.kind='sale' and s.id=t.id")
                    stats["attributes"] = {"lines": sum(1 for a in attr_recs if a[0] == "item"),
                                           "keys": sorted({k for a in attr_recs for k in json.loads(a[2])})}
        elif entity == "purchases":
            # Supplier invoices become purchases: the suppliers page, and cost
            # trends read them. They used to be read as a price list that only touched
            # item costs, so 2,500 purchase lines left the suppliers page empty.
            pur_recs, pitem_recs, purchase_ids, old_costs = [], [], [], []
            pgroups: dict[tuple, list] = defaultdict(list)
            for ri, r in enumerate(rows):
                if not g(r, "product"):
                    continue
                key = (g(r, "invoice_number") or "", (g(r, "date") or "")[:10],
                       match_key(g(r, "supplier") or ""), place_key(g(r, "branch")) if g(r, "branch") else "")
                pgroups[key].append((ri, r))
            tz = dt.timezone(dt.timedelta(hours=3))
            for (inv, day, _sk, _bk), lines in pgroups.items():
                ri0, r0 = lines[0]
                try:
                    ordered = dt.datetime.fromisoformat(day).replace(tzinfo=tz) if day else None
                except ValueError:
                    ordered = None
                if ordered is None:
                    for ri, r in lines:
                        _skip(row_map[ri] if ri < len(row_map) else ri, r, "Purchase has no valid date",
                              "الشراء بدون تاريخ صالح")
                    continue
                sup = await supplier_id(g(r0, "supplier")) if g(r0, "supplier") else None
                br = await branch_id(g(r0, "branch")) if g(r0, "branch") else None
                items, total = [], Decimal("0")
                for ri, r in lines:
                    orig = row_map[ri] if ri < len(row_map) else ri
                    q = _num(g(r, "quantity"))
                    if q is None or q <= 0:
                        _skip(orig, r, "Purchase line has no quantity", "سطر شراء بدون كمية")
                        continue
                    qd = Decimal(str(q))
                    piece = _money(g(r, "unit_price"))  # the price of one piece, when the file gives it
                    per = _money(g(r, "carton_price")) or piece or _money(g(r, "cost"))
                    lt = _money(g(r, "total"))
                    if lt is None or lt <= 0:
                        lt = (qd * per).quantize(Decimal("0.001"), rounding=ROUND_HALF_UP) if per else None
                    if lt is None or lt <= 0:
                        _skip(orig, r, "Purchase line has no price or total", "سطر شراء بدون سعر أو إجمالي")
                        continue
                    name = g(r, "product")
                    existing = find_product(name, g(r, "barcode"), g(r, "sku"))
                    if existing:
                        pid = existing["id"]
                        # A piece price updates the item's cost (as a price list does). A carton
                        # price doesn't: on one unit it made water "cost" 14.5 JD.
                        if piece and piece > 0 and abs(piece - Decimal(str(existing["cost"] or 0))) > Decimal("0.0005"):
                            old_costs.append((str(pid), float(existing["cost"] or 0), float(piece)))
                            await c.execute("update products set cost=$2 where id=$1", pid, piece)
                            existing["cost"] = piece
                            stats["products_updated"] += 1
                    else:
                        try:
                            pid, _ = await product_id(name, 0, piece, g(r, "barcode"), g(r, "sku"), g(r, "category"))
                        except SkippedRow as exc:
                            _skip(orig, r, exc.reason, exc.reason_ar)
                            continue
                    unit_cost = (lt / qd).quantize(Decimal("0.001"), rounding=ROUND_HALF_UP)
                    items.append((pid, qd, unit_cost, lt))
                    total += lt
                if not items:
                    continue
                hid = uuid.uuid4()
                pur_recs.append((hid, uuid.UUID(str(ctx.org_id)), br, sup, inv or None, ordered, ordered, total,
                                 "received", g(r0, "notes")))
                pitem_recs.extend((uuid.uuid4(), uuid.UUID(str(ctx.org_id)), hid, p, q, uc, lt) for p, q, uc, lt in items)
                purchase_ids.append(str(hid))
            await flush_products()
            if pur_recs:
                await c.copy_records_to_table("purchases", records=pur_recs, columns=[
                    "id", "org_id", "branch_id", "supplier_id", "po_number", "ordered_at", "received_at", "total", "status", "notes"])
                await c.copy_records_to_table("purchase_items", records=pitem_recs, columns=[
                    "id", "org_id", "purchase_id", "product_id", "quantity", "unit_cost", "line_total"])
            stats["purchases"] = len(pur_recs)
            stats["purchase_lines"] = len(pitem_recs)
            # Kept with the run (purchases have no upload_id) so undo and delete can remove them.
            stats["purchase_ids"] = purchase_ids
            stats["old_costs"] = old_costs
        elif entity == "customers":
            updates = []
            for ri, r in enumerate(rows):
                name, phone = g(r, "customer_name"), g(r, "phone")
                if not name and not phone:
                    continue
                if phone and phone in custs and same_person(custs[phone][1], name, phone):
                    # Already known (often created from sales with just a phone): fill in
                    # what this list adds instead of skipping the row.
                    updates.append((custs[phone][0], ctx.org_id, name, g(r, "email"), g(r, "city"), g(r, "area")))
                    continue
                if phone and phone in custs:
                    # The same number against a different person: a row of its own, and
                    # the existing customer's name is left as it is.
                    if len(customer_conflicts) < 200:
                        customer_conflicts.append({"phone": phone, "existing": custs[phone][1], "file": name})
                    stats["customer_conflicts"] = stats.get("customer_conflicts", 0) + 1
                cid = await c.fetchval("""insert into customers(org_id,full_name,phone,email,city,area,first_seen,upload_id) values($1,$2,$3,$4,$5,$6,current_date,$7) returning id""",
                                       ctx.org_id, name or phone, phone, g(r, "email"), g(r, "city"), g(r, "area"), upload_id)
                if phone and phone not in custs:
                    custs[phone] = (cid, name or phone)
                stats["customers"] += 1
            if updates:
                await c.executemany(
                    """update customers set full_name = case when (full_name = phone or full_name = '') and $3::text is not null
                                                             then $3 else full_name end,
                                            email = coalesce(email, $4), city = coalesce(city, $5), area = coalesce(area, $6)
                       where id=$1 and org_id=$2""", updates)
                stats["customers_updated"] = len(updates)
        elif entity in ("products", "supplier_prices"):
            old_costs, old_prices = [], []
            # Everything this file overwrites outside the rows it owns: stock per branch,
            # expiry batches and reorder levels. Without them undo left a product list's
            # stock exactly as the import had set it.
            old_stock: list[tuple] = []
            old_reorder: list[tuple] = []
            old_batches: list[tuple] = []
            batches_written: list[tuple] = []
            supplier_links: list[tuple] = []
            # A product has one reorder level for the whole shop (salesnet.AT_REORDER_LEVEL).
            # A file with a row per branch states each branch's share of it: added up here
            # and written once. Row by row, the last branch's few units became the level
            # of the whole shop.
            minimums: dict = defaultdict(dict)  # product id -> {branch as written: minimum}
            main_branch: list = []  # cached on first use
            homes: list = []  # same

            async def save_stock(r, pid):
                """A product list's stock, reorder level and expiry (menu / inventory exports).

                These columns were mapped but never written, so every product showed 0 in stock.
                """
                reorder = _num(g(r, "minimum_stock"))
                if reorder is not None and 0 <= reorder < 1_000_000:
                    minimums[pid][place_key(g(r, "branch") or "")] = int(round(reorder))
                qty = _num(g(r, "stock"))
                if qty is None and _num(g(r, "quantity")):
                    # Not taken for stock on a guess, and not dropped in silence either.
                    stats["quantity_not_stock"] = stats.get("quantity_not_stock", 0) + 1
                if qty is None or qty < 0:
                    return
                bname = g(r, "branch")
                if bname:
                    bid = await branch_id(bname)
                else:
                    if not homes:
                        homes.append(await branch_upkeep.stock_homes(c, ctx.org_id))
                    bid = homes[0].get(str(pid))
                    if not bid:
                        if not main_branch:
                            main_branch.append(await branch_upkeep.stock_branch(c, ctx.org_id))
                        bid = main_branch[0]
                if not bid:
                    return
                was_qty = await c.fetchval("select quantity from inventory_levels where branch_id=$1 and product_id=$2", bid, pid)
                await c.execute("""insert into inventory_levels(org_id,branch_id,product_id,quantity) values($1,$2,$3,$4)
                                   on conflict (branch_id,product_id) do update set quantity=excluded.quantity, updated_at=now()""",
                                ctx.org_id, bid, pid, qty)
                old_stock.append((str(bid), str(pid), None if was_qty is None else float(was_qty), float(qty)))
                stats["stock_levels"] = stats.get("stock_levels", 0) + 1
                exp, day = g(r, "expiry_date"), None
                if exp:
                    try:
                        day = dt.date.fromisoformat(exp[:10])
                    except ValueError:
                        return
                if day or qty == 0:
                    # Counted at zero, there is nothing left to expire: the batch of the date the
                    # row states, or all of them. Kept, it was reported as expiring for good.
                    gone = await c.fetch("delete from inventory_batches where org_id=$1 and branch_id=$2 and product_id=$3"
                                         " and ($4::date is null or expiry_date=$4) returning quantity, expiry_date, received_at",
                                         ctx.org_id, bid, pid, day)
                    ours = {w[:3] for w in batches_written}  # a row of this same file is not something to put back
                    for row in gone:
                        key = (str(bid), str(pid), dt.date.fromisoformat(str(row["expiry_date"])).isoformat() if row["expiry_date"] else None)
                        if key[2] and key not in ours:
                            old_batches.append((*key, float(row["quantity"]),
                                                str(row["received_at"]) if row["received_at"] else None))
                if day and qty > 0:
                    await c.execute("""insert into inventory_batches(org_id,branch_id,product_id,quantity,expiry_date,received_at)
                                       values($1,$2,$3,$4,$5,current_date)""", ctx.org_id, bid, pid, qty, day)
                    batches_written.append((str(bid), str(pid), day.isoformat(), float(qty)))

            for ri, r in enumerate(rows):
                name = g(r, "product")
                if not name:
                    continue
                price = _num(g(r, "unit_price"))
                cost = _num(g(r, "cost"))
                if entity == "supplier_prices":
                    cost, price = (cost if cost is not None else price), None
                existing = find_product(name, g(r, "barcode"), g(r, "sku"))
                if existing:
                    pid = existing["id"]
                    if cost:
                        old_costs.append((str(pid), float(existing["cost"]), float(cost)))
                        await c.execute("update products set cost=$2 where id=$1", pid, cost)
                        stats["products_updated"] += 1
                    # A product list (menu, catalog) is where selling prices come from: a
                    # price saved wrong by an earlier file (fils as dinars) gets corrected.
                    if entity == "products" and price and abs(price - float(existing["price"] or 0)) > 0.0005:
                        old_prices.append((str(pid), float(existing["price"] or 0), float(price)))
                        await c.execute("update products set price=$2 where id=$1", pid, price)
                        existing["price"] = price
                else:
                    try:
                        pid, _ = await product_id(name, price or 0, cost, g(r, "barcode"), g(r, "sku"), g(r, "category"))
                    except SkippedRow as exc:
                        _skip(ri, r, exc.reason, exc.reason_ar)
                        continue
                # The list's category, for an item that has none. One already set is the
                # shop's own answer and stays, as on a sales file.
                if existing and not existing.get("category_id") and (cid := await category_id(g(r, "category"))):
                    await c.execute("update products set category_id=$2 where id=$1 and org_id=$3 and category_id is null",
                                    pid, cid, ctx.org_id)
                    existing["category_id"] = cid
                if entity == "products":
                    await save_stock(r, pid)
                if (sname := g(r, "supplier")) and (sid := await supplier_id(sname)):
                    supplier_links.append((pid, sid, ctx.org_id))
            for pid, shares in minimums.items():
                # What it replaces is kept, so undo can put it back — and only if the
                # value is still the one this import wrote (routers/data.py: undo_run).
                level = min(sum(shares.values()), 999_999)
                was = await c.fetchval("select reorder_level from products where id=$1 and org_id=$2", pid, ctx.org_id)
                await c.execute("update products set reorder_level=$2 where id=$1 and org_id=$3", pid, level, ctx.org_id)
                if was is not None:
                    old_reorder.append((str(pid), int(was), level))
            if supplier_links:
                # A menu's "default supplier": the item's supplier when it has none yet.
                await c.executemany("update products set supplier_id=$2 where id=$1 and org_id=$3 and supplier_id is null",
                                    supplier_links)
            stats["old_costs"] = old_costs
            stats["old_prices"] = old_prices
            stats["old_stock"] = old_stock
            stats["old_reorder"] = old_reorder
            stats["old_batches"] = old_batches
            stats["batches_written"] = batches_written
        await flush_products()  # nothing is left buffered whatever the file type
        learned = 0
        # Only merges the user approved become memory. Learning every merge that
        # wasn't rejected saved Idrak's own unreviewed guesses (a garlic sack →
        # "Mixed Grill 1kg") as rules that then rewrote every later file.
        pairs = {(ch["column_name"], ch["old_value"], ch["new_value"]) for ch in changes if ch["rule"] in MERGE_RULES and ch["status"] == "approved"}
        rule_recs = []
        for col, old, new in list(pairs)[:150]:
            kind = kind_of((run["mapping"].get(col) or {}).get("field"))
            if kind and old and new and match_key(old) != match_key(new):
                rule_recs.append((ctx.org_id, kind, old, new, ctx.user.id))
                learned += 1
        if rule_recs:
            await c.executemany("""insert into cleaning_rules(org_id,column_kind,match_value,replace_value,created_by) values($1,$2,$3,$4,$5)
                                   on conflict (org_id,column_kind,match_value) do update set times_applied = cleaning_rules.times_applied + 1""", rule_recs)
        # Memory rules that rewrote values in this file: +1 each (the data page's
        # "applied" counter, which only moved when a rule was re-learned).
        hit = {(kind_of((run["mapping"].get(ch["column_name"]) or {}).get("field")), match_key(ch["old_value"]))
               for ch in changes if ch["rule"] == "memory" and ch["status"] != "rejected" and ch["old_value"]}
        if hit:
            rule_ids = {(KIND_ALIAS.get(rr["column_kind"], rr["column_kind"]), match_key(rr["match_value"])): rr["id"]
                        for rr in await c.fetch("select id, column_kind, match_value from cleaning_rules"
                                                " where org_id=$1 and column_kind<>'column'", ctx.org_id)}
            bumps = [(rule_ids[k],) for k in hit if k in rule_ids]
            if bumps:
                await c.executemany("update cleaning_rules set times_applied = times_applied + 1 where id=$1", bumps)
        # What was written is recorded as approved. A merge or a row-drop the user never
        # approved was NOT written, so it stays "proposed": they can still approve it and
        # import again, and the log never claims Idrak applied it.
        await c.execute("update cleaning_changes set status='approved'"
                        " where run_id=$1 and status='proposed' and not (rule = any($2::text[]))",
                        run_id, sorted(safety.REVIEW | safety.BLOCK))
        imported = (stats["sales"] or stats["customers"] or stats.get("purchase_lines", 0)
                    or (stats["products_created"] + stats["products_updated"]))
        # نُخزّن الصفوف المتخطّاة في stats حتى يقدر المستخدم ينزّلها كـ CSV.
        # قد تكون كبيرة، فنقصّها على 500 سبب مع عدّاد كلّي.
        skipped_blob = {"count": len(skipped), "items": skipped[:500]}
        await branch_upkeep.retire_placeholder(c, ctx.org_id)
        await c.execute("update cleaning_runs set status='imported', imported_at=now(), reverted_at=null, score_after=$3, stats = stats || $2 where id=$1",
                        run_id, {"import": {k: v for k, v in stats.items() if k not in _PRIVATE_STATS}, "learned_rules": learned, "old_costs": stats.get("old_costs", []), "old_prices": stats.get("old_prices", []), "purchase_ids": stats.get("purchase_ids", []),
                                 "suppliers_created": stats.get("suppliers_created", []),
                                 "skipped": skipped_blob, "branches_created": branches_created,
                                 "identity_conflicts": identity_conflicts,
                                 "customer_conflicts": customer_conflicts,
                                 "aliases_added": aliases_added,
                                 "old_stock": stats.get("old_stock", []), "old_reorder": stats.get("old_reorder", []),
                                 "old_batches": stats.get("old_batches", []), "batches_written": stats.get("batches_written", []),
                                 "employees_created": employees_created, "categories_created": categories_created,
                                 "employee_ids_created": employee_ids, "category_ids_created": category_ids,
                                 "branch_ids_created": branch_ids,
                                 "tax": {**taxed, "value": float(taxed["value"])},
                                 "returns": {"lines": returns["lines"], "invoices": returns["invoices"],
                                             "value": float(returns["value"]), "imported": True}}, score_after)
        await c.execute("update uploads set status='imported', imported_rows=$2, health_after=$3 where id=$1",
                        upload_id, imported, score_after["score"])
    db.cache_clear()
    await db.audit(ctx.org_id, ctx.user.id, "cleaning.applied", "upload", str(upload_id), {"file": run["file_name"], "skipped": len(skipped),
                                                                                           **{k: v for k, v in stats.items() if k not in _PRIVATE_STATS}})
    await db.execute("insert into notifications(org_id,kind,title,link) values($1,'cleaning',$2,$3)", ctx.org_id,
                     f"{run['file_name']} cleaned & imported: {run['score_before']['score']:.0f} → {score_after['score']:.0f}", f"/app/data/runs/{run_id}")
    return {"ok": True, "imported": {k: v for k, v in stats.items() if k not in _PRIVATE_STATS}, "learned_rules": learned,
            "skipped": {"count": len(skipped), "sample": skipped[:20]},
            # Items kept apart because the file's own identity columns disagreed, and
            # merges or row drops that were proposed and never approved.
            "identity_conflicts": {"count": stats.get("identity_conflicts", 0), "sample": identity_conflicts[:20]},
            "customer_conflicts": {"count": stats.get("customer_conflicts", 0), "sample": customer_conflicts[:20]},
            "not_applied": dict(held_back),
            "branches_created": branches_created,
            "employees_created": employees_created,
            "categories_created": categories_created,
            "tax": {**taxed, "value": float(taxed["value"])},
            "returns": {"lines": returns["lines"], "invoices": returns["invoices"],
                        "value": float(returns["value"]), "imported": True}}


def UNCHANGED(column: str, param: int = 4) -> str:
    """`column` still holds the value this import wrote, to within a tenth of a fils.

    The stats keep what was written as a JSON number, so it comes back as a Python
    float: 1.1 is the double nearest 1.1, which as numeric reads
    1.10000000000000008881784197001. Compared with = against a numeric(12,3)
    column holding 1.100 it never matches, so every guarded restore quietly did
    nothing and the import's own value stayed — the opposite of an undo. The
    comparison is a tolerance, not equality, for that reason.
    """
    return f"abs({column} - ${param}::numeric) < 0.0005"


def _old_new(entry) -> tuple:
    """(id, old, new) from a stats entry; runs imported before undo kept both have (id, old)."""
    if len(entry) >= 3:
        return entry[0], entry[1], entry[2]
    return entry[0], entry[1], None


@router.post("/runs/{run_id}/undo")
async def undo_run(run_id: str, ctx: Ctx = Depends(require("clean_data"))):
    """Take this import back out: its rows, and everything it overwrote on the way.

    Undo used to remove the sales, the customers and the unused products and restore
    item costs and prices — and leave the rest of the import standing: stock per
    branch, expiry batches and reorder levels stayed exactly as the file had set
    them, and the second names it gave existing items stayed on.

    Two rules decide what may be put back. A value is only restored while it is still
    the one this import wrote: a cost someone corrected afterwards is a later, correct
    fact and is left alone. And nothing that later work depends on is deleted — a
    product with sales or purchase lines of its own, or a customer whose invoices came
    from another file, is kept and reported, never quietly cut off from its history.
    """
    run = await db.fetchrow("select * from cleaning_runs where id=$1 and org_id=$2", run_id, ctx.org_id)
    if not run or not run["imported_at"]:
        raise HTTPException(409, "Nothing to undo")
    if run["reverted_at"]:
        raise HTTPException(409, "Already undone")
    st = run["stats"] or {}
    imported = st.get("import") or {}
    # An older run wrote stock without keeping what it replaced. Putting the file's
    # own numbers back is not an undo, and guessing is worse than saying so.
    if imported.get("stock_levels") and "old_stock" not in st:
        raise HTTPException(409, {
            "code": "undo_unsafe",
            "en": "This import changed stock levels before Idrak started keeping what they were, "
                  "so they cannot be put back. The sales and items it added can be removed from the file's page.",
            "ar": "هذا الاستيراد غيّر كميات المخزون قبل ما إدراك يحفظ قيمها السابقة، فما بنقدر نرجّعها. "
                  "المبيعات والأصناف اللي أضافها بتنشال من صفحة الملف."})
    kept: dict[str, int] = {}
    async with db.transaction() as c:
        n1 = await c.execute("delete from sales where upload_id=$1 and org_id=$2", run["upload_id"], ctx.org_id)
        # A customer this file created whose invoices came from another file keeps his
        # history: deleting him would set those sales' customer to nobody.
        held = await c.fetch("""select c2.id from customers c2 where c2.upload_id=$1 and c2.org_id=$2
                                and exists (select 1 from sales s where s.customer_id=c2.id)""",
                             run["upload_id"], ctx.org_id)
        if held:
            kept["customers"] = len(held)
            n2 = await c.execute("delete from customers where upload_id=$1 and org_id=$2 and not (id = any($3::uuid[]))",
                                 run["upload_id"], ctx.org_id, [r["id"] for r in held])
        else:
            n2 = await c.execute("delete from customers where upload_id=$1 and org_id=$2", run["upload_id"], ctx.org_id)
        # Last write first: a file that names an item several times (each purchase of it, a
        # row per branch) recorded each step, and only the newest one still matches what is
        # stored. Read forwards, undo stopped one step back instead of where it started.
        for entry in reversed(st.get("old_costs", [])):
            pid, old, new = _old_new(entry)
            if new is None:
                await c.execute("update products set cost=$2 where id=$1 and org_id=$3", pid, old, ctx.org_id)
            else:
                await c.execute(f"update products set cost=$2 where id=$1 and org_id=$3 and {UNCHANGED('cost')}",
                                pid, old, ctx.org_id, new)
        for entry in reversed(st.get("old_prices", [])):
            pid, old, new = _old_new(entry)
            if new is None:
                await c.execute("update products set price=$2 where id=$1 and org_id=$3", pid, old, ctx.org_id)
            else:
                await c.execute(f"update products set price=$2 where id=$1 and org_id=$3 and {UNCHANGED('price')}",
                                pid, old, ctx.org_id, new)
        for pid, old, new in (_old_new(e) for e in reversed(st.get("old_reorder", []))):
            await c.execute("update products set reorder_level=$2 where id=$1 and org_id=$3"
                            + (" and reorder_level=$4" if new is not None else ""),
                            *( (pid, int(old), ctx.org_id, int(new)) if new is not None else (pid, int(old), ctx.org_id) ))
        for bid, pid, was, wrote in reversed(st.get("old_stock", [])):
            if was is None:
                # There was no stock row for this item at this branch before the import.
                await c.execute("delete from inventory_levels where org_id=$1 and branch_id=$2 and product_id=$3"
                                f" and {UNCHANGED('quantity', 4)}", ctx.org_id, bid, pid, wrote)
            else:
                await c.execute(f"""update inventory_levels set quantity=$4, updated_at=now()
                                   where org_id=$1 and branch_id=$2 and product_id=$3 and {UNCHANGED('quantity', 5)}""",
                                ctx.org_id, bid, pid, was, wrote)
        for bid, pid, day, qty in st.get("batches_written", []):
            await c.execute(f"""delete from inventory_batches where org_id=$1 and branch_id=$2 and product_id=$3
                               and expiry_date=$4 and {UNCHANGED('quantity', 5)}""",
                            ctx.org_id, bid, pid, dt.date.fromisoformat(day), qty)
        for bid, pid, day, qty, received in st.get("old_batches", []):
            await c.execute("""insert into inventory_batches(org_id,branch_id,product_id,quantity,expiry_date,received_at)
                               values($1,$2,$3,$4,$5,$6)""", ctx.org_id, bid, pid, qty, dt.date.fromisoformat(day),
                            dt.date.fromisoformat(received) if received else None)
        for pid, alias in st.get("aliases_added", []):
            await c.execute("delete from product_aliases where org_id=$1 and product_id=$2 and alias=$3 and source='import'",
                            ctx.org_id, pid, alias)
        # An item this file created that now carries purchase lines as well as sales is
        # part of the history too, not just of this import.
        stuck = _rowcount(await c.execute("""delete from products p where p.upload_id=$1 and p.org_id=$2
                                             and not exists (select 1 from sale_items si where si.product_id=p.id)
                                             and not exists (select 1 from purchase_items pi where pi.product_id=p.id)""",
                                          run["upload_id"], ctx.org_id))
        left = await c.fetchval("select count(*) from products where upload_id=$1 and org_id=$2",
                                run["upload_id"], ctx.org_id)
        if left:
            kept["products"] = int(left)
        await _remove_imported_purchases(c, ctx.org_id, st)
        # The staff and categories it created go too: an undone test file left its cashier on the staff count.
        made = await _undo_staff_and_categories(c, ctx.org_id, run)
        # And its branches: the page promised that what the file added is removed.
        made["branches_removed"] = await branch_upkeep.remove_unused(c, ctx.org_id, st.get("branch_ids_created") or [])
        await c.execute("update cleaning_runs set status='reverted', reverted_at=now() where id=$1", run_id)
        await c.execute("update uploads set status='cleaned', imported_rows=0 where id=$1", run["upload_id"])
    db.cache_clear()
    await db.audit(ctx.org_id, ctx.user.id, "cleaning.undone", "upload", str(run["upload_id"]), {"kept": kept, **made})
    return {"ok": True, "sales_removed": _rowcount(n1), "customers_removed": _rowcount(n2),
            "products_removed": stuck, **made,
            # What stayed, and why: later work depends on it.
            "kept": kept}


@router.post("/clear-all")
async def clear_all_data(ctx: Ctx = Depends(require("upload_data"))):
    """يمسح كل بيانات التشغيل للمؤسسة ويرجّعها لصفحة بيضاء.

    بعد تجارب رفع كثيرة تبقى أصناف وفروع وموظفون من ملفات قديمة، والأرقام
    ما عادت مفهومة. هذا يمسح المبيعات والزبائن والأصناف والموظفين والفروع
    والفئات والملفات — ويترك الحساب والفريق والإعدادات.
    """
    async with db.transaction() as c:
        n_sales = await c.execute("delete from sales where org_id=$1", ctx.org_id)
        n_cust = await c.execute("delete from customers where org_id=$1", ctx.org_id)
        n_prod = await c.execute("delete from products where org_id=$1", ctx.org_id)
        n_emp = await c.execute("delete from employees where org_id=$1", ctx.org_id)
        n_goals = await c.execute("delete from goals where org_id=$1", ctx.org_id)
        # الفروع: نُبقي فرعاً واحداً حتى تظل الواجهة صالحة للاستخدام،
        # ونعيد تسميته للاسم الافتراضي.
        keep = await c.fetchval("select id from branches where org_id=$1 order by created_at limit 1", ctx.org_id)
        if keep:
            await c.execute("delete from branches where org_id=$1 and id<>$2", ctx.org_id, keep)
            await c.execute("update branches set name='Main branch', name_ar='الفرع الرئيسي' where id=$1", keep)
        n_cat = await c.execute("delete from categories where org_id=$1", ctx.org_id)
        n_up = await c.execute("delete from uploads where org_id=$1", ctx.org_id)
        await c.execute("delete from import_batches where org_id=$1", ctx.org_id)
        await c.execute("delete from notifications where org_id=$1", ctx.org_id)
    db.cache_clear()
    counts = {"sales": _rowcount(n_sales), "customers": _rowcount(n_cust), "products": _rowcount(n_prod),
              "employees": _rowcount(n_emp), "goals": _rowcount(n_goals), "categories": _rowcount(n_cat),
              "uploads": _rowcount(n_up)}
    await db.audit(ctx.org_id, ctx.user.id, "org.cleared", "organization", ctx.org_id, counts)
    return {"ok": True, "deleted": counts}


@router.delete("/uploads/{upload_id}")
async def delete_upload(upload_id: str, ctx: Ctx = Depends(require("upload_data"))):
    """حذف نهائي لملفّ مرفوع وكل ما نتج عنه.

    تحذير: هذا الحذف لا يُتراجع عنه. يحذف:
    - الـ upload وسجلّ التنظيف وكل التغييرات
    - المبيعات/الزبائن/الأصناف الناتجة عنه (upload_id = هذا الملف)
    - الأصناف التي أنشأها هذا الملف ولم تُستخدم في أي مبيعات أخرى

    لا يحذف القواعد المتعلَّمة في cleaning_rules — تلك تخصّ المؤسسة
    كلّها، ولا صلة لها بملفّ واحد.
    """
    exists = await db.fetchrow("select id, batch_id, columns, mapping from uploads where id=$1 and org_id=$2", upload_id, ctx.org_id)
    if not exists:
        raise HTTPException(404, "Upload not found")
    batch_id = exists["batch_id"]
    # Read before the run is deleted with its file: it says what the import created.
    run = await db.fetchrow(
        "select id, stats from cleaning_runs where upload_id=$1 and org_id=$2 order by started_at desc limit 1",
        upload_id, ctx.org_id) or {"id": None, "stats": None}
    run_stats = run["stats"] or {}
    async with db.transaction() as c:
        sales_n = await c.execute("delete from sales where upload_id=$1 and org_id=$2", upload_id, ctx.org_id)
        await _remove_imported_purchases(c, ctx.org_id, run_stats)
        cust_n = await c.execute("delete from customers where upload_id=$1 and org_id=$2", upload_id, ctx.org_id)
        # الأصناف اللي أنشأها هذا الملف فقط، وبدون استخدام في مبيعات أخرى.
        prod_n = await c.execute(
            """delete from products p
               where p.upload_id=$1 and p.org_id=$2
                 and not exists (select 1 from sale_items si where si.product_id=p.id)
                 and not exists (select 1 from purchase_items pi where pi.product_id=p.id)""",
            upload_id, ctx.org_id)
        # Only what this import itself created, by id, and only while nothing uses it. The
        # names in the file were used here before: deleting a file that was never imported
        # took away an idle cashier, and a till's own branch, that merely shared a name.
        made = await _undo_staff_and_categories(c, ctx.org_id, run)
        br_n = await branch_upkeep.remove_unused(c, ctx.org_id, run_stats.get("branch_ids_created") or [])
        # upload_data / cleaning_runs / cleaning_changes تُحذف بـ cascade.
        await c.execute("delete from uploads where id=$1 and org_id=$2", upload_id, ctx.org_id)
        # لو الدفعة صارت فاضية، نشيلها كمان حتى ما تظل صفوف يتيمة.
        if batch_id:
            left = await c.fetchval("select count(*) from uploads where batch_id=$1 and org_id=$2", batch_id, ctx.org_id)
            if not left:
                await c.execute("delete from import_batches where id=$1 and org_id=$2", batch_id, ctx.org_id)
    db.cache_clear()
    await _forget_file_memory(ctx.org_id, [exists["columns"] or []])
    counts = {"sales": _rowcount(sales_n), "customers": _rowcount(cust_n), "products": _rowcount(prod_n),
              "branches": br_n, "employees": made["employees_removed"], "categories": made["categories_removed"]}
    await db.audit(ctx.org_id, ctx.user.id, "upload.deleted", "upload", upload_id, counts)
    return {"ok": True, "deleted": counts}


@router.delete("/batches/{batch_id}")
async def delete_batch(batch_id: str, ctx: Ctx = Depends(require("upload_data"))):
    """حذف نهائي لدفعة كاملة وكل ملفاتها وكل ما نتج عنها."""
    b = await db.fetchrow("select id from import_batches where id=$1 and org_id=$2", batch_id, ctx.org_id)
    if not b:
        raise HTTPException(404, "Batch not found")
    batch_uploads = await db.fetch("select id, columns from uploads where batch_id=$1 and org_id=$2", batch_id, ctx.org_id)
    ids = [str(r["id"]) for r in batch_uploads]
    totals = {"sales": 0, "customers": 0, "products": 0, "files": 0}
    for uid in ids:
        async with db.transaction() as c:
            s = await c.execute("delete from sales where upload_id=$1 and org_id=$2", uid, ctx.org_id)
            await _remove_imported_purchases(c, ctx.org_id, await c.fetchval(
                "select stats from cleaning_runs where upload_id=$1 and org_id=$2 order by started_at desc limit 1",
                uid, ctx.org_id) or {})
            cu = await c.execute("delete from customers where upload_id=$1 and org_id=$2", uid, ctx.org_id)
            p = await c.execute(
                """delete from products p
                   where p.upload_id=$1 and p.org_id=$2
                     and not exists (select 1 from sale_items si where si.product_id=p.id)
                     and not exists (select 1 from purchase_items pi where pi.product_id=p.id)""",
                uid, ctx.org_id)
            await c.execute("delete from uploads where id=$1 and org_id=$2", uid, ctx.org_id)
        totals["sales"] += _rowcount(s)
        totals["customers"] += _rowcount(cu)
        totals["products"] += _rowcount(p)
        totals["files"] += 1
    async with db.transaction() as c:
        await c.execute("delete from import_batches where id=$1 and org_id=$2", batch_id, ctx.org_id)
    db.cache_clear()
    await _forget_file_memory(ctx.org_id, [r["columns"] or [] for r in batch_uploads])
    await db.audit(ctx.org_id, ctx.user.id, "batch.deleted", "batch", batch_id, totals)
    return {"ok": True, "deleted": totals}


@router.get("/runs/{run_id}/skipped.csv")
async def skipped_csv(run_id: str, ctx: Ctx = Depends(require("view_dashboard"))):
    """تنزيل الصفوف المتخطّاة أثناء الاستيراد كـ CSV ليصلحها المستخدم ويرفعها.

    أول الملفّ سبب لكل صفّ، ثم أعمدة الصفّ كما كانت. يتولّد مرة
    وحدة بعد الـ apply، فلا يرهق قاعدة البيانات.
    """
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
    # BOM لإكسل العربي.
    buf.write("﻿")
    w = csv.writer(buf)
    w.writerow(["row_index", "reason_ar", "reason_en", *cols])
    for it in items:
        data = it.get("data") or {}
        # Numbered like the screen: the first row under the headers is 1.
        row = it.get("row")
        w.writerow([row + 1 if isinstance(row, int) else "", it.get("reason_ar", ""), it.get("reason", ""),
                    *(data.get(c, "") for c in cols)])
    buf.seek(0)
    fn = (run["fn"] or "import").rsplit(".", 1)[0]
    # ترويسات HTTP تُرمّز latin-1، واسم الملف عربي فينهار الطلب (كان هذا
    # سبب "network" عند تنزيل المتخطّاة). الحل: نسخة ASCII للأنظمة القديمة
    # + filename* بترميز UTF-8 حسب RFC 5987.
    ascii_name = re.sub(r"[^A-Za-z0-9_.-]+", "_", fn).strip("_") or "import"
    from urllib.parse import quote
    disposition = (f'attachment; filename="skipped_{ascii_name}.csv"; '
                   f"filename*=UTF-8''{quote('skipped_' + fn + '.csv')}")
    return StreamingResponse(iter([buf.getvalue()]), media_type="text/csv; charset=utf-8",
                             headers={"content-disposition": disposition})


@router.get("/rules")
async def rules(ctx: Ctx = Depends(require("view_dashboard"))):
    return await db.fetch("""select r.*, p.full_name created_by_name from cleaning_rules r left join profiles p on p.id=r.created_by
                             where r.org_id=$1 order by r.times_applied desc, r.created_at desc""", ctx.org_id)


@router.delete("/rules/{rule_id}")
async def delete_rule(rule_id: str, ctx: Ctx = Depends(require("clean_data"))):
    await db.execute("delete from cleaning_rules where id=$1 and org_id=$2", rule_id, ctx.org_id)
    return {"ok": True}
