from __future__ import annotations

import asyncio
import datetime as dt

from ... import db
from ...auth import Ctx
from ...cleaning.arabic import match_key
from . import folder_import, invoice_files
from .adapter import FolderAdapter
from .incoming import Invoice, forget_deleted, open_connection, take_orders

PROVIDER = FolderAdapter.provider_code
MOST_INVOICES = 150
HISTORY = 1000
LIVE_UPLOAD = "exists(select 1 from uploads u where u.org_id=f.org_id and u.status<>'imported' and u.id::text=f.problems->0->>'upload_id')"


async def create(org_id, user_id, folder: str, branch_id, read_from: dt.datetime | None) -> str:
    async with db.transaction() as c:
        connection_id = await open_connection(c, org_id, user_id, PROVIDER, folder, branch_id,
                                              {"channel": "in_store", "folder": folder, "read_from": read_from.isoformat() if read_from else None})
        if not read_from:
            await _forget_files(c, connection_id, org_id)
    return connection_id


async def _forget_files(c, connection_id, org_id) -> None:
    """Every file is read again. Invoices that are still here are recognised, those cleared since come back."""
    await c.execute(f"delete from folder_files f where f.connection_id=$1 and f.org_id=$2 and not {LIVE_UPLOAD}", connection_id, org_id)
    await forget_deleted(c, org_id, connection_id)


async def connection(org_id, connection_id) -> dict | None:
    row = await db.fetchrow(
        """select id, org_id, provider_code, account_ref, display_name, status, config, cursor, last_success_at from pos_connections
           where id=$1 and org_id=$2 and provider_code=$3 and removed_at is null""", connection_id, org_id, PROVIDER)
    return dict(row) if row else None


async def state(conn: dict) -> dict:
    files = await db.fetchrow(
        """select count(*) filter (where status='read') read, coalesce(sum(invoices),0) invoices, max(read_at) filter (where status='read' or invoices>0) last_read_at
             from folder_files where connection_id=$1 and org_id=$2""", conn["id"], conn["org_id"])
    rows = await db.fetch(
        """select f.name, f.problems, f.read_at, u.id upload_id, (select r.id from cleaning_runs r where r.upload_id=u.id order by r.started_at desc limit 1) run_id,
                  count(*) over () total
             from folder_files f left join uploads u on u.org_id=f.org_id and u.id::text=f.problems->0->>'upload_id'
            where f.connection_id=$1 and f.org_id=$2 and f.status='problem'
              and (f.problems->0->>'upload_id' is null or (u.id is not null and (u.status<>'imported' or f.problems->0->>'step'='partly')))
              and f.problems->0->>'step' is distinct from 'reading'
            order by f.read_at desc limit 50""", conn["id"], conn["org_id"])
    problems = [{"name": r["name"], "read_at": r["read_at"], "problems": [{"number": p.get("number"), "reason": p["reason"]} for p in r["problems"]],
                 "link": f"/data/runs/{r['run_id']}" if r["run_id"] else f"/data/uploads/{r['upload_id']}" if r["upload_id"] else None} for r in rows]
    return {"id": str(conn["id"]), "status": conn["status"], "folder": conn["config"].get("folder"), "read_from": conn["config"].get("read_from"),
            "read": files["read"], "problem_count": rows[0]["total"] if rows else 0, "invoices": files["invoices"], "last_read_at": files["last_read_at"], "problems": problems}


async def to_send(conn: dict, files: list[dict]) -> list[str]:
    start = conn["config"].get("read_from")
    return [r["name"] for r in await db.fetch(
        """select w.name from unnest($3::text[], $4::bigint[], $5::timestamptz[]) w(name, size, modified)
            where ($6::timestamptz is null or w.modified >= $6)
              and not exists (select 1 from folder_files f where f.connection_id=$1 and f.org_id=$2
                                and f.name=w.name and f.size=w.size and f.modified=w.modified)
            order by w.modified""",
        conn["id"], conn["org_id"], [f["name"] for f in files], [f["size"] for f in files], [f["modified"] for f in files],
        dt.datetime.fromisoformat(start) if start else None)]


async def older(conn: dict, files: list[dict]) -> int:
    start = conn["config"].get("read_from")
    if not start:
        return 0
    seen = {r["name"] for r in await db.fetch("select name from folder_files where connection_id=$1 and org_id=$2", conn["id"], conn["org_id"])}
    return sum(1 for f in files if f["modified"] < dt.datetime.fromisoformat(start) and f["name"] not in seen)


async def forget_problems(conn: dict) -> None:
    await db.execute(
        f"""update folder_files f set problems=jsonb_set(jsonb_set(f.problems, '{{0,step}}', '"reading"'), '{{0,tries}}', '0')
             where f.connection_id=$1 and f.org_id=$2 and f.status='problem' and {LIVE_UPLOAD}""", conn["id"], conn["org_id"])
    await db.execute(
        f"""delete from folder_files f where f.connection_id=$1 and f.org_id=$2 and f.status='problem' and not {LIVE_UPLOAD}
               and f.problems->0->>'step' is distinct from 'partly'""", conn["id"], conn["org_id"])


