from __future__ import annotations

import datetime as dt
import re
import secrets
from decimal import Decimal
from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator

from ... import db
from ...cleaning.arabic import clean_text, match_key
from ..orders import clean_phone
from . import identity, model, pipeline

MAIN = "main"
MOST_LINES = 200


class Refused(Exception):
    def __init__(self, status: int, message: str):
        super().__init__(message)
        self.status = status


Amount = Annotated[Decimal, Field(ge=0, le=Decimal("9999999"), max_digits=12, decimal_places=4)]
Count = Annotated[Decimal, Field(gt=0, le=Decimal("999999"), max_digits=12, decimal_places=4)]


class Incoming(BaseModel):
    model_config = ConfigDict(extra="ignore", str_strip_whitespace=True, coerce_numbers_to_str=True)


class Item(Incoming):
    id: str | None = Field(None, max_length=120)
    sku: str | None = Field(None, max_length=120)
    barcode: str | None = Field(None, max_length=60)
    name: str = Field(min_length=1, max_length=200)
    quantity: Count
    price: Amount
    cost: Amount | None = None
    discount: Amount = Decimal(0)


class Buyer(Incoming):
    name: str | None = Field(None, max_length=160)
    phone: str | None = Field(None, max_length=40)
    email: str | None = Field(None, max_length=200)


class Order(Incoming):
    id: str = Field(min_length=1, max_length=120)
    number: str | None = Field(None, max_length=60)
    created_at: dt.datetime | None = None
    refunded_at: dt.datetime | None = None
    status: Literal["paid", "cancelled", "refunded"] = "paid"
    payment: Literal["cash", "card", "cliq", "wallet", "online", "other"] = "online"
    customer: Buyer | None = None
    items: list[Item] = Field(min_length=1, max_length=MOST_LINES)
    discount: Amount = Decimal(0)
    tax: Amount = Decimal(0)
    shipping: Amount = Decimal(0)

    @field_validator("created_at", "refunded_at")
    @classmethod
    def sensible(cls, value):
        if value is None:
            return None
        at = model._to_utc(value)
        now = dt.datetime.now(dt.timezone.utc)
        if at.year < 2000 or at > now + dt.timedelta(days=1):
            raise ValueError("the date is not between the year 2000 and today")
        return at


class Invoice(Order):
    payment: Literal["cash", "card", "cliq", "wallet", "online", "other"] = "other"
    returned: bool = False
    tax_included: bool = False
    branch: str | None = None
    branch_id: str | None = None
    cashier: str | None = Field(None, max_length=120)
    version: str = ""


async def open_connection(c, org_id, user_id, provider: str, name: str, branch_id, config: dict) -> str:
    await c.execute("select pg_advisory_xact_lock(hashtextextended($1, 36))", str(org_id))
    if not await c.fetchval("select 1 from branches where id=$1 and org_id=$2", branch_id, org_id):
        raise LookupError
    config = {**config, "branch_map": {MAIN: str(branch_id)}, "store_names": {MAIN: name}}
    removed = await c.fetchval(
        """update pos_connections set status='connected', removed_at=null, last_error=null, display_name=$3,
                  config=coalesce(config,'{}'::jsonb) || $4::jsonb, updated_at=now()
           where id=(select id from pos_connections where org_id=$1 and provider_code=$2 and removed_at is not null
                      order by removed_at desc limit 1) returning id""", org_id, provider, name, config)
    return str(removed or await c.fetchval(
        """insert into pos_connections(org_id,provider_code,account_ref,display_name,status,config,created_by)
           values($1,$2,$3,$4,'connected',$5,$6) returning id""",
        org_id, provider, secrets.token_hex(8), name, config, user_id))


async def forget_deleted(c, org_id, connection_id) -> None:
    """What was deleted from Idrak is no longer remembered as received, so it can come back when it is sent again."""
    await c.execute(
        """delete from pos_source_records r where r.connection_id=$1 and r.org_id=$2 and r.entity='sales'
             and not exists (select 1 from sales s where s.org_id=r.org_id and s.id=nullif(r.internal_id::text,'')::uuid)""", connection_id, org_id)
    await c.execute(
        """delete from pos_entity_map m where m.connection_id=$1 and m.org_id=$2
             and (m.kind='product' and not exists (select 1 from products p where p.id=m.internal_id and p.org_id=m.org_id)
               or m.kind='customer' and not exists (select 1 from customers t where t.id=m.internal_id and t.org_id=m.org_id))""", connection_id, org_id)


