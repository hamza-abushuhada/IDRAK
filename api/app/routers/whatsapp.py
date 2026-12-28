import asyncio
import hmac
import json
import os
from urllib.parse import quote
from uuid import UUID

from fastapi import APIRouter, BackgroundTasks, Depends, HTTPException, Request
from fastapi.responses import PlainTextResponse, Response
from pydantic import BaseModel, Field

from .. import db, paging
from ..auth import Ctx, require
from ..cleaning.arabic import clean_text
from ..services import attachments
from ..services import orders as O
from ..services import whatsapp as W
from ..services.pos import pairing

router = APIRouter(prefix="/whatsapp", tags=["whatsapp"])

PAYMENTS = {"cash", "card", "cliq", "wallet", "online"}


def public_base(request: Request) -> str:
    fixed = os.getenv("API_PUBLIC_URL", "").strip().rstrip("/")
    if fixed:
        return fixed
    base = str(request.base_url).rstrip("/")
    host = request.url.hostname or ""
    return base if host in ("localhost", "127.0.0.1") else base.replace("http://", "https://", 1)


def _ready() -> bool:
    try:
        pairing.cipher()
        return True
    except HTTPException:
        return False


def _shown(conn: dict | None, request: Request, manage: bool) -> dict | None:
    if not conn:
        return None
    keys = ("id", "display_phone", "verified_name", "status", "last_error", "notice_status", "last_message_at", "webhook_verified_at", "created_at")
    more = {"webhook_url": f"{public_base(request)}/whatsapp/webhook/{conn['id']}", "verify_token": conn["verify_token"],
            "phone_number_id": conn["phone_number_id"], "waba_id": conn["waba_id"]} if manage else {}
    return {**{k: conn[k] for k in keys}, **more}


@router.get("/connection")
async def connection(request: Request, ctx: Ctx = Depends(require("view_finance"))):
    return {"available": _ready(), "connection": _shown(await W.connection(ctx.org_id), request, ctx.can("manage_integrations"))}


class ConnectIn(BaseModel):
    # Roomy on purpose: a token pasted in the wrong box gets W.connect's explanation, not a length error.
    phone_number_id: str = Field(max_length=2000)
    waba_id: str = Field(max_length=2000)
    token: str = Field(max_length=2000)
    app_secret: str = Field(max_length=2000)


@router.post("/connection")
async def connect(body: ConnectIn, request: Request, ctx: Ctx = Depends(require("manage_integrations"))):
    try:
        conn = await W.connect(ctx.org_id, ctx.user.id, **body.model_dump())
    except W.Problem as e:
        raise HTTPException(422, {**e.detail, "fields": e.fields}) from None
    await db.audit(ctx.org_id, ctx.user.id, "whatsapp.connected", "whatsapp", conn["display_phone"], {"name": conn["verified_name"]})
    return {"available": True, "connection": _shown(conn, request, True)}


@router.post("/connection/check")
async def check(request: Request, ctx: Ctx = Depends(require("manage_integrations"))):
    conn = await W.connection(ctx.org_id)
    if not conn:
        raise HTTPException(404, "Not connected")
    try:
        return {"available": True, "connection": _shown(await W.check(conn), request, True)}
    except W.Problem as e:
        raise HTTPException(422, e.detail) from None


@router.get("/connection/name")
async def name(ctx: Ctx = Depends(require("manage_integrations"))):
    conn = await W.connection(ctx.org_id)
    if not conn:
        raise HTTPException(404, "Not connected")
    try:
        return await W.name_state(conn)
    except W.Problem as e:
        raise HTTPException(422, e.detail) from None


class PinIn(BaseModel):
    pin: str = Field(max_length=40)


@router.post("/connection/name")
async def activate_name(body: PinIn, request: Request, ctx: Ctx = Depends(require("manage_integrations"))):
    conn = await W.connection(ctx.org_id)
    if not conn:
        raise HTTPException(404, "Not connected")
    try:
        conn = await W.activate_name(conn, body.pin)
    except W.Problem as e:
        raise HTTPException(422, {**e.detail, "fields": e.fields}) from None
    await db.audit(ctx.org_id, ctx.user.id, "whatsapp.name_activated", "whatsapp", conn["display_phone"], {"name": conn["verified_name"]})
    return {"available": True, "connection": _shown(conn, request, True)}


