"""Take a store's second copy out of the books, whole and reversibly.

Two shapes of duplicate, each from a defect since fixed in the pipeline:

  store   <duplicate connection> <kept connection>
          One store was connected twice under two addresses, so its branch, sales
          and stock were filed twice.
  orphan  <connection>
          A sale was filed twice under one connection, and only one of the two is
          the document the source knows about.

Nothing is matched by resemblance. Every sale to be removed must have a twin that
the source itself identifies as the same document, with the same time, status and
total; one that does not stops the repair before it changes anything. Every row
taken out or altered is first copied into pos_repair_archive.

    python tools/repair/duplicate_books.py store  <dup> <keep>          # rehearse
    python tools/repair/duplicate_books.py store  <dup> <keep> --apply
    python tools/repair/duplicate_books.py orphan <conn>       --apply
    python tools/repair/duplicate_books.py undo   <repair name> --apply

Without --apply the work is really done, undone, compared with how it started and
rolled back, so the rehearsal proves both directions. Take a backup first.
"""
import asyncio
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "api"))
import asyncpg  # noqa: E402

from app.config import settings  # noqa: E402

# Parents before children: the order rows go back in. They come out in reverse.
ORDER = ["branches", "sales", "sale_items", "pos_sale_payments", "pos_sale_identity",
         "pos_source_records", "pos_entity_map", "inventory_levels", "pos_inventory_observed",
         "pos_inventory_authority"]
CHANGED = {"products": ["pos_connection_id"], "pos_connections": ["removed_at", "config", "status"]}
KEYS = {"pos_entity_map": "connection_id::text||':'||kind||':'||external_id",
        "pos_inventory_observed": "connection_id::text||':'||branch_id::text||':'||product_id::text",
        "pos_inventory_authority": "branch_id::text"}


class Refused(SystemExit):
    pass


async def archive(c, repair, org, table, where, *args):
    key = KEYS.get(table, "id::text")
    n = await c.execute(
        f"""insert into pos_repair_archive(repair, org_id, source_table, row_id, data)
            select ${len(args)+1}, ${len(args)+2}, ${len(args)+3}, {key}, to_jsonb(t) from {table} t where {where}""",
        *args, repair, org, table)
    return int(n.split()[-1])


async def take_out(c, repair, org, table, where, *args):
    n = await archive(c, repair, org, table, where, *args)
    gone = int((await c.execute(f"delete from {table} where {where}", *args)).split()[-1])
    if n != gone:
        raise Refused(f"{table}: archived {n}, removed {gone}")
    if n:
        print(f"   {table:24} {n} archived and removed")


async def remove_sales(c, repair, org, ids):
    for t in ("sale_items", "pos_sale_payments", "pos_sale_identity"):
        await take_out(c, repair, org, t, "sale_id = any($1::uuid[])", ids)
    await take_out(c, repair, org, "sales", "id = any($1::uuid[])", ids)


async def store(c, dup, keep):
    d, k = [await c.fetchrow("select * from pos_connections where id=$1 for update", x) for x in (dup, keep)]
    if not d or not k or d["org_id"] != k["org_id"] or d["provider_code"] != k["provider_code"] or dup == keep:
        raise Refused("the two connections are not one business's connections to one platform")
    if d["status"] != "disconnected" or k["status"] == "disconnected":
        raise Refused("the duplicate must be disconnected and the kept one live")
    org, repair = d["org_id"], f"duplicate-store-{dup}"
    if await c.fetchval("select 1 from pos_repair_archive where repair=$1 limit 1", repair):
        raise Refused("already repaired")
    sales = await c.fetch("select id, invoice_number from sales where pos_connection_id=$1", dup)
    twins = await c.fetch(
        """select a.id, b.id as twin from sales a
             join pos_source_records ra on ra.connection_id=$1 and ra.internal_id::text=a.id::text
             join pos_source_records rb on rb.connection_id=$2 and rb.event_type=ra.event_type and rb.external_id=ra.external_id
             join sales b on b.id::text=rb.internal_id::text and b.pos_connection_id=$2
            where a.pos_connection_id=$1 and a.org_id=b.org_id and a.invoice_number=b.invoice_number
              and a.sold_at=b.sold_at and a.status=b.status and a.total=b.total""", dup, keep)
    alone = {s["id"] for s in sales} - {t["id"] for t in twins}
    if alone or not sales:
        raise Refused(f"{len(alone)} of {len(sales)} sales have no identical twin; nothing was changed")
    print(f"   {len(sales)} sales, each the same source document as one under the kept connection")
    ids = [s["id"] for s in sales]
    branches = [r["branch_id"] for r in await c.fetch(
        "select distinct branch_id from sales where pos_connection_id=$1 and branch_id is not null", dup)]
    await remove_sales(c, repair, org, ids)
    await take_out(c, repair, org, "pos_source_records", "connection_id=$1", dup)
    await take_out(c, repair, org, "pos_entity_map", "connection_id=$1", dup)
    await take_out(c, repair, org, "pos_inventory_observed", "connection_id=$1", dup)
    for b in branches:
        used = await c.fetchval(
            """select exists(select 1 from sales where branch_id=$1) or exists(select 1 from employees where branch_id=$1)
                   or exists(select 1 from goals where branch_id=$1) or exists(select 1 from purchases where branch_id=$1)
                   or exists(select 1 from inventory_batches where branch_id=$1) or exists(select 1 from alert_rules where branch_id=$1)
                   or exists(select 1 from pos_connections p, jsonb_each_text(coalesce(p.config->'branch_map','{}')) m
                              where p.id<>$2 and m.value=$1::text)""", b, dup)
        if used:
            print("   its branch is used by something else and stays")
            continue
        await take_out(c, repair, org, "pos_inventory_authority", "branch_id=$1", b)
        await take_out(c, repair, org, "inventory_levels", "branch_id=$1", b)
        await take_out(c, repair, org, "branches", "id=$1", b)
    n = await archive(c, repair, org, "products", "pos_connection_id=$1", dup)
    await c.execute("update products set pos_connection_id=$2 where pos_connection_id=$1", dup, keep)
    await archive(c, repair, org, "pos_connections", "id=$1", dup)
    await c.execute("""update pos_connections set removed_at=now(), updated_at=now(),
                              config=coalesce(config,'{}'::jsonb)||jsonb_build_object('superseded_by',$2::text) where id=$1""",
                    dup, str(keep))
    print(f"   {n} products now belong to the kept connection; the duplicate is hidden, not deleted")
    await audit(c, org, repair, {"sales": len(sales), "kept": str(keep)})
    return repair


