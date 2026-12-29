import datetime as dt

from fastapi import HTTPException

from ... import db
from ...auth import Ctx
from .. import branches as branch_upkeep
from .. import columns
from .values import rowcount


async def _remove_staff_and_categories(c, org_id: str, run) -> dict[str, int]:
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
    return {"employees_removed": rowcount(staff), "categories_removed": rowcount(cats)}


async def _unlink_sales(c, org_id: str, upload_id) -> None:
    """A connected system that sent the same invoices may send them again once this file is gone."""
    await c.execute("""delete from pos_source_records r using sales s where s.upload_id=$1 and s.org_id=$2
                          and r.org_id=$2 and r.entity='sales' and r.internal_id::text=s.id::text""", upload_id, org_id)


async def _remove_purchases(c, org_id: str, run_stats: dict) -> int:
    ids = [i for i in (run_stats.get("purchase_ids") or []) if i]
    n = rowcount(await c.execute("delete from purchases where org_id=$1 and id = any($2::uuid[])", org_id, ids)) if ids else 0
    made = [s for s in (run_stats.get("suppliers_created") or []) if s]
    if made:
        await c.execute("""delete from suppliers s where s.org_id=$1 and s.name = any($2::text[])
                             and not exists (select 1 from purchases p where p.supplier_id=s.id)
                             and not exists (select 1 from products pr where pr.supplier_id=s.id)""", org_id, made)
    return n


def _unchanged(column: str, param: int = 4) -> str:
    return f"abs({column} - ${param}::numeric) < 0.0005"


def _old_new(entry) -> tuple:
    if len(entry) >= 3:
        return entry[0], entry[1], entry[2]
    return entry[0], entry[1], None


async def undo_run(run_id: str, ctx: Ctx):
    run = await db.fetchrow("select * from cleaning_runs where id=$1 and org_id=$2", run_id, ctx.org_id)
    if not run or not run["imported_at"]:
        raise HTTPException(409, "Nothing to undo")
    if run["reverted_at"]:
        raise HTTPException(409, "Already undone")
    st = run["stats"] or {}
    imported = st.get("import") or {}
    if imported.get("stock_levels") and "old_stock" not in st:
        raise HTTPException(409, {
            "code": "undo_unsafe",
            "en": "This import changed stock levels before Idrak started keeping what they were, "
                  "so they cannot be put back. The sales and items it added can be removed from the file's page.",
            "ar": "هذا الاستيراد غيّر كميات المخزون قبل ما إدراك يحفظ قيمها السابقة، فما بنقدر نرجّعها. "
                  "المبيعات والأصناف اللي أضافها بتنشال من صفحة الملف."})
    kept: dict[str, int] = {}
    async with db.transaction() as c:
        await _unlink_sales(c, ctx.org_id, run["upload_id"])
        n1 = await c.execute("delete from sales where upload_id=$1 and org_id=$2", run["upload_id"], ctx.org_id)
        held = await c.fetch("""select c2.id from customers c2 where c2.upload_id=$1 and c2.org_id=$2
                                and exists (select 1 from sales s where s.customer_id=c2.id)""",
                             run["upload_id"], ctx.org_id)
        if held:
            kept["customers"] = len(held)
            n2 = await c.execute("delete from customers where upload_id=$1 and org_id=$2 and not (id = any($3::uuid[]))",
                                 run["upload_id"], ctx.org_id, [r["id"] for r in held])
        else:
            n2 = await c.execute("delete from customers where upload_id=$1 and org_id=$2", run["upload_id"], ctx.org_id)
        for entry in reversed(st.get("old_costs", [])):
            pid, old, new = _old_new(entry)
            if new is None:
                await c.execute("update products set cost=$2 where id=$1 and org_id=$3", pid, old, ctx.org_id)
            else:
                await c.execute(f"update products set cost=$2 where id=$1 and org_id=$3 and {_unchanged('cost')}",
                                pid, old, ctx.org_id, new)
        for entry in reversed(st.get("old_prices", [])):
            pid, old, new = _old_new(entry)
            if new is None:
                await c.execute("update products set price=$2 where id=$1 and org_id=$3", pid, old, ctx.org_id)
            else:
                await c.execute(f"update products set price=$2 where id=$1 and org_id=$3 and {_unchanged('price')}",
                                pid, old, ctx.org_id, new)
        for pid, old, new in (_old_new(e) for e in reversed(st.get("old_reorder", []))):
            await c.execute("update products set reorder_level=$2 where id=$1 and org_id=$3"
                            + (" and reorder_level=$4" if new is not None else ""),
                            *( (pid, int(old), ctx.org_id, int(new)) if new is not None else (pid, int(old), ctx.org_id) ))
        for bid, pid, was, wrote in reversed(st.get("old_stock", [])):
            if was is None:
                await c.execute("delete from inventory_levels where org_id=$1 and branch_id=$2 and product_id=$3"
                                f" and {_unchanged('quantity', 4)}", ctx.org_id, bid, pid, wrote)
            else:
                await c.execute(f"""update inventory_levels set quantity=$4, updated_at=now()
                                   where org_id=$1 and branch_id=$2 and product_id=$3 and {_unchanged('quantity', 5)}""",
                                ctx.org_id, bid, pid, was, wrote)
        for bid, pid, day, qty in st.get("batches_written", []):
            await c.execute(f"""delete from inventory_batches where org_id=$1 and branch_id=$2 and product_id=$3
                               and expiry_date=$4 and {_unchanged('quantity', 5)}""",
                            ctx.org_id, bid, pid, dt.date.fromisoformat(day), qty)
        for bid, pid, day, qty, received in st.get("old_batches", []):
            await c.execute("""insert into inventory_batches(org_id,branch_id,product_id,quantity,expiry_date,received_at)
                               values($1,$2,$3,$4,$5,$6)""", ctx.org_id, bid, pid, qty, dt.date.fromisoformat(day),
                            dt.date.fromisoformat(received) if received else None)
        for pid, alias in st.get("aliases_added", []):
            await c.execute("delete from product_aliases where org_id=$1 and product_id=$2 and alias=$3 and source='import'",
                            ctx.org_id, pid, alias)
        stuck = rowcount(await c.execute("""delete from products p where p.upload_id=$1 and p.org_id=$2
                                             and not exists (select 1 from sale_items si where si.product_id=p.id)
                                             and not exists (select 1 from purchase_items pi where pi.product_id=p.id)""",
                                          run["upload_id"], ctx.org_id))
        left = await c.fetchval("select count(*) from products where upload_id=$1 and org_id=$2",
                                run["upload_id"], ctx.org_id)
        if left:
            kept["products"] = int(left)
        await _remove_purchases(c, ctx.org_id, st)
        made = await _remove_staff_and_categories(c, ctx.org_id, run)
        made["branches_removed"] = await branch_upkeep.remove_unused(c, ctx.org_id, st.get("branch_ids_created") or [])
        await c.execute("update cleaning_runs set status='reverted', reverted_at=now() where id=$1", run_id)
        await c.execute("update uploads set status='cleaned', imported_rows=0 where id=$1", run["upload_id"])
    db.cache_clear()
    await db.audit(ctx.org_id, ctx.user.id, "cleaning.undone", "upload", str(run["upload_id"]), {"kept": kept, **made})
    return {"ok": True, "sales_removed": rowcount(n1), "customers_removed": rowcount(n2),
            "products_removed": stuck, **made,
            "kept": kept}