@router.delete("/connection")
async def disconnect(ctx: Ctx = Depends(require("manage_integrations"))):
    conn = await W.connection(ctx.org_id)
    if conn:
        await W.disconnect(conn)
        await db.audit(ctx.org_id, ctx.user.id, "whatsapp.disconnected", "whatsapp", conn["display_phone"])
    return {"ok": True}


@router.get("/webhook/{conn_id}")
async def verify(conn_id: UUID, request: Request):
    q = request.query_params
    want = await db.fetchval("select verify_token from whatsapp_connections where id=$1", conn_id)
    if not want or q.get("hub.mode") != "subscribe" or not hmac.compare_digest(q.get("hub.verify_token", "").encode(), want.encode()):
        raise HTTPException(403, "Not verified")
    await db.execute("update whatsapp_connections set webhook_verified_at=now(), status='active', updated_at=now() where id=$1", conn_id)
    return PlainTextResponse(q.get("hub.challenge", "")[:200])


@router.post("/webhook/{conn_id}")
async def webhook(conn_id: UUID, request: Request, background: BackgroundTasks):
    raw = bytearray()
    async for chunk in request.stream():
        raw.extend(chunk)
        if len(raw) > W.MAX_BODY:
            raise HTTPException(413, "Too large")
    conn = await db.fetchrow("select * from whatsapp_connections where id=$1", conn_id)
    if not conn or not W.signed(conn, bytes(raw), request.headers.get("x-hub-signature-256")):
        raise HTTPException(401, "Invalid notification")
    try:
        payload = json.loads(bytes(raw))
    except ValueError:
        raise HTTPException(400, "Not JSON") from None
    payload = payload if isinstance(payload, dict) else {}
    for n in W.news(payload, conn["phone_number_id"]):
        await W.note_news(conn["org_id"], n)
    touched = []
    for m in W.incoming(payload, conn["phone_number_id"]):
        order = await O.arrive(conn["org_id"], m)
        if order and order not in touched:
            touched.append(order)
    if touched:
        await db.execute("""update whatsapp_connections set last_message_at=now(), webhook_verified_at=coalesce(webhook_verified_at,now()),
                              status=case when status='waiting' then 'active' else status end where id=$1""", conn_id)
        for order in touched:
            background.add_task(O.read_soon, order)
    return {"ok": True}


LISTED = f"""with {O.talks('$1')}
    select o.id, o.source, o.sender_name, o.phone, o.customer_id, o.status, o.read_state, o.address, o.wanted_at, o.notes, o.sale_id,
    o.last_message_at, o.created_at, c.full_name customer, c.full_name_ar customer_ar,
    (select count(*) from whatsapp_order_items i where i.order_id=o.id) items,
    (select count(*) from whatsapp_order_items i where i.order_id=o.id and (i.product_id is null or not i.sure)) unsure,
    (select sum(round(i.quantity*i.unit_price,3)) from whatsapp_order_items i where i.order_id=o.id) total,
    (select m.body from whatsapp_messages m where m.order_id=o.id and m.direction='in' and m.body is not null order by m.sent_at desc, m.seq desc limit 1) last_text,
    talk.last_in + interval '24 hours' answer_until, turn.id is not null waiting, nullif(talk.last_order, o.id) wrote_in
    from whatsapp_orders o left join customers c on c.id=o.customer_id
    left join talk on talk.phone=regexp_replace(o.phone,'\\D','','g') left join turn on turn.id=o.id"""


