import asyncio
import datetime as dt

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel

from .. import db, paging
from ..auth import Ctx, require
from ..services import cashier
from ..services import insights as I
from ..services import salesnet as N
from ..services.branches import split_unassigned

router = APIRouter(prefix="/ws", tags=["workspace"])


@router.get("/sales")
async def sales(q: str | None = None, branch_id: str | None = None, status: str | None = None, payment: str | None = None,
                start: dt.date | None = None, end: dt.date | None = None, offset: int = 0, limit: int = paging.PAGE,
                customer_id: str | None = None, ctx: Ctx = Depends(require("view_sales"))):
    where, args = ["s.org_id=$1"], [ctx.org_id]

    def add(cond, v):
        args.append(v)
        where.append(cond.replace("?", f"${len(args)}"))
    if branch_id:
        add("s.branch_id=?", branch_id)
    if customer_id:
        add("s.customer_id=?", customer_id)
    if status:
        add("s.status=?", status)
    if payment:
        add("s.payment_method=?", payment)
    if start:
        add("amman_date(s.sold_at) >= ?::date", start)
    if end:
        add("amman_date(s.sold_at) <= ?::date", end)
    if q:
        add("(s.invoice_number ilike ? or c.full_name ilike ? or e.full_name ilike ?)", paging.like(q))
    w = " and ".join(where)
    start_at, size = paging.bounds(offset, limit)
    named = "left join customers c on c.id=s.customer_id left join employees e on e.id=s.employee_id" if q else ""
    total, items = await asyncio.gather(
        db.fetchval(f"select count(*) from sales s {named} where {w}", *args),
        db.fetch(f"""select s.id, s.invoice_number, s.sold_at, {N.COLLECTED} total, {N.NET_SALE}*{N.SIGN} net, {N.SALE_DISCOUNT} discount, s.tax + s.charges_tax tax,
            s.shipping, s.fees, s.payment_method, s.status, b.name branch, b.name_ar branch_ar,
            e.full_name cashier, e.full_name_ar cashier_ar, c.full_name customer, c.full_name_ar customer_ar,
            (select count(*) from sale_items si where si.sale_id=s.id) items
        from sales s left join branches b on b.id=s.branch_id left join employees e on e.id=s.employee_id left join customers c on c.id=s.customer_id
        where {w} order by s.sold_at desc, s.id offset {start_at} limit {size}""", *args))
    return {"total": total, "items": items}


@router.get("/sales/{sale_id}")
async def sale(sale_id: str, ctx: Ctx = Depends(require("view_sales"))):
    s = await db.fetchrow(f"""select s.*, {N.NET_SALE} net, {N.SALE_DISCOUNT} discounts, {N.COLLECTED} collected,
            pc.provider_code source, coalesce(pc.display_name, '') source_name, b.name branch, e.full_name cashier, c.full_name customer, c.phone customer_phone from sales s
        left join branches b on b.id=s.branch_id left join employees e on e.id=s.employee_id left join customers c on c.id=s.customer_id
        left join pos_connections pc on pc.id=s.pos_connection_id
        where s.id=$1 and s.org_id=$2""", sale_id, ctx.org_id)
    if not s:
        raise HTTPException(404)
    s["lines"] = await db.fetch("""select si.*, p.name, p.name_ar from sale_items si left join products p on p.id=si.product_id where si.sale_id=$1""", sale_id)
    s["payments"] = await db.fetch("""select method, sum(abs(amount)) amount from pos_sale_payments
        where sale_id=$1 and org_id=$2 and method is not null group by 1 order by 2 desc""", sale_id, ctx.org_id) if s["payment_method"] == "mixed" else []
    return s if ctx.can("view_finance") else cashier.sale(s)


SOLD_30 = f"""select si.product_id, sum(si.quantity*{N.SIGN}) q30, sum({N.NET_LINE}*{N.SIGN}) rev30,
                             sum({N.LINE_PROFIT}*{N.SIGN}) gp30, {N.LINE_MARGIN} margin30
                      from sale_items si join sales s on s.id=si.sale_id
                      join {N.line_gross(within="amman_date(gs.sold_at) > $2::date - 30")} lg on lg.sale_id=si.sale_id
                      where s.org_id=$1 and {N.COUNTED} and amman_date(s.sold_at) > $2::date - 30"""