async def read_everything(conn: dict) -> None:
    async with db.transaction() as c:
        await c.execute("update pos_connections set config=config || '{\"read_from\": null}'::jsonb, updated_at=now() where id=$1 and org_id=$2", conn["id"], conn["org_id"])
        await _forget_files(c, conn["id"], conn["org_id"])


async def _imported_before(conn: dict, invoices: list[Invoice]) -> set[str]:
    return {r["id"] for r in await db.fetch(
        """select w.id from unnest($2::text[], $3::text[], $4::timestamptz[], $5::uuid[]) w(id, number, at, branch)
            where exists (select 1 from sales s where s.org_id=$1 and s.invoice_number=w.number and s.pos_connection_id is null
                            and amman_date(s.sold_at)=amman_date(w.at) and (w.branch is null or s.branch_id is null or s.branch_id=w.branch))""",
        conn["org_id"], [i.id for i in invoices], [i.number for i in invoices], [i.created_at for i in invoices], [i.branch_id for i in invoices])}


async def _never_seen(conn: dict, invoices: list[Invoice]) -> int:
    return await db.fetchval(
        """select count(*) from unnest($2::text[], $3::timestamptz[]) w(number, at)
            where not exists (select 1 from sales s where s.org_id=$1 and s.invoice_number=w.number and amman_date(s.sold_at)=amman_date(w.at))""",
        conn["org_id"], [i.number for i in invoices], [i.created_at for i in invoices])


async def _names_new_branch(conn: dict, invoices: list[Invoice]) -> bool:
    """The import opens a branch it meets for the first time; here its sales would fall into the folder's own branch."""
    named = {match_key(i.branch) for i in invoices if i.branch}
    if not named:
        return False
    rows = await db.fetch("select name, name_ar from branches where org_id=$1", conn["org_id"])
    return not named <= {match_key(n) for r in rows for n in (r["name"], r["name_ar"]) if n}


async def _choose_branches(conn: dict, invoices: list[Invoice]) -> None:
    rows = await db.fetch("select id, name, name_ar from branches where org_id=$1", conn["org_id"])
    known = {match_key(n): str(r["id"]) for r in rows for n in (r["name"], r["name_ar"]) if n}
    conn["config"] = {**conn["config"], "branch_map": {**conn["config"]["branch_map"], **{str(r["id"]): str(r["id"]) for r in rows}}}
    for i in invoices:
        i.branch_id = known.get(match_key(i.branch or ""))


async def _read(ctx: Ctx, file: invoice_files.File) -> str:
    try:
        await invoice_files.read(ctx, file)
    except invoice_files.Later:
        return "later"
    except invoice_files.NotDaily as e:
        if ctx.can("upload_data"):
            return "import"
        file.problem(e.words)
    except invoice_files.Unreadable as e:
        file.problem(e.words)
    return "problem" if file.problems else "read"


async def take(ctx: Ctx, conn: dict, sent: list[dict]) -> list[dict]:
    files = [invoice_files.File(f["name"], f["data"], f["modified"]) for f in sent]
    states = await asyncio.gather(*(_read(ctx, f) for f in files))
    out = []
    for file, info, status in zip(files, sent, states):
        if status in ("later", "import"):
            out.append({"name": file.name, "status": status})
            continue
        if ctx.can("upload_data") and (await _names_new_branch(conn, file.invoices)
                                       or len(file.invoices) > HISTORY and await _never_seen(conn, file.invoices) > HISTORY):
            out.append({"name": file.name, "status": "import"})
            continue
        await _choose_branches(conn, file.invoices)
        before = await _imported_before(conn, file.invoices) if file.invoices else set()
        invoices = [i for i in file.invoices if i.id not in before]
        done = {"new": 0, "updated": 0, "left": 0, "problems": []}
        if invoices:
            done = await take_orders(conn, invoices, MOST_INVOICES)
        if done["left"]:
            out.append({"name": file.name, "status": "more", "new": done["new"], "left": done["left"]})
            continue
        numbers = {i.id: i.number for i in invoices}
        problems = [*file.problems, *({"number": numbers.get(p["id"]), "reason": p["reason"]} for p in done["problems"])][:20]
        status = "problem" if problems else "read"
        await db.execute(
            """insert into folder_files(org_id,connection_id,name,size,modified,status,invoices,problems,read_by)
               values($1,$2,$3,$4,$5,$6,$7,$8,$9)
               on conflict (connection_id,name) do update set size=excluded.size, modified=excluded.modified, status=excluded.status,
                 invoices=excluded.invoices, problems=excluded.problems, read_by=excluded.read_by, read_at=now()""",
            conn["org_id"], conn["id"], file.name, info["size"], info["modified"], status, len(file.invoices), problems, ctx.user.id)
        out.append({"name": file.name, "status": status, "new": done["new"], "updated": done["updated"], "problems": problems})
    return out