# What the list opens on: the orders, and for a day whatever else a customer wrote, so no message seems lost. A message
# a person put aside stays aside, and one from a customer who has an open order is reached from that order.
OPENS_ON = """(o.status<>'ignored' or (o.handled_by is null and o.last_message_at > now() - interval '24 hours'
    and not exists (select 1 from whatsapp_orders l where l.org_id=o.org_id and l.status in ('new','accepted')
                      and regexp_replace(l.phone,'\\D','','g')=regexp_replace(o.phone,'\\D','','g'))))"""


@router.get("/orders")
async def orders(q: str | None = None, status: str | None = None, offset: int = 0, limit: int = paging.PAGE,
                 ctx: Ctx = Depends(require("manage_orders"))):
    where, args = ["o.org_id=$1"], [ctx.org_id]
    if status in O.MOVES:
        args.append(status)
        where.append(f"o.status=${len(args)}")
    elif status == "waiting":
        where.append("o.id in (select id from turn)")
    else:
        where.append(OPENS_ON)
    if q:
        args.append(paging.like(q))
        where.append(f"""(o.sender_name ilike ${len(args)} or o.phone ilike ${len(args)}
            or exists (select 1 from whatsapp_messages m where m.order_id=o.id and m.body ilike ${len(args)}))""")
    w = " and ".join(where)
    start, size = paging.bounds(offset, limit)
    counts, everything, total, waiting, items = await asyncio.gather(
        db.fetch("select status, count(*) n from whatsapp_orders where org_id=$1 group by 1", ctx.org_id),
        db.fetchval(f"select count(*) from whatsapp_orders o where o.org_id=$1 and {OPENS_ON}", ctx.org_id),
        db.fetchval(f"with {O.talks('$1')} select count(*) from whatsapp_orders o where {w}", *args),
        db.fetchval(f"with {O.talks('$1')} select count(*) from turn", ctx.org_id),
        db.fetch(f"{LISTED} where {w} order by (turn.id is null), turn.last_in, (o.status='new') desc, o.last_message_at desc, o.id offset {start} limit {size}", *args))
    return {"items": items, "total": total, "all": everything, "waiting": waiting, "counts": {r["status"]: r["n"] for r in counts}}


async def _one(ctx: Ctx, order_id) -> dict:
    o, items, messages, conn, shop = await asyncio.gather(
        db.fetchrow(f"{LISTED} where o.org_id=$1 and o.id=$2", ctx.org_id, order_id),
        db.fetch("""select i.id, i.said, i.product_id, i.quantity, i.unit_price, i.sure, p.name, p.name_ar, p.size, p.price
                    from whatsapp_order_items i left join products p on p.id=i.product_id and p.org_id=i.org_id
                    where i.order_id=$1 and i.org_id=$2 order by i.position""", order_id, ctx.org_id),
        db.fetch("""select m.id, m.direction, m.kind, m.body, m.file_name, m.sent_at, f.kind file_kind, f.data is not null has_file,
                           m.delivery, m.delivery_code, m.delivery_note
                    from whatsapp_messages m left join whatsapp_files f on f.message_id=m.id
                    where m.order_id=$1 and m.org_id=$2 order by m.sent_at, m.seq""", order_id, ctx.org_id),
        W.connection(ctx.org_id),
        db.fetchrow("select name, name_ar from organizations where id=$1", ctx.org_id))
    if not o:
        raise HTTPException(404, "Order not found")
    to = W.number(o["phone"]) if conn and conn["status"] != "error" else None
    can_answer = bool(to and o["answer_until"])
    for m in messages:
        code, note = m.pop("delivery_code"), m.pop("delivery_note")
        m["problem"] = W.why_failed(code, note) if m["delivery"] == "failed" else None
    return {**o, "lines": items, "messages": messages, "can_answer": can_answer, "first": W.first_words(shop) if to and not can_answer else None}


@router.get("/orders/{order_id}")
async def order(order_id: UUID, ctx: Ctx = Depends(require("manage_orders"))):
    return await _one(ctx, order_id)


