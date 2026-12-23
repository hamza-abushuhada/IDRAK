"""What a person is asked to decide, in the terms they know it by.

A record Connect cannot file safely is held back and reported, never guessed at.
That was only half of the job: the shop saw "inventory · 28d1e6a4:…" and two
buttons, neither of which answered the question, so the record stayed out for
good. Here each question carries the item's own name, code and price, the
products of the shop it is most likely to be, and an answer that settles it:
this is that product, it is a new one, or leave it out.

An answer is remembered under the source's own identifier for the item, so one
choice settles every held record that names it, now and later.
"""

from __future__ import annotations

from decimal import Decimal, InvalidOperation
from uuid import UUID

from rapidfuzz import fuzz, process

from ... import db
from .identity import barcode

LIMIT = 500
SUGGESTIONS = 3
LIKELY = 60            # below this a name is only a coincidence of letters


class NotPossible(ValueError):
    """The answer cannot be applied; the text is safe to show."""


def _dec(value) -> Decimal:
    try:
        return Decimal(str(value or 0))
    except InvalidOperation:
        return Decimal(0)


def item_of(event_type: str, body: dict, reference: str | None) -> dict | None:
    """The product the source was talking about, read from the refused record."""
    if event_type in ("inventory", "product"):
        ref, extra = body.get("product") or {}, {
            "price": body.get("price"),
            "stock": body.get("delta") if body.get("absolute") else None}
    else:
        lines = [l for l in body.get("lines") or [] if isinstance(l, dict)]
        if reference:
            lines = [l for l in lines if (l.get("product") or {}).get("external_id") == reference]
        elif len(lines) != 1:
            return None          # nothing says which of them it was
        if not lines:
            return None
        ref, extra = lines[0].get("product") or {}, {
            "price": lines[0].get("unit_price"), "stock": None}
    name = (ref.get("name") or "").strip()
    if not (name or ref.get("sku") or ref.get("barcode")):
        return None
    return {"name": name or None, "sku": ref.get("sku"), "barcode": ref.get("barcode"), **extra}


def suggest(item: dict, products: list[dict]) -> list[dict]:
    """The shop's own products this could be, best first, each with why."""
    code, sku = barcode(item.get("barcode")), (item.get("sku") or "").strip().lower()
    out, seen = [], set()

    def add(p, why):
        if p["id"] not in seen and len(out) < SUGGESTIONS:
            seen.add(p["id"])
            out.append({"id": str(p["id"]), "name": p["name"], "name_ar": p["name_ar"],
                        "sku": p["sku"], "price": p["price"], "why": why})
    for p in products:
        if code and barcode(p["barcode"]) == code:
            add(p, "barcode")
    for p in products:
        if sku and (p["sku"] or "").strip().lower() == sku:
            add(p, "sku")
    name = (item.get("name") or "").strip()
    if name:
        names = {(i, key): p[key] for i, p in enumerate(products) for key in ("name", "name_ar") if p[key]}
        for _, _, (i, _key) in process.extract(name, names, scorer=fuzz.token_set_ratio,
                                               processor=lambda v: str(v).lower(),
                                               score_cutoff=LIKELY, limit=SUGGESTIONS * 2):
            add(products[i], "name")
    return out


def _amount(body: dict) -> str | None:
    if body.get("adjustment") in (None, "") and not body.get("lines") and body.get("tax") in (None, ""):
        return None
    lines = sum((_dec(l.get("line_total")) for l in body.get("lines") or []), Decimal(0))
    return str(lines + _dec(body.get("adjustment")) - _dec(body.get("discount")) + _dec(body.get("tax"))
               + sum((_dec(v) for v in body.get("charges") or []), Decimal(0)))


def _describe(row: dict) -> dict:
    out = {k: v for k, v in row.items() if not k.startswith("_")}
    body = (row["_payload"] or {}).get("payload") or {}
    out["source_reference"] = body.get("invoice_number") or None
    out["occurred_at"] = body.get("occurred_at") or None
    out["amount"] = _amount(body)
    if row["kind"] == "product":
        out["item"] = item_of(row["event_type"], body, row["reference_id"])
    if row["kind"] == "branch":
        names = (row["_config"] or {}).get("store_names") or {}
        out["store_name"] = names.get(row["reference_id"]) or body.get("branch") or None
    return out


