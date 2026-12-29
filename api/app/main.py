from contextlib import asynccontextmanager
import os
import logging

from asyncpg import DataError, UndefinedTableError, UndefinedColumnError, InvalidColumnReferenceError

from fastapi import FastAPI, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse

from . import db, limits
from .config import settings
from .routers import admin, assistant, data, folder, insights, integrations, me, public, reports, store_api, whatsapp, workspace


@asynccontextmanager
async def lifespan(app: FastAPI):
    await db.init_pool()
    import asyncio
    from .services import insights as I

    async def warm():
        try:
            for (oid,) in [tuple(r.values()) for r in await db.fetch("select id from organizations where slug in ('al-nashama','al-shifa')")]:
                for ready in (I.dashboard(oid, 30, None, None, None), workspace.product_rows(oid), I.rfm(oid), I.reorder(oid, 14, None), I.leaks(oid)):
                    await ready
        except Exception as e:
            print("warm-up failed:", e)
    async def auto_sync_loop():
        from .services.pos import jobs, pipeline as P
        interval = max(5, int(os.getenv("POS_AUTOSYNC_INTERVAL", "15")))
        while True:
            await asyncio.sleep(interval)
            try:
                await jobs.schedule_due()
                await jobs.run_one()
            except Exception as exc:
                logging.getLogger(__name__).error("Connect worker failed: %s", type(exc).__name__)
            try:
                conns = await db.fetch(
                    """select c.id, c.org_id, c.provider_code, c.account_ref, c.config, c.cursor
                       from pos_connections c
                       where not (c.provider_code = any($1::text[])) and c.status='connected'
                         and coalesce((c.config->>'auto_sync')::boolean, false)""",
                    list(jobs.QUEUED_PROVIDERS))
            except Exception as e:
                print("auto-sync query failed:", e); continue
            for conn in conns:
                try:
                    await P.run_sync(conn["org_id"], None, dict(conn), trigger="scheduled", initial=False)
                except Exception as e:
                    print("auto-sync error for", conn["id"], ":", str(e)[:200])

    if not db.SERVERLESS:
        asyncio.create_task(warm())
        if os.getenv("POS_AUTOSYNC", "1") != "0":
            asyncio.create_task(auto_sync_loop())
    yield
    await db.close_pool()


def docs_pages(hosted: bool) -> dict:
    """The list of every address of the API is for whoever runs it on their own computer."""
    return {"openapi_url": None, "docs_url": None, "redoc_url": None} if hosted else {}


app = FastAPI(title="Idrak API", version="1.0.0", lifespan=lifespan, **docs_pages(db.SERVERLESS))
app.add_middleware(CORSMiddleware, allow_origins=settings.cors_origins,
                   allow_credentials=True, allow_methods=["*"], allow_headers=["*"],
                   max_age=86400)


async def schema_not_ready(request: Request, exc: Exception):
    logging.getLogger(__name__).error(
        "Database schema mismatch: method=%s path=%s sqlstate=%s",
        request.method, request.url.path, getattr(exc, "sqlstate", "unknown"))
    return JSONResponse(status_code=503, content={
        "code": "schema_not_ready",
        "detail": {
            "en": "This feature needs a database update. Please contact your administrator.",
            "ar": "هذه الميزة تحتاج تحديث قاعدة البيانات. يرجى التواصل مع مسؤول النظام.",
        },
    }, headers={"Cache-Control": "no-store"})


for schema_error in (UndefinedTableError, UndefinedColumnError, InvalidColumnReferenceError):
    app.add_exception_handler(schema_error, schema_not_ready)

async def bad_address(request: Request, exc: Exception):
    if "invalid UUID" not in str(exc):
        raise exc
    return JSONResponse(status_code=404, content={"detail": {
        "en": "Not found. The link may be incomplete, or this was deleted.",
        "ar": "مش موجود. يمكن الرابط ناقص، أو إنه انحذف."}})


app.add_exception_handler(DataError, bad_address)


async def took_too_long(request: Request, exc: Exception):
    logging.getLogger(__name__).error("Timed out: method=%s path=%s", request.method, request.url.path, exc_info=exc)
    return JSONResponse(status_code=504, content={"detail": {
        "en": "This took too long to work out. Try again in a minute.",
        "ar": "الحساب طوّل أكثر من اللازم. جرّب بعد دقيقة."}}, headers={"Cache-Control": "no-store"})


app.add_exception_handler(TimeoutError, took_too_long)

app.middleware("http")(limits.limit_public_forms)


@app.middleware("http")
async def ensure_db(request, call_next):
    await db.init_pool()
    return await call_next(request)

for r in (public, me, data, workspace, insights, assistant, reports, admin, store_api, folder, integrations, whatsapp):
    app.include_router(r.router)
app.include_router(reports.public_router)
app.include_router(store_api.public_router)


@app.get("/health")
async def health():
    ok = await db.fetchval("select 1")
    return {"ok": ok == 1, "service": "idrak-api"}