@router.get("/orders/{order_id}/files/{message_id}")
async def order_file(order_id: UUID, message_id: UUID, ctx: Ctx = Depends(require("manage_orders"))):
    f = await db.fetchrow("select name, kind, mime, data from whatsapp_files where message_id=$1 and order_id=$2 and org_id=$3 and data is not null",
                          message_id, order_id, ctx.org_id)
    if not f:
        raise HTTPException(404, "File not found")
    return Response(bytes(f["data"]), media_type=f["mime"], headers={
        "Content-Disposition": f"attachment; filename*=UTF-8''{quote(f['name'], safe='')}", "X-Content-Type-Options": "nosniff", "Cache-Control": "private, max-age=3600"})


class FileIn(BaseModel):
    name: str = Field(max_length=200)
    data: str


class PasteIn(BaseModel):
    text: str = Field(default="", max_length=6000)
    files: list[FileIn] = Field(default=[], max_length=attachments.MAX_FILES)
    customer_id: UUID | None = None
    name: str | None = Field(default=None, max_length=120)
    phone: str | None = Field(default=None, max_length=40)


def _phone(raw: str | None) -> str | None:
    phone = O.clean_phone(raw)
    if raw and raw.strip() and not phone:
        raise HTTPException(422, {"en": "The phone number is not complete.", "ar": "رقم التلفون مش كامل."})
    return phone


@router.post("/orders/paste")
async def paste(body: PasteIn, ctx: Ctx = Depends(require("manage_orders"))):
    text = body.text.strip()
    if len(text) < 2 and not body.files:
        raise HTTPException(422, {"en": "Write the message, or attach a photo or file.", "ar": "اكتب الرسالة، أو ارفق صورة أو ملف."})
    try:
        files = attachments.decode_all([(f.name, f.data) for f in body.files])
        oid = await O.paste(ctx.org_id, text, clean_text(body.name or "") or None, _phone(body.phone), body.customer_id, files)
    except (attachments.BadFile, O.Refused) as e:
        raise HTTPException(422, e.detail) from None
    await O.read(oid, ctx.user.id)
    await db.audit(ctx.org_id, ctx.user.id, "order.pasted", "whatsapp_order", oid)
    return await _one(ctx, oid)


class LineIn(BaseModel):
    said: str = Field(max_length=200)
    product_id: UUID | None = None
    quantity: float = Field(gt=0, le=10000)
    unit_price: float | None = Field(default=None, ge=0, le=1_000_000)
    sure: bool = True


class OrderIn(BaseModel):
    customer_id: UUID | None = None
    sender_name: str | None = Field(default=None, max_length=120)
    phone: str | None = Field(default=None, max_length=40)
    address: str | None = Field(default=None, max_length=400)
    wanted_at: str | None = Field(default=None, max_length=120)
    notes: str | None = Field(default=None, max_length=600)
    lines: list[LineIn] = Field(max_length=O.MOST_ITEMS)


async def _exists(ctx: Ctx, order_id) -> None:
    if not await db.fetchval("select 1 from whatsapp_orders where id=$1 and org_id=$2", order_id, ctx.org_id):
        raise HTTPException(404, "Order not found")


@router.patch("/orders/{order_id}")
async def change(order_id: UUID, body: OrderIn, ctx: Ctx = Depends(require("manage_orders"))):
    await _exists(ctx, order_id)
    items = [{"said": clean_text(l.said) or "—", "product_id": str(l.product_id) if l.product_id else None, "quantity": round(l.quantity, 3) or 0.001,
              "unit_price": l.unit_price, "sure": l.sure and bool(l.product_id)} for l in body.lines]
    text = {k: clean_text(getattr(body, k) or "") or None for k in ("address", "wanted_at", "notes")}
    try:
        async with db.transaction() as c:
            await O.change(c, ctx.org_id, ctx.user.id, order_id, customer_id=body.customer_id, name=clean_text(body.sender_name or "") or None, phone=_phone(body.phone), items=items, **text)
    except O.Refused as e:
        raise HTTPException(422, e.detail) from None
    return await _one(ctx, order_id)


class MoveIn(BaseModel):
    status: str