async def orphan(c, conn):
    org = await c.fetchval("select org_id from pos_connections where id=$1 for update", conn)
    repair = f"orphan-sales-{conn}"
    rows = await c.fetch(
        """select a.id, a.invoice_number from sales a where a.pos_connection_id=$1
              and not exists (select 1 from pos_source_records r where r.connection_id=$1 and r.internal_id::text=a.id::text)
              and exists (select 1 from sales b join pos_source_records r on r.connection_id=$1 and r.internal_id::text=b.id::text
                           where b.pos_connection_id=$1 and b.id<>a.id and b.invoice_number=a.invoice_number
                             and b.sold_at=a.sold_at and b.status=a.status and b.total=a.total)""", conn)
    if not org or not rows:
        raise Refused("no such sale")
    print(f"   {len(rows)} sale(s) the source does not know, each beside the one it does: "
          + ", ".join(r["invoice_number"] for r in rows))
    await remove_sales(c, repair, org, [r["id"] for r in rows])
    await audit(c, org, repair, {"sales": len(rows)})
    return repair


async def audit(c, org, repair, details):
    await c.execute("insert into audit_log(org_id,action,entity,entity_id,details) values($1,'repair.duplicate_books','repair',$2,$3)",
                    org, repair, json.dumps(details))


async def undo(c, repair):
    n = await c.fetchval("select count(*) from pos_repair_archive where repair=$1", repair)
    if not n:
        raise Refused("nothing is archived under that name")
    for t in ORDER:
        await c.execute(f"insert into {t} select (jsonb_populate_record(null::{t}, data)).* from pos_repair_archive "
                        "where repair=$1 and source_table=$2", repair, t)
    for t, cols in CHANGED.items():
        await c.execute(f"update {t} x set " + ", ".join(f"{k}=o.{k}" for k in cols)
                        + f""" from pos_repair_archive a, jsonb_populate_record(null::{t}, a.data) o
                               where a.repair=$1 and a.source_table=$2 and x.id=o.id""", repair, t)
    await c.execute("delete from pos_repair_archive where repair=$1", repair)
    return repair


async def fingerprint(c, org):
    out = {}
    for t in ORDER + list(CHANGED):
        cols = f"jsonb_build_object({','.join(repr(k)+',t.'+k for k in ['id']+CHANGED[t])})" if t in CHANGED else "to_jsonb(t)"
        own = "org_id=$1"
        out[t] = await c.fetchval(f"select md5(coalesce(string_agg(md5(({cols})::text), '' order by md5(({cols})::text)),'')) from {t} t where {own}", org)
    return out


async def main():
    args = [a for a in sys.argv[1:] if a != "--apply"]
    apply = "--apply" in sys.argv
    if len(args) < 2 or args[0] not in ("store", "orphan", "undo"):
        raise SystemExit(__doc__)
    work = {"store": store, "orphan": orphan, "undo": undo}[args[0]]
    c = await asyncpg.connect(settings.database_url, statement_cache_size=0, command_timeout=120)
    try:
        tx = c.transaction()
        await tx.start()
        done = False
        try:
            org = None if args[0] == "undo" else await c.fetchval("select org_id from pos_connections where id=$1", args[1])
            before = await fingerprint(c, org) if org else None
            repair = await work(c, *args[1:])
            if apply:
                await tx.commit()
                done = True
                print("applied:", repair)
            elif org:
                await undo(c, repair)
                after = await fingerprint(c, org)
                print("rehearsed and undone:", "every table is exactly as it was" if after == before
                      else f"DIFFERENT AFTER UNDO: {[t for t in after if after[t] != before[t]]}")
        finally:
            if not done:
                await tx.rollback()
                print("rolled back; nothing was changed")
    finally:
        await c.close()


if __name__ == "__main__":
    asyncio.run(main())