async def questions(org_id: str, status: str = "open", limit: int = 100) -> list[dict]:
    limit = max(1, min(int(limit), LIMIT))
    rows = await db.fetch(
        """select k.id, k.connection_id, p.display_name, p.provider_code, k.event_type,
                  k.external_id, k.kind, k.reference_id, k.reason, k.details, k.status,
                  k.created_at, k.resolved_at, e.payload as _payload, p.config as _config
           from pos_conflicts k join pos_connections p on p.id = k.connection_id
           left join pos_sync_errors e on e.id = k.sync_error_id
           where k.org_id=$1 and k.status=$2 and p.removed_at is null
           order by k.created_at desc limit $3""", org_id, status, limit)
    if status == "open":
        # A record can also fail without raising a question: a receipt whose parts
        # do not add up to its own total. It held the connection at "delayed" and
        # was named on no screen, so nobody could see it or set it aside.
        rows = list(rows) + list(await db.fetch(
            """select e.id, e.connection_id, p.display_name, p.provider_code, e.event_type,
                      e.external_id, 'record' as kind, null::text as reference_id, 'unreadable_record' as reason,
                      null::jsonb as details, e.status, e.created_at, e.resolved_at,
                      e.payload as _payload, p.config as _config
               from pos_sync_errors e join pos_connections p on p.id = e.connection_id
               where e.org_id=$1 and e.status='open' and p.removed_at is null and p.status<>'disconnected'
                 and not exists (select 1 from pos_conflicts k where k.connection_id=e.connection_id
                                   and k.event_type=e.event_type and k.external_id=e.external_id
                                   and k.status='open')
               order by e.created_at desc limit $2""", org_id, limit))
    out = [_describe(dict(r)) for r in rows]
    if status == "open" and any(q.get("item") for q in out):
        products = [dict(r) for r in await db.fetch(
            "select id, name, name_ar, sku, barcode, price from products where org_id=$1", org_id)]
        known: dict = {}
        for q in out:
            if q.get("item"):
                key = (q["connection_id"], q["reference_id"], q["item"]["name"], q["item"]["sku"])
                if key not in known:
                    known[key] = suggest(q["item"], products)
                q["suggestions"] = known[key]
    return out


async def waiting(org_id: str) -> int:
    """How many answers are asked for: an item sold a hundred times is one question."""
    return await db.fetchval(
        """select count(*) from (
             select distinct k.connection_id, k.kind,
                    case when k.kind in ('product','branch') and k.reference_id is not null
                         then k.reference_id else k.id::text end
               from pos_conflicts k join pos_connections p on p.id=k.connection_id
              where k.org_id=$1 and k.status='open' and p.removed_at is null
             union all
             select e.connection_id, 'record', e.id::text
               from pos_sync_errors e join pos_connections p on p.id=e.connection_id
              where e.org_id=$1 and e.status='open' and p.removed_at is null and p.status<>'disconnected'
                and not exists (select 1 from pos_conflicts k where k.connection_id=e.connection_id
                                  and k.event_type=e.event_type and k.external_id=e.external_id
                                  and k.status='open')) q""", org_id)


async def _lock_connection_of(c, org_id: str, question_id: str) -> None:
    """Take the connection before the question, the order every sync takes them in.

    Taken the other way round, an owner answering while the shop was being read
    and the sync closing the same question each waited for the other.
    """
    await c.fetchval(
        """select id from pos_connections where org_id=$1 and id in (
               select connection_id from pos_conflicts where id=$2 and org_id=$1
               union all select connection_id from pos_sync_errors where id=$2 and org_id=$1)
           for update""", org_id, question_id)