@db.cached(180)
async def product_rows(org_id: str) -> dict:
    end = await I.window_end(org_id)
    rows, month_known, cats = await asyncio.gather(db.fetch(f"""
        with sold as ({SOLD_30} group by 1),
             st as (select product_id, sum(quantity) stock from inventory_levels where org_id=$1 group by 1),
             ex as (select product_id, min(expiry_date) next_expiry from inventory_batches ib where ib.org_id=$1 and {N.BATCH_LEFT} > 0 group by 1)
        select p.id, p.sku, p.barcode, p.name, p.name_ar, p.brand, p.size, p.cost, p.price, p.tax_rate, p.reorder_level, p.is_perishable, p.is_active,
               c.id category_id, c.name category, c.name_ar category_ar, p.supplier_id, su.name supplier, su.name_ar supplier_ar,
               coalesce(st.stock,0) stock, st.product_id is not null stock_known, coalesce(sold.q30,0) sold30, coalesce(sold.rev30,0) revenue30, case when sold.product_id is null then 0 else sold.gp30 end profit30, ex.next_expiry,
               case when sold.margin30 is not null then round(sold.margin30, 1)
                    when p.price > 0 and p.cost > 0 then round(100 - 100*p.cost/{N.PRICE_NET}, 1) end margin,
               sold.margin30 is not null margin_realised, coalesce(p.cost,0) > 0 cost_known
        from products p left join categories c on c.id=p.category_id left join suppliers su on su.id=p.supplier_id
        left join sold on sold.product_id=p.id left join st on st.product_id=p.id left join ex on ex.product_id=p.id
        where p.org_id=$1 order by revenue30 desc, p.name, p.id""", org_id, end),
        db.fetchval("select exists(select 1 from sales where org_id=$1 and amman_date(sold_at) <= $2::date - 29)", org_id, end),
        db.fetch("select id, name, name_ar from categories where org_id=$1 order by name", org_id))
    for r in rows:
        r["dead"] = bool(month_known and r["stock"] > 0 and r["sold30"] <= 0.5)
    return {"rows": rows, "categories": cats}


def _below_cost(r: dict) -> bool:
    return (r["price"] or 0) > 0 and (r["cost"] or 0) > r["price"] / (1 + (r["tax_rate"] or 0) / 100)


def _low_stock(r: dict) -> bool:
    return bool(r["stock_known"] and r["stock"] <= r["reorder_level"])


def _dead(r: dict) -> bool:
    return r["dead"]


def _expiring(r: dict) -> bool:
    return bool(r["next_expiry"]) and dt.date.fromisoformat(r["next_expiry"]) <= I.today() + dt.timedelta(days=14)


PRODUCT_FILTERS = {"below_cost": _below_cost, "low_stock": _low_stock, "dead": _dead, "expiring": _expiring}


def _shelf(rows: list[dict]) -> dict:
    kept = [r for r in rows if r["stock_known"]]

    def worth(rs):
        return round(sum(max(0, r["stock"]) * (r["cost"] or 0) for r in rs), 3)
    return {"value": worth(kept), "stuck": worth([r for r in kept if r["dead"]]), "untracked": len(rows) - len(kept),
            "uncosted": sum(1 for r in kept if not r.get("cost_known", True) and r["stock"] > 0)}


@router.get("/products")
async def products(q: str | None = None, category_id: str | None = None, filter: str | None = None, ctx: Ctx = Depends(require("view_sales")),
                   supplier_id: str | None = None, offset: int = 0, limit: int = paging.PAGE):
    finance = ctx.can("view_finance")
    if (filter == "below_cost" or supplier_id) and not finance:
        raise HTTPException(403, f"Your role ({ctx.role}) cannot do this")
    data = await product_rows(ctx.org_id)
    every = rows = data["rows"]
    if q:
        ql = q.lower()
        rows = [r for r in rows if ql in (r["name"] or "").lower() or ql in (r["name_ar"] or "") or ql in (r["sku"] or "").lower() or ql in (r["barcode"] or "")]
    if category_id:
        rows = [r for r in rows if r["category_id"] == category_id]
    if supplier_id:
        rows = [r for r in rows if r["supplier_id"] == supplier_id]
    if filter in PRODUCT_FILTERS:
        rows = [r for r in rows if PRODUCT_FILTERS[filter](r)]
    page = paging.cut(rows, offset, limit)
    counts = {k: sum(1 for r in every if f(r)) for k, f in PRODUCT_FILTERS.items() if finance or k != "below_cost"}
    if not finance:
        return {"items": cashier.pick_all(page["items"], cashier.PRODUCT_ROW), "total": page["total"], "categories": data["categories"], "counts": counts}
    return {**page, "categories": data["categories"], "counts": counts, "shelf": _shelf(every)}


