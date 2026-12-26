import json
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import JSONResponse
from pydantic import BaseModel, Field, ValidationError

from .. import db
from ..auth import Ctx, require
from ..cleaning.arabic import clean_text
from ..services.pos import incoming
from ..services.pos import store_api as S
from .whatsapp import public_base

router = APIRouter(prefix="/integrations/store-api", tags=["integrations"])
public_router = APIRouter(prefix="/v1", tags=["store api"])

MOST_BYTES = 2_000_000
PRIVATE = {"Cache-Control": "no-store"}


class NewStoreIn(BaseModel):
    name: str = Field(max_length=60)
    branch_id: UUID


@router.post("")
async def create(body: NewStoreIn, request: Request, ctx: Ctx = Depends(require("manage_integrations"))):
    name = clean_text(body.name)
    if not name:
        raise HTTPException(422, {"en": "Write the name of the store.", "ar": "اكتب اسم المتجر."})
    try:
        connection_id, key = await S.create(ctx.org_id, ctx.user.id, name, body.branch_id)
    except LookupError:
        raise HTTPException(422, {"en": "Choose the branch.", "ar": "اختار الفرع."}) from None
    await db.audit(ctx.org_id, ctx.user.id, "pos.connected", "pos_connection", connection_id, {"provider": S.PROVIDER})
    return JSONResponse({"connection_id": connection_id, "key": key, "base_url": public_base(request) + "/v1"}, headers=PRIVATE)


@router.get("/{connection_id}")
async def state(connection_id: UUID, request: Request, ctx: Ctx = Depends(require("manage_integrations"))):
    found = await db.fetchrow("select last_success_at from pos_connections where id=$1 and org_id=$2 and provider_code=$3",
                              connection_id, ctx.org_id, S.PROVIDER)
    if not found:
        raise HTTPException(404, "Connection not found")
    return {"key": await S.key_state(connection_id, ctx.org_id), "last_order_at": found["last_success_at"], "base_url": public_base(request) + "/v1"}


@router.post("/{connection_id}/key")
async def replace_key(connection_id: UUID, request: Request, ctx: Ctx = Depends(require("manage_integrations"))):
    try:
        key = await S.replace_key(ctx.org_id, ctx.user.id, connection_id)
    except LookupError:
        raise HTTPException(404, "Connection not found") from None
    await db.audit(ctx.org_id, ctx.user.id, "pos.reconnected", "pos_connection", str(connection_id), {"provider": S.PROVIDER})
    return JSONResponse({"connection_id": str(connection_id), "key": key, "base_url": public_base(request) + "/v1"}, headers=PRIVATE)


async def store(request: Request) -> dict:
    try:
        return await S.caller(request.headers.get("authorization"))
    except incoming.Refused as e:
        raise HTTPException(e.status, str(e)) from None


async def _rows(request: Request, many: str, kind: type[BaseModel], most: int) -> list:
    raw = bytearray()
    async for chunk in request.stream():
        raw.extend(chunk)
        if len(raw) > MOST_BYTES:
            raise HTTPException(413, "The request is larger than 2 MB")
    try:
        body = json.loads(bytes(raw))
    except ValueError:
        raise HTTPException(400, "The body is not valid JSON") from None
    rows = body.get(many, [body]) if isinstance(body, dict) else body
    if not isinstance(rows, list) or not 1 <= len(rows) <= most:
        raise HTTPException(422, f"Send between 1 and {most} {many}")
    out = []
    for n, row in enumerate(rows):
        try:
            out.append(kind.model_validate(row))
        except ValidationError as e:
            first = e.errors(include_input=False, include_url=False, include_context=False)[0]
            raise HTTPException(422, f"{many}[{n}].{'.'.join(map(str, first['loc']))}: {first['msg']}") from None
    return out


async def _saved(work):
    try:
        out = await work
    except incoming.Refused as e:
        raise HTTPException(e.status, str(e)) from None
    return {**{k: out[k] for k in ("ok", "new", "updated", "unchanged")}, "problems": [{**p, "reason": p["reason"]["en"]} for p in out["problems"]]}


@public_router.get("/ping")
async def ping(conn: dict = Depends(store)):
    return {"ok": True, "store": conn["display_name"]}


@public_router.post("/orders")
async def orders(request: Request, conn: dict = Depends(store)):
    return await _saved(incoming.take_orders(conn, await _rows(request, "orders", incoming.Order, S.MOST_ORDERS)))


@public_router.post("/products")
async def products(request: Request, conn: dict = Depends(store)):
    return await _saved(S.take_products(conn, await _rows(request, "products", S.Product, S.MOST_PRODUCTS)))