async def match(org_id: str, user_id: str, conflict_id: str, *, product_id: str | None,
                create: bool) -> dict:
    """Record which product the source means, and close every question about it."""
    if bool(product_id) == bool(create):
        raise NotPossible("Choose a product or create a new one")
    async with db.transaction() as c:
        await _lock_connection_of(c, org_id, conflict_id)
        q = await c.fetchrow(
            """select k.id, k.connection_id, k.reference_id, k.event_type, k.sync_error_id,
                      e.payload, p.status as connection_status
               from pos_conflicts k join pos_connections p on p.id=k.connection_id
               left join pos_sync_errors e on e.id=k.sync_error_id
               where k.id=$1 and k.org_id=$2 and k.status='open' and k.kind='product'
               for update of k""", conflict_id, org_id)
        if not q:
            raise LookupError(conflict_id)
        reference = (q["reference_id"] or "").strip()
        body = (q["payload"] or {}).get("payload") or {}
        item = item_of(q["event_type"], body, q["reference_id"]) or {}
        if not reference:
            # Without the source's identifier there is nothing to remember the
            # answer under, and guessing by name is what IDRAK refuses to do.
            raise NotPossible("This item has no code of its own in the source, so it cannot be linked")
        if create:
            if not item.get("name"):
                raise NotPossible("The source did not give this item a name")
            code = barcode(item.get("barcode"))
            if code and await c.fetchval("select 1 from products where org_id=$1 and barcode=$2", org_id, code):
                raise NotPossible("A product with this barcode already exists. Link it instead")
            target = await c.fetchval(
                """insert into products(org_id,name,sku,barcode,cost,price,pos_connection_id)
                   values($1,$2,$3,$4,0,$5,$6) returning id""",
                org_id, item["name"][:200], item.get("sku"), code, _dec(item.get("price")), q["connection_id"])
        else:
            try:
                target = await c.fetchval("select id from products where id=$1 and org_id=$2",
                                          UUID(str(product_id)), org_id)
            except ValueError:
                target = None
            if not target:
                raise LookupError(product_id)
        await c.execute(
            """insert into pos_entity_map(org_id,connection_id,kind,external_id,internal_id)
               values($1,$2,'product',$3,$4)
               on conflict (connection_id,kind,external_id) do update set internal_id=excluded.internal_id""",
            org_id, q["connection_id"], reference, target)
        closed = await c.fetchval(
            """with done as (
                 update pos_conflicts set status='resolved', resolved_at=now()
                  where org_id=$1 and connection_id=$2 and kind='product' and reference_id=$3
                    and status='open' returning 1)
               select count(*) from done""", org_id, q["connection_id"], reference)
    await db.audit(org_id, user_id, "pos.product_matched", "pos_connection", str(q["connection_id"]),
                   {"reference": reference, "product_id": str(target), "created": create, "closed": closed})
    return {"ok": True, "product_id": str(target), "created": create, "closed": closed,
            "connection_id": str(q["connection_id"])}


async def set_aside(org_id: str, user_id: str, question_id: str, note: str = "") -> bool:
    """Leave this record out, and do not ask the same thing about it again."""
    async with db.transaction() as c:
        await _lock_connection_of(c, org_id, question_id)
        row = await c.fetchrow(
            """update pos_conflicts set status='dismissed', resolved_at=now()
               where id=$1 and org_id=$2 and status='open'
               returning connection_id, event_type, external_id, kind, reason""", question_id, org_id)
        if not row:
            error = await c.fetchrow(
                """select connection_id, event_type, external_id, error from pos_sync_errors
                   where id=$1 and org_id=$2 and status='open' and event_type is not null
                     and external_id is not null for update""", question_id, org_id)
            if not error:
                return False
            row = {**dict(error), "kind": "record", "reason": error["error"]}
            await c.execute(
                """insert into pos_conflicts(org_id,connection_id,event_type,external_id,kind,reason,
                                             sync_error_id,status,resolved_at)
                   values($1,$2,$3,$4,'record',$5,$6,'dismissed',now())""",
                org_id, row["connection_id"], row["event_type"], row["external_id"], row["reason"], question_id)
        # The error behind the question goes with it. Left open, it kept the
        # connection at "update delayed" after the owner had already answered.
        await c.execute(
            """update pos_sync_errors set status='resolved', resolved_at=now()
               where org_id=$1 and connection_id=$2 and event_type=$3 and external_id=$4 and status='open'""",
            org_id, row["connection_id"], row["event_type"], row["external_id"])
    await db.audit(org_id, user_id, "pos.conflict_dismissed", "pos_conflict", question_id,
                   {"kind": row["kind"], "reason": str(row["reason"])[:200], "note": note[:200]})
    return True