@router.get("/products/{pid}")
async def product(pid: str, ctx: Ctx = Depends(require("view_sales"))):
    p = await db.fetchrow("""select p.*, c.name category, c.name_ar category_ar, su.name supplier, su.id supplier_id from products p
        left join categories c on c.id=p.category_id left join suppliers su on su.id=p.supplier_id where p.id=$1 and p.org_id=$2""", pid, ctx.org_id)
    if not p:
        raise HTTPException(404)
    end = await I.window_end(ctx.org_id)
    has_it = "gs.id in (select x.sale_id from sale_items x where x.product_id=$1)"
    p["stock"], p["batches"], p["weekly"], sold = await asyncio.gather(
        db.fetch("""select b.name branch, b.name_ar branch_ar, il.quantity from inventory_levels il join branches b on b.id=il.branch_id where il.product_id=$1""", pid),
        db.fetch(f"""select b.name branch, b.name_ar branch_ar, {N.BATCH_LEFT} quantity, ib.expiry_date from inventory_batches ib join branches b on b.id=ib.branch_id where ib.product_id=$1 and {N.BATCH_LEFT} > 0 order by expiry_date""", pid),
        db.fetch(f"""select date_trunc('week', amman_date(s.sold_at))::date w, sum(si.quantity*{N.SIGN}) q, sum({N.NET_LINE}*{N.SIGN}) rev,
        avg(si.unit_cost) filter (where s.status='completed' and {N.KNOWN_COST}) cost, avg({N.UNIT_NET}) filter (where s.status='completed') price
        from sale_items si join sales s on s.id=si.sale_id join {N.line_gross("$2", has_it)} lg on lg.sale_id=si.sale_id
        where si.product_id=$1 and s.org_id=$2 and {N.COUNTED} group by 1 order by 1""", pid, ctx.org_id),
        db.fetchrow(f"{SOLD_30} and si.product_id=$3 group by 1", ctx.org_id, end, pid))
    sold = sold or {}
    p["window"] = {"start": (end - dt.timedelta(days=29)).isoformat(), "end": end.isoformat(), "days": 30}
    p["sold30"], p["revenue30"] = sold.get("q30") or 0, sold.get("rev30") or 0
    p["profit30"], p["margin30"] = sold.get("gp30") if sold else 0, sold.get("margin30")
    p["cost_known"] = bool(p["cost"])
    if not ctx.can("view_finance"):
        return cashier.product(p)
    p["aliases"], p["forecast"] = await asyncio.gather(
        db.fetch("select alias, source from product_aliases where product_id=$1", pid),
        I.forecast(ctx.org_id, product_id=pid, horizon=60))
    return p


class ProductPatch(BaseModel):
    price: float | None = None
    cost: float | None = None
    reorder_level: int | None = None
    is_active: bool | None = None


@router.patch("/products/{pid}")
async def patch_product(pid: str, p: ProductPatch, ctx: Ctx = Depends(require("manage_inventory"))):
    data = {k: v for k, v in p.model_dump().items() if v is not None}
    if data:
        sets = ", ".join(f"{k}=${i + 3}" for i, k in enumerate(data))
        await db.execute(f"update products set {sets} where id=$1 and org_id=$2", pid, ctx.org_id, *data.values())
        db.cache_clear()
        await db.audit(ctx.org_id, ctx.user.id, "product.updated", "product", pid, data)
    return {"ok": True}


@router.get("/customers")
async def customers(q: str | None = None, segment: str | None = None, offset: int = 0, limit: int = paging.PAGE,
                    ctx: Ctx = Depends(require("view_sales"))):
    data = await I.rfm(ctx.org_id)
    items = data["customers"]
    if segment:
        items = [c for c in items if c["segment"] == segment]
    if q:
        ql = q.lower()
        items = [c for c in items if ql in (c["full_name"] or "").lower() or ql in (c["full_name_ar"] or "") or ql in (c["phone"] or "")]
    return {"segments": data["segments"], **paging.cut(items, offset, limit)}