@router.post("/orders/{order_id}/status")
async def move(order_id: UUID, body: MoveIn, ctx: Ctx = Depends(require("manage_orders"))):
    if body.status not in O.MOVES:
        raise HTTPException(422, "Unknown status")
    try:
        await O.move(ctx.org_id, ctx.user.id, order_id, body.status)
    except LookupError:
        raise HTTPException(404, "Order not found") from None
    except O.Refused as e:
        raise HTTPException(422, e.detail) from None
    await db.audit(ctx.org_id, ctx.user.id, f"order.{body.status}" if body.status != "new" else "order.reopened", "whatsapp_order", str(order_id))
    return await _one(ctx, order_id)


@router.delete("/orders/{order_id}")
async def delete(order_id: UUID, ctx: Ctx = Depends(require("delete_orders"))):
    if not await O.delete(ctx.org_id, order_id):
        raise HTTPException(404, "Order not found")
    await db.audit(ctx.org_id, ctx.user.id, "order.deleted", "whatsapp_order", str(order_id))
    return {"ok": True}


@router.post("/orders/{order_id}/read")
async def read_again(order_id: UUID, ctx: Ctx = Depends(require("manage_orders"))):
    await _exists(ctx, order_id)
    await db.execute("""update whatsapp_orders set read_state='waiting', read_attempts=0, handled_by=null
                        where id=$1 and org_id=$2 and status in ('new','ignored') and read_state<>'reading'""", order_id, ctx.org_id)
    if not await O.read(order_id, ctx.user.id):
        raise HTTPException(503, {"en": "Idrak couldn't read this message right now. Add the products yourself, or try again in a minute.",
                                  "ar": "إدراك ما قدر يقرأ الرسالة هلأ. ضيف الأصناف بنفسك، أو جرّب بعد دقيقة."})
    return await _one(ctx, order_id)


class ReplyIn(BaseModel):
    text: str = Field(min_length=1, max_length=2000)
    first: bool = False  # The person saw that this is a paid first message.


@router.post("/orders/{order_id}/reply")
async def reply(order_id: UUID, body: ReplyIn, ctx: Ctx = Depends(require("manage_orders"))):
    o = await _one(ctx, order_id)
    if not o["can_answer"] and not (body.first and o["first"]):
        return {"sent": False, "url": W.link(body.text, o["phone"])}
    text = body.text
    try:
        conn = await W.connection(ctx.org_id)
        if o["can_answer"]:
            wa_id = await W.send_text(conn, o["phone"], text)
        else:
            shop = await db.fetchrow("select name, name_ar from organizations where id=$1", ctx.org_id)
            wa_id, text = await W.send_first(conn, o["phone"], shop, text)
    except W.Problem as e:
        raise HTTPException(422, e.detail) from None
    # Meta's news about this message can get here first; it left a row with no words, which this fills in.
    await db.execute("""insert into whatsapp_messages(org_id,order_id,wa_id,direction,body,delivery) values($1,$2,$3,'out',$4,'accepted')
                        on conflict (org_id,wa_id) do update set order_id=excluded.order_id, body=excluded.body""",
                     ctx.org_id, order_id, wa_id, text)
    await db.audit(ctx.org_id, ctx.user.id, "order.answered", "whatsapp_order", str(order_id))
    return {"sent": True}


class SaleIn(BaseModel):
    branch_id: UUID
    payment_method: str = "cash"


@router.post("/orders/{order_id}/sale")
async def to_sale(order_id: UUID, body: SaleIn, ctx: Ctx = Depends(require("manage_orders"))):
    if body.payment_method not in PAYMENTS:
        raise HTTPException(422, "Unknown payment method")
    try:
        sale = await O.to_sale(ctx.org_id, ctx.user.id, order_id, body.branch_id, body.payment_method)
    except LookupError:
        raise HTTPException(404, "Order not found") from None
    except O.Refused as e:
        raise HTTPException(422, e.detail) from None
    await db.audit(ctx.org_id, ctx.user.id, "order.sold", "whatsapp_order", str(order_id), {"sale": sale})
    return await _one(ctx, order_id)
