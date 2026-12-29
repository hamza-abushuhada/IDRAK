import json
from contextlib import asynccontextmanager, nullcontext
from contextvars import ContextVar
from decimal import Decimal
from typing import Any
from uuid import UUID
import asyncio
import datetime as dt

import asyncpg

from .config import settings

_pool: asyncpg.Pool | None = None


def _jsonb_out(v: Any) -> bytes:
    return b"\x01" + json.dumps(v).encode()


def _jsonb_in(b: bytes) -> Any:
    if b[:1] != b"\x01":
        raise ValueError(f"Unknown jsonb version {bytes(b[:1])!r}")
    return json.loads(str(memoryview(b)[1:], "utf-8"))


async def _init_conn(conn: asyncpg.Connection) -> None:
    # Postgres's own binary form of jsonb: a version byte, then the text. COPY takes no other.
    await conn.set_type_codec("jsonb", encoder=_jsonb_out, decoder=_jsonb_in, schema="pg_catalog", format="binary")
    await conn.set_type_codec("json", encoder=json.dumps, decoder=json.loads, schema="pg_catalog")


async def _keep_session(conn: asyncpg.Connection) -> None:
    return None


SERVERLESS = bool(__import__("os").getenv("VERCEL"))


async def init_pool() -> asyncpg.Pool:
    global _pool
    import asyncio
    loop = asyncio.get_running_loop()
    if _pool is not None and getattr(_pool, "_loop", loop) is not loop:
        _pool = None
    if _pool is None:
        url = settings.database_url
        txn_pooler = ":6543/" in url
        _pool = await asyncpg.create_pool(
            # Pages that read many things at once share four of the five, see many_reads().
            url, min_size=1 if SERVERLESS else 5, max_size=5,
            max_inactive_connection_lifetime=60 if SERVERLESS else 600,
            init=_init_conn, reset=_keep_session, command_timeout=60, **({"statement_cache_size": 0} if txn_pooler else {}),
        )
    return _pool


async def close_pool() -> None:
    global _pool
    if _pool is not None:
        await _pool.close()
        _pool = None


def pool() -> asyncpg.Pool:
    assert _pool is not None, "DB pool not initialised"
    return _pool


def _jsonable(v: Any) -> Any:
    if isinstance(v, Decimal):
        return float(v)
    if isinstance(v, UUID):
        return str(v)
    if isinstance(v, (dt.datetime, dt.date)):
        return v.isoformat()
    return v


def row(r: asyncpg.Record | None) -> dict | None:
    return None if r is None else {k: _jsonable(v) for k, v in r.items()}


def rows(rs: list[asyncpg.Record]) -> list[dict]:
    return [{k: _jsonable(v) for k, v in r.items()} for r in rs]


_many_reads: ContextVar[bool] = ContextVar("many_reads", default=False)
_room: tuple[Any, asyncio.Semaphore] | None = None


def many_reads() -> None:
    """For pages that read many things at once: their reads leave one connection for everybody else.
    A place is held for one query only, never while waiting for another, so they can't block each other."""
    _many_reads.set(True)


def _place():
    global _room
    if not _many_reads.get():
        return nullcontext()
    if _room is None or _room[0] is not pool():
        _room = (pool(), asyncio.Semaphore(max(1, pool().get_max_size() - 1)))
    return _room[1]


async def fetch(sql: str, *args) -> list[dict]:
    async with _place(), pool().acquire() as c:
        return rows(await c.fetch(sql, *args))


async def fetchrow(sql: str, *args) -> dict | None:
    async with _place(), pool().acquire() as c:
        return row(await c.fetchrow(sql, *args))


async def fetchval(sql: str, *args):
    async with _place(), pool().acquire() as c:
        return _jsonable(await c.fetchval(sql, *args))


async def execute(sql: str, *args) -> str:
    async with pool().acquire() as c:
        return await c.execute(sql, *args)


@asynccontextmanager
async def transaction():
    async with pool().acquire() as c:
        async with c.transaction():
            yield c


async def audit(org_id: str | None, user_id: str | None, action: str, entity: str | None = None,
                entity_id: str | None = None, details: dict | None = None) -> None:
    try:
        await execute(
            "insert into audit_log(org_id,user_id,action,entity,entity_id,details) values($1,$2,$3,$4,$5,$6)",
            org_id, user_id, action, entity, entity_id, details or {},
        )
    except Exception:
        pass


import time as _time

_cache: dict = {}
_CACHE_MAX = 5000


def cache_get(key, ttl: float):
    v = _cache.get(key)
    if v is None:
        return None
    if _time.monotonic() - v[0] >= ttl:
        _cache.pop(key, None)
        return None
    return v[1]


def cache_set(key, value):
    if len(_cache) >= _CACHE_MAX:
        for k in sorted(_cache, key=lambda k: _cache[k][0])[:_CACHE_MAX // 10]:
            _cache.pop(k, None)
    _cache[key] = (_time.monotonic(), value)
    return value


def cache_clear(prefix=None):
    _versions.clear()
    for k in list(_cache):
        if prefix is None or (isinstance(k, tuple) and k[0] == prefix):
            _cache.pop(k, None)


_working: dict = {}
_versions: dict = {}
_VERSION_FOR = 2.0


async def data_version(org_id):
    if _pool is None:
        return None
    seen = _versions.get(org_id)
    if seen and _time.monotonic() - seen[0] < _VERSION_FOR:
        return seen[1]
    marked = _many_reads.set(False)  # a page that is ready in the cache doesn't queue
    try:
        v = await fetchval(
            """select greatest((select created_at from audit_log where org_id=$1 order by created_at desc limit 1),
                               (select max(updated_at) from pos_connections where org_id=$1))""", org_id)
    finally:
        _many_reads.reset(marked)
    if seen and seen[1] != v:
        for k in [k for k in _cache if org_id in k]:
            _cache.pop(k, None)
    if len(_versions) >= _CACHE_MAX:
        _versions.clear()
    _versions[org_id] = (_time.monotonic(), v)
    return v


def cached(ttl: float, most: int | None = None):
    """`most`: how many answers of this function to keep, for the ones that are large."""
    import functools

    def deco(fn):
        @functools.wraps(fn)
        async def wrapper(*args, **kwargs):
            org_id = args[0] if args else kwargs.get("org_id")
            key = (fn.__name__, org_id, await data_version(org_id), args, tuple(sorted(kwargs.items())))
            hit = cache_get(key, ttl)
            if hit is not None:
                return hit
            work = _working.get(key)
            if work is None:
                async def run():
                    try:
                        value = cache_set(key, await fn(*args, **kwargs))
                        if most:
                            kept = sorted((k for k in _cache if k[0] == fn.__name__), key=lambda k: _cache[k][0])
                            for k in kept[:-most]:
                                _cache.pop(k, None)
                        return value
                    finally:
                        _working.pop(key, None)
                work = _working[key] = asyncio.create_task(run())
            return await asyncio.shield(work)
        return wrapper
    return deco
