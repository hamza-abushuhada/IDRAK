"""Files in a watched folder that go through the normal import: long histories, item lists, customers and purchases."""
from __future__ import annotations

import datetime as dt
import logging

from fastapi import HTTPException

from ... import db
from ...auth import Ctx
from ...cleaning import safety
from ...cleaning.fields import ENTITY_KEY, entity_state, field_signature, missing_for
from ..imports.uploads import FOLDER_BRANCH
from . import file_name
from .incoming import MAIN

log = logging.getLogger(__name__)
MOST_TRIES = 3
READING, REVIEW, PARTLY = "reading", "review", "partly"
SURE = 0.95

UNFINISHED = {"en": "Idrak is still importing this file.", "ar": "إدراك لسا عم يستورد هالملف."}
STUCK = {"en": "Idrak couldn't finish this file by itself. Open it to finish the import.", "ar": "إدراك ما قدر يكمّل هالملف لحاله. افتحه وكمّل الاستيراد."}
WHICH_TYPE = {"en": "Tell Idrak what this file holds, then import it.", "ar": "احكي لإدراك شو نوع هالملف، وبعدها استورده."}
IN_FILS = {"en": "The amounts look like fils. Open the file and say whether they are, then it is added.", "ar": "المبالغ شكلها بالفلس. افتح الملف وأكّد، وبعدها بينضاف."}


def _left_out(rows: int) -> dict:
    return {"en": f"Added, except {rows:,} rows that need fixing.", "ar": f"انضاف، ما عدا {rows:,} صف بدهم تصليح."}


async def _save(conn: dict, file: dict, status: str, invoices: int, problems: list[dict], user_id) -> None:
    modified = file["modified"]
    if isinstance(modified, str):
        modified = dt.datetime.fromisoformat(modified)
    await db.execute(
        """insert into folder_files(org_id,connection_id,name,size,modified,status,invoices,problems,read_by)
           values($1,$2,$3,$4,$5,$6,$7,$8,$9)
           on conflict (connection_id,name) do update set size=excluded.size, modified=excluded.modified, status=excluded.status,
             invoices=excluded.invoices, problems=excluded.problems, read_by=excluded.read_by, read_at=now()""",
        conn["org_id"], conn["id"], file["name"], file["size"], modified, status, invoices, problems, user_id)


def _note(upload_id, step: str, reason: dict, tries: int = 0) -> list[dict]:
    return [{"number": None, "reason": reason, "upload_id": str(upload_id), "step": step, "tries": tries}]


async def begin(ctx: Ctx, conn: dict, file: dict, upload_id) -> None:
    home = {FOLDER_BRANCH: {"id": conn["config"]["branch_map"].get(MAIN)}}
    if not await db.fetchval("update uploads set mapping=mapping || $3 where id=$1 and org_id=$2 returning 1", upload_id, conn["org_id"], home):
        raise LookupError
    await _save(conn, file, "problem", 0, _note(upload_id, READING, UNFINISHED), ctx.user.id)


async def unfinished(conn: dict) -> list[dict]:
    return [{**r, "upload_id": str(r["upload_id"])} for r in await db.fetch(
        """select f.name, u.id upload_id, u.entity from folder_files f join uploads u on u.id::text=f.problems->0->>'upload_id' and u.org_id=f.org_id
            where f.connection_id=$1 and f.org_id=$2 and f.status='problem' and f.problems->0->>'step'=$3""",
        conn["id"], conn["org_id"], READING)]


def named_type(name: str, headers: list[str], mapping: dict) -> str | None:
    """What the file's own name says it holds, when its columns allow it."""
    kind = file_name.says(name)
    fields = {(mapping.get(h) or {}).get("field") for h in headers} - {None}
    return kind if kind and not missing_for(kind, fields) else None


def _name_disagrees(name: str, state: dict) -> bool:
    """Sales and purchases can have the very same columns, so there the name decides."""
    return not state["confirmed"] and {state["entity"], file_name.says(name)} == {"sales", "purchases"}