@router.get("/customers/{cid}")
async def customer(cid: str, ctx: Ctx = Depends(require("view_sales"))):
    c = await db.fetchrow("select * from customers where id=$1 and org_id=$2", cid, ctx.org_id)
    if not c:
        raise HTTPException(404)
    c["favorites"], c["monthly"], c["first_visit"], known = await asyncio.gather(
        db.fetch(f"""select p.name, p.name_ar, sum(si.quantity*{N.SIGN}) q, sum({N.NET_LINE}*{N.SIGN}) rev from sale_items si join sales s on s.id=si.sale_id
        join {N.line_gross("$2", "gs.customer_id=$1")} lg on lg.sale_id=si.sale_id
        join products p on p.id=si.product_id where s.org_id=$2 and s.customer_id=$1 and {N.COUNTED} group by 1,2 order by q desc limit 8""", cid, ctx.org_id),
        db.fetch(f"""select to_char(date_trunc('month', amman_date(s.sold_at)),'YYYY-MM') m, sum({N.NET_SALE}*{N.SIGN}) rev,
        count(*) filter (where s.status='completed') n from sales s
        where s.customer_id=$1 and {N.COUNTED} group by 1 order by 1""", cid),
        db.fetchval("select min(amman_date(sold_at)) from sales where customer_id=$1 and status='completed'", cid),
        I.rfm(ctx.org_id))
    row = next((r for r in known["customers"] if str(r["id"]) == str(c["id"])), None)
    c["standing"] = row and {
        **{k: row[k] for k in ("segment", "recency_days", "freq", "monetary", "lifetime", "lifetime_tx", "last_visit")},
        **next(({"segment_en": g["en"], "segment_ar": g["ar"]} for g in known["segments"] if g["key"] == row["segment"]), {})}
    return c if ctx.can("view_finance") else cashier.customer(c)


_TERMS_NOT_GIVEN = 30


def _given_terms(s: dict) -> dict:
    if s["payment_terms_days"] == _TERMS_NOT_GIVEN:
        s["payment_terms_days"] = None
    return s


@router.get("/suppliers")
async def suppliers(ctx: Ctx = Depends(require("view_finance"))):
    rows = await db.fetch("""select su.*, (select count(*) from products p where p.supplier_id=su.id) products,
            (select coalesce(sum(total),0) from purchases pu where pu.supplier_id=su.id and pu.ordered_at > now() - interval '90 days') spend90,
            (select max(ordered_at) from purchases pu where pu.supplier_id=su.id) last_order,
            (select count(*) from purchases pu where pu.supplier_id=su.id and pu.status in ('sent','draft')) open_orders
        from suppliers su where su.org_id=$1 order by spend90 desc""", ctx.org_id)
    return [_given_terms(s) for s in rows]


@router.get("/suppliers/{sid}")
async def supplier(sid: str, ctx: Ctx = Depends(require("view_finance"))):
    s = await db.fetchrow("select * from suppliers where id=$1 and org_id=$2", sid, ctx.org_id)
    if not s:
        raise HTTPException(404)
    _given_terms(s)
    s["cost_trend"], orders, s["products"] = await asyncio.gather(
        db.fetch("""select date_trunc('month', pu.ordered_at)::date m, sum(pi.line_total)/nullif(sum(pi.quantity),0) avg_cost
        from purchase_items pi join purchases pu on pu.id=pi.purchase_id where pu.supplier_id=$1 group by 1 order by 1""", sid),
        db.fetchrow("""select coalesce(sum(total) filter (where status<>'cancelled'),0) spent, count(*) filter (where status in ('sent','draft')) open_orders,
        avg(extract(epoch from received_at - ordered_at)/86400) filter (where received_at <> ordered_at) lead_days
        from purchases where supplier_id=$1""", sid),
        db.fetchval("select count(*) from products where supplier_id=$1", sid))
    return {**s, **(orders or {})}


@router.get("/employees")
async def employees(days: int = 30, ctx: Ctx = Depends(require("view_finance"))):
    return await I.employees_perf(ctx.org_id, max(7, min(days, 365)))