def reference(item) -> model.ProductRef:
    name = clean_text(item.name) or item.name
    return model.ProductRef(
        name=name, sku=item.sku or None, barcode=item.barcode or None, name_ar=getattr(item, "name_ar", None),
        category=getattr(item, "category", None),
        external_id=item.id or item.sku or item.barcode or f"name:{match_key(name)}"[:200])


async def know_products(c, conn: dict, refs: list[model.ProductRef]) -> None:
    for ref in {r.external_id: r for r in refs}.values():
        await c.execute(
            """insert into pos_entity_map(org_id,connection_id,kind,external_id,internal_id)
               select $1,$2,'product',$3,(array_agg(p.id))[1] from products p
                where p.org_id=$1 and lower($4) in (lower(p.name), lower(p.name_ar))
                  and not exists (select 1 from products q where q.org_id=$1 and (q.barcode=$5 or lower(q.sku)=lower($6)))
               having count(*)=1
               on conflict do nothing""",
            conn["org_id"], conn["id"], ref.external_id, ref.name, identity.barcode(ref.barcode), ref.sku)


def _buyer_reference(buyer: Buyer | None) -> str | None:
    if not buyer:
        return None
    phone = clean_phone(buyer.phone)
    return re.sub(r"\D", "", phone)[-9:] if phone else (buyer.email or "").lower() or None


async def _know_buyer(c, conn: dict, buyer: Buyer | None, at: dt.datetime) -> None:
    ref = _buyer_reference(buyer)
    if not ref or await c.fetchval(
            """select 1 from pos_entity_map m join customers t on t.id=m.internal_id and t.org_id=m.org_id
               where m.connection_id=$1 and m.kind='customer' and m.external_id=$2""", conn["id"], ref):
        return
    org, phone, email = conn["org_id"], clean_phone(buyer.phone), (buyer.email or "").lower() or None
    found = await c.fetchval(
        """select id from customers where org_id=$1
             and (($2::text is not null and right(regexp_replace(phone,'\\D','','g'), 9)=$2) or lower(email)=$3)
           order by created_at limit 1""", org, ref if phone else None, email)
    if not found:
        name = clean_text(buyer.name or "") or phone or email
        arabic = name if re.search("[\u0600-\u06ff]", name) else None
        found = await c.fetchval(
            """insert into customers(org_id,full_name,full_name_ar,phone,email,first_seen)
               values($1,$2,$3,$4,$5,amman_date($6)) returning id""", org, name, arabic, phone, email, at)
    await c.execute(
        """insert into pos_entity_map(org_id,connection_id,kind,external_id,internal_id) values($1,$2,'customer',$3,$4)
           on conflict (connection_id,kind,external_id) do update set internal_id=excluded.internal_id""",
        org, conn["id"], ref, found)


def _sale(order: Order, at: dt.datetime, *, returned: bool = False) -> model.Sale:
    lines = [model.SaleLine(product=reference(i), quantity=i.quantity, unit_price=i.price, discount=i.discount,
                            unit_cost=i.cost or Decimal(0), cost_known=i.cost is not None) for i in order.items]
    number = order.number or order.id
    undone = returned and order.status == "refunded"
    return model.Sale(
        external_id=f"{order.id}:refund" if undone else order.id, invoice_number=f"{number}-R" if undone else number,
        occurred_at=(order.refunded_at or at) if undone else at, lines=lines, store_id=getattr(order, "branch_id", None) or MAIN,
        cashier=getattr(order, "cashier", None), customer_external_id=_buyer_reference(order.customer),
        payment_method=order.payment, discount=order.discount, tax=order.tax, tax_included=getattr(order, "tax_included", False),
        shipping=order.shipping, status="returned" if returned else "completed")


async def _times(conn: dict, orders: list[Order]) -> dict[str, dt.datetime]:
    now = dt.datetime.now(dt.timezone.utc)
    known = {r["external_id"]: r["sold_at"] for r in await db.fetch(
        """select r.external_id, s.sold_at from pos_source_records r join sales s on s.id::text=r.internal_id::text and s.org_id=r.org_id
           where r.org_id=$1 and r.provider_code=$2 and r.account_ref=$3 and r.entity='sales' and r.external_id=any($4::text[])""",
        conn["org_id"], conn["provider_code"], conn["account_ref"], [o.id for o in orders])}
    return {o.id: o.created_at or known.get(o.id) or now for o in orders}


