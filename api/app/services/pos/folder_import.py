"""Files in a watched folder that go through the normal import: long histories, item lists, customers and purchases."""
from __future__ import annotations

import datetime as dt
import logging

from fastapi import HTTPException

from ... import db
from ...auth import Ctx
from ...cleaning import safety
from ...cleaning.fields import entity_state
from ..imports.uploads import FOLDER_BRANCH
from .incoming import MAIN

log = logging.getLogger(__name__)
MOST_TRIES = 3
READING, REVIEW, PARTLY = "reading", "review", "partly"
DONE_BEFORE = ("duplicate_file", "already_imported")

UNFINISHED = {"en": "Idrak is still importing this file.", "ar": "إدراك لسا عم يستورد هالملف."}
STUCK = {"en": "Idrak couldn't finish this file by itself. Open it to finish the import.", "ar": "إدراك ما قدر يكمّل هالملف لحاله. افتحه وكمّل الاستيراد."}
WHICH_TYPE = {"en": "Tell Idrak what this file holds, then import it.", "ar": "احكي لإدراك شو نوع هالملف، وبعدها استورده."}
YOUR_ANSWER = {"en": "Ready, but some fixes need your answer before it is added.", "ar": "جاهز، بس في تصليحات بدها جوابك قبل ما ينضاف."}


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
    if entity_state(upload["columns"] or [], upload["mapping"])["blocked"]:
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
        if await db.fetchval("select exists(select 1 from cleaning_changes where run_id=$1 and status='proposed' and rule = any($2::text[]))",
                             run["id"], sorted(safety.REVIEW)):
            return await settle("problem", note=_note(upload_id, REVIEW, YOUR_ANSWER))
        done = await apply(str(run["id"]), ctx)
    except HTTPException as e:
        words = e.detail if isinstance(e.detail, dict) else {}
        if words.get("code") in DONE_BEFORE:
            return await settle("read")
        if words.get("code") == "import_running":
            return "later"
        log.info("folder file %s was not imported: %s", upload_id, e.status_code)
        reason = {"en": words["en"], "ar": words["ar"]} if words.get("en") and words.get("ar") else STUCK
        return await settle("problem", note=_note(upload_id, REVIEW, reason))
    invoices = done["imported"].get("sales", 0) + done["returns"]["invoices"]
    if invoices:
        await db.execute("update pos_connections set last_sync_at=now(), last_success_at=now(), sync_count=sync_count+1, updated_at=now() where id=$1 and org_id=$2",
                         conn["id"], conn["org_id"])
    left = done["skipped"]["count"] - done["imported"].get("already_imported", 0)
    if left > 0:
        return await settle("problem", invoices, _note(upload_id, PARTLY, _left_out(left)))
    return await settle("read", invoices)