async def _take_type_from_name(ctx: Ctx, upload_id, name: str, upload: dict) -> bool:
    headers, mapping = upload["columns"] or [], dict(upload["mapping"] or {})
    kind = named_type(name, headers, mapping)
    if not kind:
        return False
    mapping[ENTITY_KEY] = {"entity": kind, "fields": field_signature({h: mapping.get(h) or {} for h in headers}), "via": "file_name",
                           "at": dt.datetime.now(dt.timezone.utc).isoformat()}
    await db.execute("update uploads set mapping=$3, entity=$4 where id=$1 and org_id=$2", upload_id, ctx.org_id, mapping, kind)
    return True


async def _approve_what_is_sure(run_id, org_id: str) -> None:
    """Nobody is there to press approve, so sure fixes are taken and the rest stays as the file wrote it."""
    await db.execute(
        """update cleaning_changes set status='approved' where run_id=$1 and org_id=$2 and status='proposed'
              and rule = any($3::text[]) and confidence >= $4""", run_id, org_id, sorted(safety.REVIEW), SURE)


async def step(ctx: Ctx, conn: dict, upload_id, clean, apply) -> str:
    """One long job per request: clean, then import. Says "more" until the file is settled."""
    file = await db.fetchrow(
        "select name, size, modified, problems from folder_files where connection_id=$1 and org_id=$2 and problems->0->>'upload_id'=$3",
        conn["id"], conn["org_id"], str(upload_id))
    upload = await db.fetchrow("select status, columns, mapping, entity from uploads where id=$1 and org_id=$2", upload_id, conn["org_id"])
    if not file or not upload:
        raise LookupError

    async def settle(status: str, invoices: int = 0, note: list[dict] | None = None) -> str:
        await _save(conn, file, status, invoices, note or [], ctx.user.id)
        return status

    if upload["status"] == "imported":
        return await settle("read")
    state = entity_state(upload["columns"] or [], upload["mapping"])
    if (state["blocked"] or _name_disagrees(file["name"], state)) and not await _take_type_from_name(ctx, upload_id, file["name"], upload):
        return await settle("problem", note=_note(upload_id, REVIEW, WHICH_TYPE))
    tries = int(file["problems"][0].get("tries") or 0)
    if tries >= MOST_TRIES:
        return await settle("problem", note=_note(upload_id, REVIEW, STUCK))
    await _save(conn, file, "problem", 0, _note(upload_id, READING, UNFINISHED, tries + 1), ctx.user.id)
    run = await db.fetchrow("select id from cleaning_runs where upload_id=$1 and org_id=$2 order by started_at desc limit 1", upload_id, conn["org_id"])
    try:
        if not run:
            await clean(str(upload_id), ctx)
            await _save(conn, file, "problem", 0, _note(upload_id, READING, UNFINISHED), ctx.user.id)
            return "more"
        if await db.fetchval("select exists(select 1 from cleaning_changes where run_id=$1 and status='proposed' and rule = any($2::text[]) and confidence < $3)",
                             run["id"], sorted(safety.ALL_OR_NOTHING), SURE):
            return await settle("problem", note=_note(upload_id, REVIEW, IN_FILS))
        await _approve_what_is_sure(run["id"], conn["org_id"])
        done = await apply(str(run["id"]), ctx)
    except HTTPException as e:
        words = e.detail if isinstance(e.detail, dict) else {}
        if words.get("code") == "import_running":
            return "later"
        if await db.fetchval("select status='imported' from uploads where id=$1 and org_id=$2", upload_id, conn["org_id"]):
            return await settle("read")
        log.info("folder file %s was not imported: %s", upload_id, e.status_code)
        reason = {"en": words["en"], "ar": words["ar"]} if words.get("en") and words.get("ar") else STUCK
        return await settle("problem", note=_note(upload_id, REVIEW, reason))
    invoices = done["imported"].get("sales", 0) + done["returns"]["invoices"]
    if invoices:
        await db.execute("update pos_connections set last_sync_at=now(), last_success_at=now(), sync_count=sync_count+1, updated_at=now() where id=$1 and org_id=$2",
                         conn["id"], conn["org_id"])
    left = done["skipped"]["count"]
    if left > 0:
        return await settle("problem", invoices, _note(upload_id, PARTLY, _left_out(left)))
    return await settle("read", invoices)