def _events(order: Order, at: dt.datetime) -> list[model.Event]:
    version = getattr(order, "version", "")
    if getattr(order, "returned", False):
        return [model.Event(type=model.EVENT_REFUND, external_id=order.id, occurred_at=at, payload=_sale(order, at, returned=True), version=version)]
    kind = model.EVENT_SALE_VOID if order.status == "cancelled" else model.EVENT_SALE
    out = [model.Event(type=kind, external_id=order.id, occurred_at=at, payload=_sale(order, at), version=version)]
    if order.status == "refunded":
        undone = _sale(order, at, returned=True)
        out.append(model.Event(type=model.EVENT_REFUND, external_id=undone.external_id, occurred_at=undone.occurred_at, payload=undone, version=version))
    return out


async def _changed(conn: dict, events: list[model.Event]) -> list[model.Event]:
    stored = {r["external_id"]: r["content_hash"] for r in await db.fetch(
        """select external_id, content_hash from pos_source_records
           where org_id=$1 and provider_code=$2 and account_ref=$3 and entity='sales' and external_id=any($4::text[])""",
        conn["org_id"], conn["provider_code"], conn["account_ref"], [e.external_id for e in events])}
    return [e for e in events if stored.get(e.external_id) != e.content_hash()]


async def take_orders(conn: dict, orders: list[Order], most: int | None = None) -> dict:
    orders = list({o.id: o for o in orders}.values())
    for o in orders:
        if sum((i.quantity * i.price - i.discount for i in o.items), Decimal(0)) < o.discount:
            raise Refused(422, f"Order {o.id}: the discount is larger than the order")
    times = await _times(conn, orders)
    owner = {e.external_id: o for o in orders for e in _events(o, times[o.id])}
    events = await _changed(conn, [e for o in orders for e in _events(o, times[o.id])])
    unchanged = len(owner) - len(events)
    now, later = events[:most], events[most:] if most else []
    touched = list({owner[e.external_id].id: owner[e.external_id] for e in now}.values())
    async with db.transaction() as c:
        await c.execute("select pg_advisory_xact_lock(hashtextextended($1, 37))", str(conn["org_id"]))
        await know_products(c, conn, [reference(i) for o in touched for i in o.items])
        for o in touched:
            await _know_buyer(c, conn, o.customer, times[o.id])
    counts = await save(conn, now)
    counts["skipped"] += unchanged
    await db.execute(
        """update sale_items i set unit_cost=p.cost, cost_known=true
             from pos_source_records r, products p
            where r.org_id=$1 and r.provider_code=$2 and r.account_ref=$3 and r.entity='sales' and r.external_id=any($4::text[])
              and i.org_id=$1 and i.sale_id::text=r.internal_id::text and not i.cost_known
              and p.id=i.product_id and p.org_id=$1 and p.cost > 0""",
        conn["org_id"], conn["provider_code"], conn["account_ref"], [e.external_id for e in now])
    db.cache_clear()
    return {**await answer(conn, counts, {key: o.id for key, o in owner.items()}), "left": len(later)}


async def save(conn: dict, events: list) -> dict:
    counts = await pipeline.apply_events(str(conn["org_id"]), conn, events, catalogue=True, audit="pos.sync", trigger="webhook")
    await db.execute(
        """update pos_connections set last_sync_at=now(), last_success_at=now(), sync_count=sync_count+1, updated_at=now()
           where id=$1 and org_id=$2""", conn["id"], conn["org_id"])
    return counts


WORDS = {
    "ambiguous_barcode": ("Two products in Idrak have this barcode", "في صنفين بإدراك إلهم نفس الباركود"),
    "ambiguous_sku": ("Two products in Idrak have this SKU", "في صنفين بإدراك إلهم نفس الرمز"),
    "barcode_mismatch": ("This SKU belongs to a product with another barcode", "هالرمز لصنف باركوده مختلف"),
    "invalid_target": ("A product of this order was deleted from Idrak", "صنف من هالفاتورة انحذف من إدراك"),
    "invalid_branch": ("The branch chosen for this connection was deleted from Idrak", "الفرع المختار لهالربط انحذف من إدراك"),
}
OTHER = ("Could not be saved. It is waiting for review in Idrak", "ما انحفظت. ناطرة مراجعتك بإدراك")


async def answer(conn: dict, counts: dict, sent: dict[str, str]) -> dict:
    problems = await db.fetch(
        """select distinct on (external_id) external_id, error from pos_sync_errors
           where org_id=$1 and connection_id=$2 and status='open' and external_id=any($3::text[]) order by external_id, created_at desc""",
        conn["org_id"], conn["id"], list(sent)) if sent else []
    return {"ok": not problems, "new": counts["imported"], "updated": counts["updated"], "unchanged": counts["skipped"],
            "problems": [{"id": sent[p["external_id"]], "reason": dict(zip(("en", "ar"), WORDS.get(p["error"], OTHER)))} for p in problems]}