@router.get("/branches")
async def branches(ctx: Ctx = Depends(require("view_finance"))):
    end = await I.window_end(ctx.org_id)
    rows = await db.fetch(f"""
        select b.id, b.name, b.name_ar, b.city, b.area, b.lat, b.lng, b.opened_at,
          coalesce(sum({N.NET_SALE}*{N.SIGN}) filter (where amman_date(s.sold_at) > $2::date - 30),0) revenue30,
          coalesce(sum({N.NET_SALE}) filter (where s.status='completed' and amman_date(s.sold_at) > $2::date - 30),0) gross30,
          count(s.*) filter (where s.status='completed' and amman_date(s.sold_at) > $2::date - 30) tx30,
          coalesce(sum({N.NET_SALE}*{N.SIGN}) filter (where amman_date(s.sold_at) between $2::date - 59 and $2::date - 30),0) prev30,
          coalesce(sum({N.SALE_DISCOUNT}) filter (where s.status='completed' and amman_date(s.sold_at) > $2::date - 30),0) disc30,
          (select count(*) from employees e where e.branch_id=b.id) staff,
          (select coalesce(sum(il.quantity*p.cost),0) from inventory_levels il join products p on p.id=il.product_id where il.branch_id=b.id) stock_value,
          (select count(*) from inventory_levels il where il.branch_id=b.id and il.quantity<>0) stock_items,
          (exists(select 1 from sales x where x.branch_id=b.id) or exists(select 1 from employees e where e.branch_id=b.id)) used
        from branches b left join sales s on s.branch_id=b.id and {N.COUNTED} and amman_date(s.sold_at) > $2::date - 60
        where b.org_id=$1 group by b.id order by revenue30 desc""", ctx.org_id, end)
    rows, hidden = split_unassigned(rows)
    margins, trend = await asyncio.gather(db.fetch(f"""select s.branch_id, {N.LINE_MARGIN} margin
        from sale_items si join sales s on s.id=si.sale_id join {N.line_gross(within="amman_date(gs.sold_at) > $2::date - 30")} lg on lg.sale_id=si.sale_id
        where s.org_id=$1 and {N.COUNTED} and amman_date(s.sold_at) > $2::date - 30 group by 1""", ctx.org_id, end),
        db.fetch(f"""select b.name, date_trunc('week', amman_date(s.sold_at))::date w, sum({N.NET_SALE}*{N.SIGN}) rev from sales s join branches b on b.id=s.branch_id
        where s.org_id=$1 and {N.COUNTED} and amman_date(s.sold_at) > $2::date - 120 group by 1,2 order by 2""", ctx.org_id, end))
    margins = {str(m["branch_id"]): m["margin"] for m in margins}
    for r in rows:
        r["basket"] = round(r["gross30"] / r["tx30"], 3) if r["tx30"] else 0
        r["growth"] = I._growth(r["revenue30"], r["prev30"])
        m = margins.get(str(r["id"]))
        r["margin"] = None if m is None else round(m, 1)
    unassigned = [{"id": b["id"], "stock_value": b["stock_value"], "stock_items": b["stock_items"]}
                  for b in hidden if b["stock_items"]]
    return {"items": rows, "trend": trend, "unassigned": unassigned}


@router.get("/purchases")
async def purchases(status: str | None = None, supplier_id: str | None = None, offset: int = 0, limit: int = paging.PAGE,
                    ctx: Ctx = Depends(require("view_finance"))):
    args = [ctx.org_id]
    w = "pu.org_id=$1"
    if status:
        args.append(status)
        w += f" and pu.status=${len(args)}"
    if supplier_id:
        args.append(supplier_id)
        w += f" and pu.supplier_id=${len(args)}"
    start, size = paging.bounds(offset, limit)
    total, items = await asyncio.gather(
        db.fetchval(f"select count(*) from purchases pu where {w}", *args),
        db.fetch(f"""select pu.id, pu.po_number, pu.ordered_at, pu.received_at, pu.status, pu.total, pu.emailed_at, su.name supplier, su.name_ar supplier_ar,
        b.name branch, b.name_ar branch_ar, (select count(*) from purchase_items pi where pi.purchase_id=pu.id) lines
        from purchases pu left join suppliers su on su.id=pu.supplier_id left join branches b on b.id=pu.branch_id
        where {w} order by pu.ordered_at desc, pu.id offset {start} limit {size}""", *args))
    return {"total": total, "items": items}
