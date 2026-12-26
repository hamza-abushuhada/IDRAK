from __future__ import annotations

import datetime as dt
import hashlib
import re
import secrets

from pydantic import Field

from ... import db
from . import model
from .adapter import StoreApiAdapter
from .incoming import MAIN, Amount, Incoming, Refused, answer, know_products, open_connection, reference, save

PROVIDER = StoreApiAdapter.provider_code
KEY = re.compile(r"idk_[A-Za-z0-9_-]{43}")
MOST_ORDERS = 100
MOST_PRODUCTS = 500
CALLS_PER_MINUTE = 120


class Product(Incoming):
    id: str | None = Field(None, max_length=120)
    sku: str | None = Field(None, max_length=120)
    barcode: str | None = Field(None, max_length=60)
    name: str = Field(min_length=1, max_length=200)
    name_ar: str | None = Field(None, max_length=200)
    category: str | None = Field(None, max_length=120)
    price: Amount | None = None
    cost: Amount | None = None
    stock: Amount | None = None


def _hash(key: str) -> str:
    return hashlib.sha256(key.encode()).hexdigest()


async def _issue(c, org_id, connection_id, user_id) -> str:
    key = "idk_" + secrets.token_urlsafe(32)
    await c.execute("update store_api_keys set revoked_at=now() where connection_id=$1 and org_id=$2 and revoked_at is null", connection_id, org_id)
    await c.execute("insert into store_api_keys(org_id,connection_id,key_hash,hint,created_by) values($1,$2,$3,$4,$5)",
                    org_id, connection_id, _hash(key), key[-4:], user_id)
    return key


async def create(org_id, user_id, name: str, branch_id) -> tuple[str, str]:
    async with db.transaction() as c:
        connection_id = await open_connection(c, org_id, user_id, PROVIDER, name, branch_id, {"channel": "online"})
        return connection_id, await _issue(c, org_id, connection_id, user_id)


async def replace_key(org_id, user_id, connection_id) -> str:
    async with db.transaction() as c:
        known = await c.fetchval(
            """update pos_connections set status='connected', last_error=null, removed_at=null, updated_at=now()
               where id=$1 and org_id=$2 and provider_code=$3 returning id""", connection_id, org_id, PROVIDER)
        if not known:
            raise LookupError
        return await _issue(c, org_id, connection_id, user_id)


async def revoke(connection_id, org_id) -> None:
    await db.execute("update store_api_keys set revoked_at=now() where connection_id=$1 and org_id=$2 and revoked_at is null", connection_id, org_id)


async def key_state(connection_id, org_id) -> dict | None:
    return await db.fetchrow(
        "select hint, created_at, last_used_at from store_api_keys where connection_id=$1 and org_id=$2 and revoked_at is null",
        connection_id, org_id)


async def caller(authorization: str | None) -> dict:
    key = (authorization or "").removeprefix("Bearer ").strip()
    row = await db.fetchrow(
        """update store_api_keys k set last_used_at=now() from pos_connections p
           where k.key_hash=$1 and k.revoked_at is null and p.id=k.connection_id and p.org_id=k.org_id and p.status='connected'
           returning p.id, p.org_id, p.provider_code, p.account_ref, p.display_name, p.status, p.config, p.cursor""",
        _hash(key)) if KEY.fullmatch(key) else None
    if not row:
        raise Refused(401, "This API key is missing, wrong or no longer active")
    recent = await db.fetchval(
        "select count(*) from pos_sync_jobs where connection_id=$1 and started_at > now() - interval '1 minute'", row["id"])
    if recent >= CALLS_PER_MINUTE:
        raise Refused(429, "Too many requests. Send several orders in one request")
    return dict(row)


async def take_products(conn: dict, products: list[Product]) -> dict:
    now = dt.datetime.now(dt.timezone.utc)
    refs = {r.external_id: (p, r) for p in products for r in [reference(p)]}
    async with db.transaction() as c:
        await know_products(c, conn, [r for _, r in refs.values()])
    if any(p.stock is not None for p, _ in refs.values()) and (conn["config"] or {}).get("sales_adjust_inventory") is not False:
        conn["config"] = {**(conn["config"] or {}), "sales_adjust_inventory": False}
        await db.execute("update pos_connections set config=config || '{\"sales_adjust_inventory\": false}'::jsonb where id=$1 and org_id=$2",
                         conn["id"], conn["org_id"])
    version = now.isoformat()
    events = [model.Event(type=model.EVENT_PRODUCT, external_id=key, occurred_at=now, version=version,
                          payload=model.ProductUpdate(external_id=key, product=ref, cost=p.cost, price=p.price)) for key, (p, ref) in refs.items()]
    events += [model.Event(type=model.EVENT_INVENTORY, external_id=key, occurred_at=now, version=version,
                           payload=model.InventoryMovement(external_id=key, product=ref, branch="", store_id=MAIN, delta=p.stock,
                                                           occurred_at=now, absolute=True, reason="store_api"))
               for key, (p, ref) in refs.items() if p.stock is not None]
    return await answer(conn, await save(conn, events), {key: key for key in refs})