def _same_name(a: str, b: str | None) -> bool:
    a, b = (" ".join((x or "").split()).casefold() for x in (a, b))
    return bool(a) and a == b


async def clear_all_data(ctx: Ctx, shop_name: str):
    if not shop_name.strip():  # a page opened before it asked for the name has no box to type it in
        raise HTTPException(422, {"en": "This page is out of date. Refresh it, then try again. Nothing was deleted.",
                                  "ar": "هالصفحة قديمة. اعمل refresh وجرّب مرة ثانية. ما انحذف إشي."})
    org = await db.fetchrow("select name, name_ar from organizations where id=$1", ctx.org_id)
    if not any(_same_name(shop_name, org[k]) for k in ("name", "name_ar")):
        raise HTTPException(422, {"en": "Type the name of your business exactly as it's shown.", "ar": "اكتب اسم محلّك زي ما هو ظاهر بالضبط."})
    async with db.transaction() as c:
        n_sales = await c.execute("delete from sales where org_id=$1", ctx.org_id)
        await c.execute("delete from purchase_items where org_id=$1", ctx.org_id)
        n_buy = await c.execute("delete from purchases where org_id=$1", ctx.org_id)
        n_cust = await c.execute("delete from customers where org_id=$1", ctx.org_id)
        n_prod = await c.execute("delete from products where org_id=$1", ctx.org_id)
        n_supp = await c.execute("delete from suppliers where org_id=$1", ctx.org_id)
        n_emp = await c.execute("delete from employees where org_id=$1", ctx.org_id)
        n_goals = await c.execute("delete from goals where org_id=$1", ctx.org_id)
        keep = await c.fetchval("select id from branches where org_id=$1 order by created_at limit 1", ctx.org_id)
        if keep:
            await c.execute("delete from branches where org_id=$1 and id<>$2", ctx.org_id, keep)
            await c.execute("update branches set name='Main branch', name_ar='الفرع الرئيسي' where id=$1", keep)
            await c.execute("""update pos_connections set config=jsonb_set(config, '{branch_map,main}', to_jsonb($2::text)), updated_at=now()
                                where org_id=$1 and config->'branch_map' ? 'main'""", ctx.org_id, str(keep))
        n_cat = await c.execute("delete from categories where org_id=$1", ctx.org_id)
        n_up = await c.execute("delete from uploads where org_id=$1", ctx.org_id)
        await c.execute("delete from import_batches where org_id=$1", ctx.org_id)
        await c.execute("delete from pos_entity_map where org_id=$1 and kind in ('product','customer')", ctx.org_id)
        # A till that is still connected would send its last weeks again: it is forgotten when it is disconnected.
        await c.execute("""delete from pos_source_records r where r.org_id=$1 and not (r.entity='sales' and exists (
                               select 1 from pos_connections p where p.id=r.connection_id and p.status<>'disconnected'
                                  and p.provider_code in ('loyverse','woocommerce')))""", ctx.org_id)
        for memory in ("pos_sync_errors", "pos_conflicts", "cleaning_rules", "mapping_fingerprints", "insights", "chat_sessions", "whatsapp_messages"):
            await c.execute(f"delete from {memory} where org_id=$1", ctx.org_id)
        await c.execute("delete from notifications where org_id=$1", ctx.org_id)
        await c.execute("delete from whatsapp_orders where org_id=$1", ctx.org_id)
        await c.execute("delete from report_shares where org_id=$1", ctx.org_id)
    db.cache_clear()
    counts = {"sales": rowcount(n_sales), "customers": rowcount(n_cust), "products": rowcount(n_prod),
              "employees": rowcount(n_emp), "goals": rowcount(n_goals), "categories": rowcount(n_cat),
              "uploads": rowcount(n_up), "purchases": rowcount(n_buy), "suppliers": rowcount(n_supp)}
    await db.audit(ctx.org_id, ctx.user.id, "org.cleared", "organization", ctx.org_id, counts)
    return {"ok": True, "deleted": counts}


