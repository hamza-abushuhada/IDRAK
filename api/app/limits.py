"""How often one visitor may send the forms that need no sign-in."""
import hashlib
import ipaddress
import logging
import os
import time
from collections import defaultdict, deque

from asyncpg import UndefinedTableError
from fastapi import Request
from fastapi.responses import JSONResponse

from . import db

log = logging.getLogger(__name__)

LIMITS = {
    "/public/contact": (10, 60),
    "/public/waitlist": (5, 300),
    "/public/health-check": (3, 600),
}
_TRUSTED_PROXIES = frozenset(p.strip() for p in os.getenv("TRUSTED_PROXY_IPS", "").split(",") if p.strip())
_seen: dict[tuple[str, str], deque[float]] = defaultdict(deque)
_NO_TABLE_FOR = 600
_no_table_since: float | None = None


def visitor(request: Request) -> str:
    address = request.client.host if request.client else "unknown"
    # Vercel writes these headers itself and drops whatever the visitor sent under the same name.
    if db.SERVERLESS:
        address = request.headers.get("x-real-ip") or request.headers.get("x-forwarded-for", "").split(",")[-1] or address
    elif address in _TRUSTED_PROXIES:
        address = request.headers.get("x-forwarded-for", "").split(",")[-1] or address
    address = address.strip()[:64]
    try:
        ip = ipaddress.ip_address(address)
    except ValueError:
        return address
    # One home or phone is given a whole /64 of IPv6 addresses.
    return str(ipaddress.ip_network((ip, 64), strict=False)) if ip.version == 6 else address


def _wait_here(path: str, who: str, most: int, window: int) -> int:
    now = time.monotonic()
    times = _seen[(path, who)]
    while times and now - times[0] >= window:
        times.popleft()
    if len(times) >= most:
        return max(1, int(window - (now - times[0])))
    times.append(now)
    if len(_seen) > 10000:
        for key in [k for k, v in _seen.items() if not v or now - v[-1] >= 600]:
            _seen.pop(key, None)
    return 0


async def _wait_everywhere(path: str, who: str, most: int, window: int) -> int:
    """The same count, kept in the database because each server only sees its own visitors."""
    global _no_table_since
    if _no_table_since is not None and time.monotonic() - _no_table_since < _NO_TABLE_FOR:
        return 0
    bucket = hashlib.sha256(f"{path}|{who}".encode()).hexdigest()
    try:
        row = await db.fetchrow(
            """insert into public_hits(bucket, starts_at)
               values($1, to_timestamp(floor(extract(epoch from now()) / $2::int) * $2::int))
               on conflict (bucket, starts_at) do update set hits = public_hits.hits + 1
               returning hits, ceil(extract(epoch from starts_at) + $2::int - extract(epoch from now()))::int as left_s""",
            bucket, window)
        if row["hits"] == 1:
            await db.execute("delete from public_hits where starts_at < now() - interval '1 hour'")
    except UndefinedTableError:
        _no_table_since = time.monotonic()
        log.warning("public_hits is missing (migration 039 not applied yet): each server counts on its own")
        return 0
    except Exception:
        log.exception("Counting a public form failed")
        return 0
    return max(1, row["left_s"]) if row["hits"] > most else 0


async def limit_public_forms(request: Request, call_next):
    # The path from the connection itself: request.url is rebuilt from headers the visitor controls.
    path = request.scope["path"]
    limit = LIMITS.get(path) if request.method.upper() == "POST" else None
    if limit:
        who = visitor(request)
        wait = _wait_here(path, who, *limit) or await _wait_everywhere(path, who, *limit)
        if wait:
            return JSONResponse(status_code=429, content={"detail": "Too many requests. Please try again later."},
                                headers={"Retry-After": str(wait)})
    return await call_next(request)
