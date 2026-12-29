"""The real API, with a note of what every request cost."""
import asyncio
import contextvars
import json
import os
import sys
import time

import common as C

os.environ.update(VERCEL=os.getenv("BENCH_VERCEL", "1"), SUPABASE_JWT_SECRET=C.SECRET, DATABASE_URL=C.SERVER + C.DB, SUPABASE_URL="http://127.0.0.1:9",
                  POS_AUTOSYNC="0", GEMINI_API_KEY="", RESEND_API_KEY="", PYTHONIOENCODING="utf-8")
sys.path.insert(0, str(C.API))
os.chdir(C.API)
started = time.perf_counter()
from app import db  # noqa: E402
from app.main import app as real  # noqa: E402
import asyncpg  # noqa: E402
import psutil  # noqa: E402
import uvicorn  # noqa: E402

IMPORT_MS = (time.perf_counter() - started) * 1000
cost: contextvars.ContextVar = contextvars.ContextVar("cost", default=None)
me = psutil.Process()
frozen = {"max": 0.0}


def noted(q):
    c = cost.get()
    if c is not None:
        c["queries"] += 1
        c["db_ms"] += q.elapsed * 1000
        if os.getenv("BENCH_SQL"):
            c["sql"].append([round(q.elapsed * 1000, 1), " ".join(q.query.split())[:160]])


first_init, plain_pool = db._init_conn, asyncpg.create_pool


async def init(conn):
    await first_init(conn)
    conn.add_query_logger(noted)


class Counted(asyncpg.Connection):
    """COPY is not told to query loggers."""
    async def copy_records_to_table(self, name, **kw):
        t = time.perf_counter()
        try:
            return await super().copy_records_to_table(name, **kw)
        finally:
            c = cost.get()
            if c is not None:
                c["copy_ms"] += (time.perf_counter() - t) * 1000


class Timed(asyncpg.pool.Pool):
    """How long a request waited for a free connection."""
    async def _acquire(self, timeout):
        t = time.perf_counter()
        try:
            return await super()._acquire(timeout)
        finally:
            c = cost.get()
            if c is not None:
                c["wait_ms"] += (time.perf_counter() - t) * 1000


def as_on_the_transaction_pooler(url, **kw):
    return plain_pool(url, connection_class=Counted, **{**kw, "statement_cache_size": 0})


asyncpg.pool.Pool = Timed
db._init_conn, asyncpg.create_pool


async def init(conn):
    await first_init(conn)
    conn.add_query_logger(noted)


class Counted(asyncpg.Connection):
    """COPY is not told to query loggers."""
    async def copy_records_to_table(self, name, **kw):
        t = time.perf_counter()
        try:
            return await super().copy_records_to_table(name, **kw)
        finally:
            c = cost.get()
            if c is not None:
                c["copy_ms"] += (time.perf_counter() - t) * 1000


def as_on_the_transaction_pooler(url, **kw):
    made = plain_pool(url, connection_class=Counted, **{**kw, "statement_cache_size": 0})
    inner = made._acquire

    async def acquire(timeout):
        t = time.perf_counter()
        try:
            return await inner(timeout)
        finally:
            c = cost.get()
            if c is not None:
                c["wait_ms"] += (time.perf_counter() - t) * 1000
    made._acquire = acquire
    return made


db._init_conn, asyncpg.create_pool = init, as_on_the_transaction_pooler


async def watch():
    """How long the event loop could not answer anybody. perf_counter, because Windows sleeps in 15 ms steps."""
    while True:
        t = time.perf_counter()
        await asyncio.sleep(0.005)
        late = (time.perf_counter() - t) * 1000 - 5
        frozen["max"] = max(frozen["max"], late)
        for c in list(running):
            c["frozen_ms"] = max(c["frozen_ms"], late)
            c["rss_mb"] = max(c["rss_mb"], me.memory_info().rss / 1048576)


running: list = []
C.OUT.mkdir(parents=True, exist_ok=True)
log = open(C.OUT / os.getenv("BENCH_LOG", "requests.jsonl"), "a", encoding="utf-8")
watcher = None


async def app(scope, receive, send):
    global watcher
    if scope["type"] != "http":
        return await real(scope, receive, send)
    if watcher is None:
        watcher = asyncio.create_task(watch())
    c = {"queries": 0, "db_ms": 0.0, "copy_ms": 0.0, "wait_ms": 0.0, "frozen_ms": 0.0, "rss_mb": 0.0, "bytes": 0, "status": 0, "sql": []}
    if any(k == b"x-bench-cold" for k, _ in scope["headers"]):
        db._cache.clear(), db._versions.clear()
    cost.set(c)
    running.append(c)
    cpu, t = time.process_time(), time.perf_counter()

    async def out(m):
        if m["type"] == "http.response.start":
            c["status"] = m["status"]
        elif m["type"] == "http.response.body":
            c["bytes"] += len(m.get("body", b""))
        await send(m)
    try:
        await real(scope, receive, out)
    finally:
        ms = (time.perf_counter() - t) * 1000
        await asyncio.sleep(0)
        running.remove(c)
        query = scope["query_string"].decode()
        c["peak_mb"] = me.memory_info().peak_wset / 1048576 if hasattr(me.memory_info(), "peak_wset") else c["rss_mb"]
        c = {"path": scope["path"] + ("?" + query if query else ""), "method": scope["method"], "ms": round(ms, 1),
             "cpu_ms": round((time.process_time() - cpu) * 1000, 1), **{k: round(v, 1) if isinstance(v, float) else v for k, v in c.items()}}
        if not c["sql"]:
            c.pop("sql")
        log.write(json.dumps(c, ensure_ascii=False) + "\n")
        log.flush()


if __name__ == "__main__":
    print(f"app import {IMPORT_MS:.0f} ms, memory {me.memory_info().rss / 1048576:.0f} MB", flush=True)
    if os.getenv("BENCH_CORE"):
        me.cpu_affinity([int(x) for x in os.environ["BENCH_CORE"].split(",")])
    uvicorn.run(app, host="127.0.0.1", port=C.PORT, log_level="warning", access_log=False)