async def delete_upload(upload_id: str, ctx: Ctx):
    exists = await db.fetchrow("select id, batch_id, columns, mapping from uploads where id=$1 and org_id=$2", upload_id, ctx.org_id)
    if not exists:
        raise HTTPException(404, "Upload not found")
    batch_id = exists["batch_id"]
    run = await db.fetchrow(
        "select id, stats from cleaning_runs where upload_id=$1 and org_id=$2 order by started_at desc limit 1",
        upload_id, ctx.org_id) or {"id": None, "stats": None}
    run_stats = run["stats"] or {}
    async with db.transaction() as c:
        await _unlink_sales(c, ctx.org_id, upload_id)
        sales_n = await c.execute("delete from sales where upload_id=$1 and org_id=$2", upload_id, ctx.org_id)
        await _remove_purchases(c, ctx.org_id, run_stats)
        cust_n = await c.execute("delete from customers where upload_id=$1 and org_id=$2", upload_id, ctx.org_id)
        prod_n = await c.execute(
            """delete from products p
               where p.upload_id=$1 and p.org_id=$2
                 and not exists (select 1 from sale_items si where si.product_id=p.id)
                 and not exists (select 1 from purchase_items pi where pi.product_id=p.id)""",
            upload_id, ctx.org_id)
        made = await _remove_staff_and_categories(c, ctx.org_id, run)
        br_n = await branch_upkeep.remove_unused(c, ctx.org_id, run_stats.get("branch_ids_created") or [])
        await c.execute("delete from uploads where id=$1 and org_id=$2", upload_id, ctx.org_id)
        if batch_id:
            left = await c.fetchval("select count(*) from uploads where batch_id=$1 and org_id=$2", batch_id, ctx.org_id)
            if not left:
                await c.execute("delete from import_batches where id=$1 and org_id=$2", batch_id, ctx.org_id)
    db.cache_clear()
    await columns.forget_memory(ctx.org_id, [exists["columns"] or []])
    counts = {"sales": rowcount(sales_n), "customers": rowcount(cust_n), "products": rowcount(prod_n),
              "branches": br_n, "employees": made["employees_removed"], "categories": made["categories_removed"]}
    await db.audit(ctx.org_id, ctx.user.id, "upload.deleted", "upload", upload_id, counts)
    return {"ok": True, "deleted": counts}


async def delete_batch(batch_id: str, ctx: Ctx):
    b = await db.fetchrow("select id from import_batches where id=$1 and org_id=$2", batch_id, ctx.org_id)
    if not b:
        raise HTTPException(404, "Batch not found")
    batch_uploads = await db.fetch("select id, columns from uploads where batch_id=$1 and org_id=$2", batch_id, ctx.org_id)
    ids = [str(r["id"]) for r in batch_uploads]
    totals = {"sales": 0, "customers": 0, "products": 0, "files": 0}
    for uid in ids:
        async with db.transaction() as c:
            await _unlink_sales(c, ctx.org_id, uid)
            s = await c.execute("delete from sales where upload_id=$1 and org_id=$2", uid, ctx.org_id)
            await _remove_purchases(c, ctx.org_id, await c.fetchval(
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
        totals["sales"] += rowcount(s)
        totals["customers"] += rowcount(cu)
        totals["products"] += rowcount(p)
        totals["files"] += 1
    async with db.transaction() as c:
        await c.execute("delete from import_batches where id=$1 and org_id=$2", batch_id, ctx.org_id)
    db.cache_clear()
    await columns.forget_memory(ctx.org_id, [r["columns"] or [] for r in batch_uploads])
    await db.audit(ctx.org_id, ctx.user.id, "batch.deleted", "batch", batch_id, totals)
    return {"ok": True, "deleted": totals}
