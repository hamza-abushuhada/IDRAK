from fastapi import APIRouter, BackgroundTasks, Depends, HTTPException, Request
from fastapi.responses import JSONResponse
from pydantic import BaseModel
import datetime as dt
import hashlib
import json
import logging
import os

from .. import db
from ..auth import Ctx, is_support, require
from ..body import read_body
from ..services import alerts, orders
from ..services.pos import jobs, pipeline, registry
from ..services.pos import pairing
from ..services.pos import autosync
from ..services.pos import coverage, incoming, review
from ..services.pos import loyverse_oauth, woocommerce_auth, woocommerce_webhooks
from ..services.pos import store_api, store_key

router = APIRouter(prefix="/integrations", tags=["integrations"])
log = logging.getLogger(__name__)

WEBHOOK_BYTES = 5_000_000


async def _allow_internal_tools(ctx: Ctx) -> None:
    hosted = db.SERVERLESS or os.environ.get("VERCEL")
    if is_support(ctx.user) or not hosted or os.environ.get("IDRAK_ENVIRONMENT") == "staging":
        return
    if await db.fetchval(
            """select 1 from pos_connections where org_id=$1
                 and (provider_code in ('lab_pos','lab_web') or config ? 'store_api_key') limit 1""", ctx.org_id):
        return
    raise HTTPException(403, "This tool is for IDRAK support")


@router.post('/lab/pairing-intents')
async def lab_pairing_intent(ctx: Ctx = Depends(require("manage_integrations"))):
    await _allow_internal_tools(ctx)
    return JSONResponse(pairing.new_intent(ctx.org_id, ctx.user.id), headers={'Cache-Control': 'no-store'})


class AuthorizeIn(BaseModel):
    locale: str = "ar"


@router.post('/lab/authorize')
async def lab_authorize(body: AuthorizeIn, ctx: Ctx = Depends(require("manage_integrations"))):
    await _allow_internal_tools(ctx)
    org = await db.fetchrow("select name, name_ar from organizations where id=$1", ctx.org_id)
    name = (org["name_ar"] if body.locale == "ar" and org["name_ar"] else org["name"]) if org else ""
    return JSONResponse(pairing.new_authorization(ctx.org_id, ctx.user.id, body.locale, name or ""),
                        headers={'Cache-Control': 'no-store'})


class LoyverseAuthorizeIn(BaseModel):
    locale: str = "ar"


class LoyverseConnectIn(BaseModel):
    code: str
    intent: str
    state: str
    import_months: int | None = None
    import_since: str | None = None


@router.post('/loyverse/authorize')
async def loyverse_authorize(body: LoyverseAuthorizeIn, ctx: Ctx = Depends(require("manage_integrations"))):
    return JSONResponse(loyverse_oauth.new_authorization(ctx.org_id, ctx.user.id, body.locale), headers={'Cache-Control': 'no-store'})


@router.post('/loyverse/connect')
async def loyverse_connect(body: LoyverseConnectIn, background: BackgroundTasks,
                           ctx: Ctx = Depends(require("manage_integrations"))):
    result = await loyverse_oauth.connect(body.code, body.intent, body.state, ctx,
                                          import_months=body.import_months, import_since=body.import_since)
    background.add_task(jobs.refresh, ctx.org_id, result["connection_id"])
    return JSONResponse(result, headers={'Cache-Control': 'no-store'})


class WooBeginIn(BaseModel):
    store_url: str
    locale: str = "ar"
    instant: bool = False


class WooFinishIn(BaseModel):
    intent: str
    import_months: int | None = None
    import_since: str | None = None


@router.post('/woocommerce/begin')
async def woocommerce_begin(body: WooBeginIn, ctx: Ctx = Depends(require("manage_integrations"))):
    return JSONResponse(await woocommerce_auth.begin(body.store_url, ctx, locale=body.locale, instant=body.instant),
                        headers={'Cache-Control': 'no-store'})


@router.post('/woocommerce/callback')
async def woocommerce_callback(request: Request):
    raw = bytearray()
    async for chunk in request.stream():
        raw.extend(chunk)
        if len(raw) > 65536:
            raise HTTPException(413, 'Too large')
    import json as _json
    try:
        payload = _json.loads(bytes(raw) or b'{}')
    except ValueError:
        raise HTTPException(400, 'Invalid WooCommerce callback') from None
    result = await woocommerce_auth.callback(payload)
    return JSONResponse(result, headers={'Cache-Control': 'no-store'})


@router.post('/woocommerce/connect')
async def woocommerce_connect(body: WooFinishIn, background: BackgroundTasks,
                              ctx: Ctx = Depends(require("manage_integrations"))):
    result = await woocommerce_auth.finish(body.intent, ctx,
                                           import_months=body.import_months,
                                           import_since=body.import_since)
    conn_id = result.get('connection_id')
    if conn_id:
        if result.get('instant'):
            background.add_task(jobs.run_maintenance_one, ('webhook_health',), ctx.org_id, conn_id)
        background.add_task(jobs.refresh, ctx.org_id, conn_id)
    return JSONResponse(result, headers={'Cache-Control': 'no-store'})


@router.post('/woocommerce/webhook/{conn_id}')
async def woocommerce_webhook(conn_id: str, request: Request, background: BackgroundTasks):
    raw = bytearray()
    async for chunk in request.stream():
        raw.extend(chunk)
        if len(raw) > woocommerce_webhooks.MAX_BODY:
            raise HTTPException(413, 'Too large')
    try:
        result = await woocommerce_webhooks.receive(conn_id, request.headers, bytes(raw), background)
    except woocommerce_webhooks.Rejected:
        raise HTTPException(401, 'Invalid notification') from None
    return JSONResponse(result, headers={'Cache-Control': 'no-store'})


@router.post('/loyverse/webhook')
async def loyverse_webhook(request: Request, background: BackgroundTasks):
    raw = bytearray()
    async for chunk in request.stream():
        raw.extend(chunk)
        if len(raw) > 5_000_000:
            raise HTTPException(413, 'Too large')
    try:
        result = await loyverse_oauth.handle_webhook(bytes(raw), request.headers.get('x-loyverse-signature'), background)
    except PermissionError:
        raise HTTPException(401, 'Invalid notification') from None
    return JSONResponse(result, headers={'Cache-Control': 'no-store'})


@router.post('/lab/notify', status_code=202)
async def lab_notify(request: Request):
    raw = bytearray()
    async for chunk in request.stream():
        raw.extend(chunk)
        if len(raw) > autosync.MAX_BODY:
            raise HTTPException(413, 'Too large')
    try:
        result = await autosync.handle_lab_notify(bytes(raw), request.headers.get('x-idrak-signature', ''))
    except autosync.Rejected:
        raise HTTPException(401, 'Invalid notification') from None
    return JSONResponse(result, status_code=202, headers={'Cache-Control': 'no-store'})


@router.post('/lab/pair')
async def pair_lab(request: Request, ctx: Ctx = Depends(require("manage_integrations"))):
    import json
    await _allow_internal_tools(ctx)
    raw = bytearray()
    async for chunk in request.stream():
        raw.extend(chunk)
        if len(raw) > 4096:
            raise HTTPException(413, 'Pairing request too large')
    try:
        value = json.loads(raw)
        if not isinstance(value, dict) or set(value) not in ({'code', 'intent'}, {'code', 'intent', 'state'}):
            raise ValueError()
        if not isinstance(value['code'], str) or not 20 <= len(value['code']) <= 128:
            raise ValueError()
    except (ValueError, TypeError):
        raise HTTPException(400, 'Expected a pairing code and intent only') from None
    return JSONResponse(await pairing.redeem(value['code'], value['intent'], ctx, value.get('state')),
                        headers={'Cache-Control': 'no-store'})

_CONN_COLS = ("c.id, c.provider_code, c.account_ref, c.display_name, c.status, c.config, c.cursor, c.last_sync_at, "
             "c.last_success_at, c.last_error, c.sync_count, c.created_at, c.updated_at, "
             "(select observed_at from pos_scheduler_heartbeat) as scheduler_seen_at")


_PUBLIC_CONFIG = ("channel", "auto_sync", "paired_lab", "store_api_key")


def _public(conn, ctx: Ctx | None = None) -> dict:
    if conn is None:
        return None
    out = dict(conn)
    cursor = out.pop("cursor", None)
    out["history_from"] = cursor.get("history_from") if isinstance(cursor, dict) else None
    cfg = out.get("config") or {}
    out["config"] = {k: cfg[k] for k in _PUBLIC_CONFIG if k in cfg}
    family = "lab" if out.get("provider_code") in ("lab_pos", "lab_web") else out.get("provider_code", "")
    out["group_key"] = hashlib.sha256(f"{family}:{conn.get('account_ref') or out.get('id')}".encode()).hexdigest()[:16]
    if ctx is not None and not ctx.can("manage_integrations"):
        out.pop("account_ref", None)
    seen_at = out.pop("scheduler_seen_at", None)
    out["scheduler_seen_at"] = seen_at
    scheduled_recently = _seen_recently(seen_at)
    out["auto_sync_effective"] = bool(
        ((auto_sync_active() or scheduled_recently) and cfg.get("auto_sync"))
        or autosync.effective(dict(conn))
        or (conn.get("provider_code") in coverage.PUSHED and conn.get("status") == "connected"))
    running = bool(out.pop("running", None))
    job = {"state": out.pop("job_state", None), "error": out.pop("job_error", None),
           "attempts": out.pop("job_attempts", None), "at": out.pop("job_at", None)}
    job = job if job["state"] else None
    out["status_detail"] = coverage.summary(
        dict(conn), running=running, open_errors=int(out.get("open_errors") or 0),
        permissions=out.get("permissions"), job=job)
    if ctx is not None and not ctx.can("manage_integrations"):
        out.pop("permissions", None)
    return out


def _now() -> dt.datetime:
    return dt.datetime.now(dt.timezone.utc)


def _seen_recently(seen) -> bool:
    if not seen:
        return False
    if isinstance(seen, str):
        try:
            seen = dt.datetime.fromisoformat(seen.replace("Z", "+00:00"))
        except ValueError:
            return False
    if seen.tzinfo is None:
        seen = seen.replace(tzinfo=dt.timezone.utc)
    return (_now() - seen).total_seconds() <= SCHEDULER_SEEN_WINDOW


SCHEDULER_SEEN_WINDOW = 2 * 60 * 60


async def scheduler_seen_recently() -> bool:
    try:
        seen = await db.fetchval("select observed_at from pos_scheduler_heartbeat")
    except Exception:
        return False
    return _seen_recently(seen)


def auto_sync_active() -> bool:
    return not db.SERVERLESS and os.getenv("POS_AUTOSYNC", "1") != "0"


@router.get("/status")
async def integration_status(ctx: Ctx = Depends(require("view_dashboard"))):
    return {"auto_sync_active": auto_sync_active() or await scheduler_seen_recently(),
            "lab_linking": pairing.linking_available(),
            "loyverse_available": connectable("loyverse", ctx.org_id),
            "store_key_available": store_key.available_for(ctx.org_id),
            "woocommerce_available": connectable("woocommerce", ctx.org_id)}


class RenameIn(BaseModel):
    display_name: str


@router.patch("/connections/{conn_id}")
async def rename_connection(conn_id: str, body: RenameIn, ctx: Ctx = Depends(require("manage_integrations"))):
    name = " ".join((body.display_name or "").split())
    if not 1 <= len(name) <= 60 or any(ord(ch) < 32 for ch in name):
        raise HTTPException(400, "Name must be 1-60 characters")
    done = await db.fetchval("update pos_connections set display_name=$3, updated_at=now() where id=$1 and org_id=$2 returning id",
                             conn_id, ctx.org_id, name)
    if not done:
        raise HTTPException(404, "Connection not found")
    await db.audit(ctx.org_id, ctx.user.id, "pos.renamed", "pos_connection", conn_id, {"display_name": name})
    return _public(await _detail(conn_id, ctx.org_id), ctx)


def connectable(provider_code: str, org_id: str | None = None) -> bool:
    if not registry.is_implemented(provider_code):
        return False
    if provider_code == "loyverse":
        return loyverse_oauth.available()
    if provider_code == "woocommerce":
        return woocommerce_auth.available()
    if provider_code in ("lab_pos", "lab_web"):
        return pairing.linking_available()
    return True


@router.get("/providers")
async def providers(include_internal: bool = False,
                    ctx: Ctx = Depends(require("view_dashboard"))):
    include_internal = include_internal and is_support(ctx.user)
    rows = await db.fetch(
        """select code, name, name_ar, category, status, is_implemented, capabilities,
                  description, description_ar, sort
           from pos_providers order by sort, code""")
    out = []
    for row in rows:
        r = dict(row)
        code = r["code"]
        internal = registry.is_internal(code)
        if internal and not include_internal:
            continue
        implemented = registry.is_implemented(code)
        caps = registry.capabilities(code)
        if caps is not None:
            r["capabilities"] = caps
        r["is_implemented"] = implemented
        r["internal"] = internal
        if not implemented:
            r["status"] = "coming_soon"
        elif r["status"] != "demo":
            r["status"] = "available" if connectable(code, ctx.org_id) else "coming_soon"
        out.append(r)
    return out


@router.get("/connections")
async def list_connections(include_internal: bool = False,
                           ctx: Ctx = Depends(require("view_dashboard"))):
    include_internal = include_internal and is_support(ctx.user)
    rows = await db.fetch(
        f"""select {_CONN_COLS},
                  p.name as provider_name, p.name_ar as provider_name_ar, p.category as provider_category,
                  (select count(*) from pos_sync_errors e where e.connection_id=c.id and e.status='open') open_errors,
                  (select true from pos_jobs j where j.connection_id=c.id and j.state='leased'
                     and j.lease_until > clock_timestamp() limit 1) running,
                  lj.job_state, lj.job_error, lj.job_attempts, lj.job_at
           from pos_connections c join pos_providers p on p.code=c.provider_code
           left join lateral (
               select j.state job_state, j.last_error job_error, j.attempts job_attempts,
                      j.updated_at job_at
               from pos_jobs j where j.org_id=c.org_id and j.connection_id=c.id
                 and j.kind in ('initial_import','incremental')
               order by j.created_at desc limit 1
           ) lj on true
           where c.org_id=$1 and c.removed_at is null order by c.created_at desc""", ctx.org_id)
    if not include_internal:
        rows = [r for r in rows if not registry.is_internal(r["provider_code"])]
    for r in rows:
        if r.get("provider_code") == "loyverse":
            from ..services.pos import loyverse_oauth
            r["permissions"] = await loyverse_oauth.connection_scopes(dict(r), ctx.org_id)
    return [_public(r, ctx) for r in rows]


class ConnectIn(BaseModel):
    provider_code: str
    display_name: str | None = None
    account_ref: str | None = None


def _account_ref_for(provider_code: str, requested: str | None) -> str:
    if provider_code == "demo":
        return "demo"
    if provider_code in ("lab_pos", "lab_web"):
        return "idrak-test-shop-001"
    return (requested or "default").strip() or "default"


def _config_for(provider_code: str) -> dict:
    if provider_code == "demo":
        return {"channel": "in_store", "auto_sync": False}
    lab_url = "http://127.0.0.1:8765"
    if os.environ.get("IDRAK_ENVIRONMENT") == "staging":
        lab_url = os.environ.get("IDRAK_LAB_BASE_URL") or lab_url
    if provider_code == "lab_pos":
        return {"channel": "in_store", "sales_adjust_inventory": False, "auto_sync": True,
                "base_url": lab_url}
    if provider_code == "lab_web":
        return {"channel": "online", "sales_adjust_inventory": False, "auto_sync": True,
                "base_url": lab_url}
    return {}


@router.post("/connections")
async def create_connection(body: ConnectIn, ctx: Ctx = Depends(require("manage_integrations"))):
    provider = await db.fetchrow("select * from pos_providers where code=$1", body.provider_code)
    if not provider:
        raise HTTPException(404, "Unknown connector")
    if not provider["is_implemented"] or not registry.is_implemented(body.provider_code):
        raise HTTPException(400, "This connector type is supported architecturally but not available to connect yet")
    if body.provider_code in coverage.PUSHED:
        raise HTTPException(400, "This system is connected from its own screen")
    if body.provider_code in ("lab_pos", "lab_web"):
        from ..services.pos.pairing import legacy_lab_base_url
        if db.SERVERLESS or os.environ.get("VERCEL"):
            raise HTTPException(400, "Connect a Lab shop with its owner's approval")
        try:
            legacy_lab_base_url(_config_for(body.provider_code).get("base_url"))
        except ValueError:
            raise HTTPException(400, "Connect a Lab shop with a pairing code") from None

    account_ref = _account_ref_for(body.provider_code, body.account_ref)
    existing = await db.fetchrow(
        """select id, status from pos_connections
           where org_id=$1 and provider_code=$2 and account_ref=$3
           order by created_at desc limit 1""",
        ctx.org_id, body.provider_code, account_ref)
    if (not existing and registry.is_internal(body.provider_code)
            and (db.SERVERLESS or os.environ.get("VERCEL"))):
        raise HTTPException(400, "That is an IDRAK test system, not a sales system you can connect")
    if existing:
        cid = existing["id"]
        await db.execute(
            """update pos_connections set status='connected',
                 display_name=coalesce($3, display_name), updated_at=now()
               where id=$1 and org_id=$2""",
            cid, ctx.org_id, body.display_name)
        await db.audit(ctx.org_id, ctx.user.id, "pos.reconnected", "pos_connection", str(cid),
                       {"provider": body.provider_code, "account_ref": account_ref})
        conn = await db.fetchrow(f"select {_CONN_COLS} from pos_connections c where c.id=$1 and c.org_id=$2", str(cid), ctx.org_id)
        result = await pipeline.run_sync(ctx.org_id, ctx.user.id, conn, trigger="manual", initial=False)
        return {"connection": _public(await _detail(str(cid), ctx.org_id), ctx), "sync": result, "reconnected": True}

    cid = await db.fetchval(
        """insert into pos_connections(org_id, provider_code, account_ref, display_name, status, config, created_by)
           values($1,$2,$3,$4,'connected',$5,$6) returning id""",
        ctx.org_id, body.provider_code, account_ref, body.display_name or provider["name"],
        _config_for(body.provider_code), ctx.user.id)
    await db.audit(ctx.org_id, ctx.user.id, "pos.connected", "pos_connection", str(cid),
                   {"provider": body.provider_code, "account_ref": account_ref})
    conn = await db.fetchrow(f"select {_CONN_COLS} from pos_connections c where c.id=$1 and c.org_id=$2", str(cid), ctx.org_id)
    result = await pipeline.run_sync(ctx.org_id, ctx.user.id, conn, trigger="initial", initial=True)
    return {"connection": _public(await _detail(str(cid), ctx.org_id), ctx), "sync": result, "reconnected": False}


@router.get("/connections/{conn_id}")
async def get_connection(conn_id: str, ctx: Ctx = Depends(require("view_dashboard"))):
    detail = await _detail(conn_id, ctx.org_id)
    if detail is None:
        raise HTTPException(404, "Connection not found")
    return _public(detail, ctx)


@router.post("/connections/{conn_id}/sync")
async def sync_now(conn_id: str, background: BackgroundTasks, ctx: Ctx = Depends(require("manage_integrations"))):
    conn = await db.fetchrow(f"select {_CONN_COLS} from pos_connections c where c.id=$1 and c.org_id=$2", conn_id, ctx.org_id)
    if not conn:
        raise HTTPException(404, "Connection not found")
    if conn["status"] == "disconnected":
        raise HTTPException(409, "Connection is disconnected")
    if not is_support(ctx.user) and _public(conn, ctx)["auto_sync_effective"]:
        raise HTTPException(403, "This connection updates by itself. IDRAK support can read it again if needed")
    if conn["provider_code"] in jobs.QUEUED_PROVIDERS:
        asked = await jobs.request_sync(ctx.org_id, conn_id, ctx.user.id)
        if asked is None:
            raise HTTPException(409, "Connection is inactive or needs reconnection")
        if asked["status"] == "queued":
            await db.audit(ctx.org_id, ctx.user.id, "pos.sync_requested", "pos_connection", conn_id,
                           {"job": asked["job_id"], "support": is_support(ctx.user)})
            background.add_task(jobs.refresh, ctx.org_id, conn_id)
        return JSONResponse({"connection": _public(conn, ctx), "sync": asked}, status_code=202)
    try:
        result = await pipeline.run_sync(ctx.org_id, ctx.user.id, conn, trigger="manual", initial=False)
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from exc
    return {"connection": _public(await _detail(conn_id, ctx.org_id), ctx), "sync": result}


class ConflictDecision(BaseModel):
    action: str
    note: str | None = None


class StoreMapIn(BaseModel):
    store_id: str
    branch_id: str


class AuthorityIn(BaseModel):
    branch_id: str
    connection_id: str | None = None


@router.get("/conflicts")
async def list_conflicts(status: str = "open", limit: int = 100,
                         ctx: Ctx = Depends(require("view_dashboard"))):
    if status not in ("open", "resolved", "dismissed"):
        raise HTTPException(400, "Unknown status")
    return await review.questions(ctx.org_id, status, limit)


@router.get("/conflicts/summary")
async def conflicts_summary(ctx: Ctx = Depends(require("view_dashboard"))):
    rows = await db.fetch(
        """select kind, reason, count(*) n from pos_conflicts
           where org_id=$1 and status='open' group by kind, reason order by n desc""",
        ctx.org_id)
    return {"open": await review.waiting(ctx.org_id), "by_kind": rows}


@router.post("/conflicts/{conflict_id}")
async def decide_conflict(conflict_id: str, body: ConflictDecision,
                          ctx: Ctx = Depends(require("manage_integrations"))):
    if body.action not in ("resolve", "dismiss"):
        raise HTTPException(400, "Unknown action")
    if body.action == "dismiss":
        if not await review.set_aside(ctx.org_id, ctx.user.id, conflict_id, body.note or ""):
            raise HTTPException(404, "Conflict not found or already decided")
        return {"ok": True, "status": "dismissed"}
    row = await db.fetchrow(
        """update pos_conflicts set status='resolved', resolved_at=now()
           where id=$1 and org_id=$2 and status='open'
           returning id, kind, reason, connection_id""", conflict_id, ctx.org_id)
    if not row:
        raise HTTPException(404, "Conflict not found or already decided")
    await db.audit(ctx.org_id, ctx.user.id, "pos.conflict_resolved", "pos_conflict", conflict_id,
                   {"kind": row["kind"], "reason": row["reason"], "note": (body.note or "")[:200]})
    return {"ok": True, "status": "resolved"}


class ProductMatchIn(BaseModel):
    product_id: str | None = None
    create: bool = False


@router.post("/conflicts/{conflict_id}/product")
async def match_product(conflict_id: str, body: ProductMatchIn, background: BackgroundTasks,
                        ctx: Ctx = Depends(require("manage_integrations"))):
    try:
        out = await review.match(ctx.org_id, ctx.user.id, conflict_id,
                                 product_id=body.product_id, create=body.create)
    except LookupError:
        raise HTTPException(404, "Conflict or product not found") from None
    except review.NotPossible as exc:
        raise HTTPException(400, str(exc)) from None
    await jobs.enqueue(ctx.org_id, out["connection_id"], trigger="manual", user_id=ctx.user.id)
    await jobs.enqueue_stream(ctx.org_id, out["connection_id"], "inventory")
    background.add_task(jobs.refresh, ctx.org_id, out["connection_id"])
    return out


@router.get("/connections/{conn_id}/stores")
async def list_stores(conn_id: str, ctx: Ctx = Depends(require("view_dashboard"))):
    row = await db.fetchrow(
        """select id, provider_code, display_name, config from pos_connections
           where id=$1 and org_id=$2""", conn_id, ctx.org_id)
    if not row:
        raise HTTPException(404, "Connection not found")
    config = row["config"] or {}
    if isinstance(config, str):
        config = json.loads(config)
    names = config.get("store_names") or {}
    mapped = {str(k): str(v) for k, v in (config.get("branch_map") or {}).items()}
    known = sorted(set(names) | set(config.get("allowed_store_ids") or []) | set(mapped))
    rows = await db.fetch("select id, name, name_ar from branches where org_id=$1", ctx.org_id)
    branches = {str(b["id"]): b["name"] for b in rows}
    arabic = {str(b["id"]): b.get("name_ar") for b in rows}
    held = {r["reference_id"]: r["n"] for r in await db.fetch(
        """select reference_id, count(*) n from pos_conflicts
           where org_id=$1 and connection_id=$2 and reason='unmapped_store' and status='open'
           group by 1""", ctx.org_id, conn_id)}
    return {"connection_id": conn_id, "provider_code": row["provider_code"],
            "branches": [{"id": k, "name": v} for k, v in branches.items()],
            "stores": [{"store_id": sid, "name": names.get(sid) or sid,
                        "branch_id": mapped.get(sid),
                        "branch": branches.get(mapped.get(sid) or ""),
                        "branch_ar": arabic.get(mapped.get(sid) or ""),
                        "sales_waiting": held.get(sid, 0)} for sid in known]}


@router.post("/connections/{conn_id}/stores")
async def map_store(conn_id: str, body: StoreMapIn, background: BackgroundTasks,
                    ctx: Ctx = Depends(require("manage_integrations"))):
    row = await db.fetchrow(
        """select id, config, status from pos_connections
           where id=$1 and org_id=$2 and status <> 'disconnected'""", conn_id, ctx.org_id)
    if not row:
        raise HTTPException(404, "Connection not found")
    config = row["config"] or {}
    if isinstance(config, str):
        config = json.loads(config)
    known = set(config.get("store_names") or {}) | set(config.get("allowed_store_ids") or [])
    if known and body.store_id not in known:
        raise HTTPException(404, "This connection has never reported that store")
    branch = await db.fetchrow("select id, name from branches where id=$1 and org_id=$2",
                               body.branch_id, ctx.org_id)
    if not branch:
        raise HTTPException(404, "Branch not found")
    current = (config.get("branch_map") or {}).get(body.store_id)
    if current and str(current) != str(body.branch_id) and await db.fetchval(
            "select 1 from branches where org_id=$1 and id::text=$2", ctx.org_id, str(current)):
        raise HTTPException(409, {
            "en": "That store is already mapped. Remapping would split its history "
                  "across two branches; disconnect and reconnect to start it afresh.",
            "ar": "هالمتجر مربوط من قبل. تغيير الربط بيقسم تاريخه بين فرعين. افصل النظام وارجع اربطه إذا بدك تبدأ من جديد."})
    async with db.transaction() as c:
        await c.execute(
            """update pos_connections
                  set config = coalesce(config, '{}'::jsonb)
                               || jsonb_build_object('branch_map',
                                    coalesce(config -> 'branch_map', '{}'::jsonb)
                                    || jsonb_build_object($3::text, $4::text)),
                      last_error = null, updated_at = now()
                where id=$1 and org_id=$2""", conn_id, ctx.org_id, body.store_id, str(body.branch_id))
        closed = await c.fetchval(
            """with done as (
                 update pos_conflicts set status='resolved', resolved_at=now()
                  where org_id=$1 and connection_id=$2 and reason in ('unmapped_store','invalid_branch')
                    and status='open' and reference_id=$3
                 returning 1)
               select count(*) from done""", ctx.org_id, conn_id, body.store_id)
    await db.audit(ctx.org_id, ctx.user.id, "pos.store_mapped", "pos_connection", conn_id,
                   {"store_id": body.store_id, "branch_id": str(body.branch_id),
                    "conflicts_closed": closed})
    job_id = await jobs.enqueue(ctx.org_id, conn_id, trigger="manual", user_id=ctx.user.id)
    background.add_task(jobs.refresh, ctx.org_id, conn_id)
    return {"ok": True, "store_id": body.store_id, "branch_id": str(body.branch_id),
            "branch": branch["name"], "conflicts_closed": closed, "job_id": job_id}


@router.get("/inventory-authority")
async def list_authority(ctx: Ctx = Depends(require("view_dashboard"))):
    return await db.fetch(
        """select a.branch_id, b.name as branch, a.connection_id, p.display_name,
                  p.provider_code, a.set_at,
                  (select count(*) from pos_inventory_observed o
                    where o.org_id=a.org_id and o.branch_id=a.branch_id) observed_rows
           from pos_inventory_authority a
           join branches b on b.id = a.branch_id
           join pos_connections p on p.id = a.connection_id
           where a.org_id=$1 order by b.name""", ctx.org_id)


@router.post("/inventory-authority")
async def set_authority(body: AuthorityIn, ctx: Ctx = Depends(require("manage_integrations"))):
    branch = await db.fetchval("select id from branches where id=$1 and org_id=$2",
                               body.branch_id, ctx.org_id)
    if not branch:
        raise HTTPException(404, "Branch not found")
    if body.connection_id is None:
        await db.execute("delete from pos_inventory_authority where org_id=$1 and branch_id=$2",
                         ctx.org_id, body.branch_id)
        await db.audit(ctx.org_id, ctx.user.id, "pos.inventory_authority_cleared", "branch",
                       body.branch_id, {})
        return {"ok": True, "authority": None}
    conn = await db.fetchval(
        "select 1 from pos_connections where id=$1 and org_id=$2 and status<>'disconnected'",
        body.connection_id, ctx.org_id)
    if not conn:
        raise HTTPException(404, "Connection not found")
    await db.execute(
        """insert into pos_inventory_authority(org_id, branch_id, connection_id, set_by)
           values($1,$2,$3,$4)
           on conflict (org_id, branch_id)
           do update set connection_id=excluded.connection_id, set_by=excluded.set_by,
                         set_at=now()""",
        ctx.org_id, body.branch_id, body.connection_id, ctx.user.id)
    await db.audit(ctx.org_id, ctx.user.id, "pos.inventory_authority_set", "branch", body.branch_id,
                   {"connection_id": body.connection_id})
    return {"ok": True, "authority": body.connection_id}


@router.delete("/connections/{conn_id}")
async def disconnect(conn_id: str, request: Request, ctx: Ctx = Depends(require("manage_integrations"))):
    if "purge" in request.query_params:
        await db.audit(ctx.org_id, ctx.user.id, "pos.purge_refused", "pos_connection", conn_id, {})
        raise HTTPException(403, "Permanent deletion of synced sales is disabled. Use Disconnect or Remove system; your data is kept.")
    conn = await db.fetchrow("select id, provider_code, account_ref, config from pos_connections where id=$1 and org_id=$2", conn_id, ctx.org_id)
    if not conn:
        raise HTTPException(404, "Connection not found")
    await _stop_at_source(conn, ctx.org_id)
    await _deactivate(conn_id, ctx.org_id)
    await db.audit(ctx.org_id, ctx.user.id, "pos.disconnected", "pos_connection", conn_id, {})
    return {"ok": True, "purged": False}


async def _deactivate(conn_id: str, org_id: str, *, remove: bool = False) -> None:
    async with db.transaction() as c:
        await c.execute("""update pos_connections set status='disconnected', updated_at=now(),
                              removed_at=case when $3 then now() else removed_at end
                           where id=$1 and org_id=$2""", conn_id, org_id, remove)
        await jobs.cancel(c, org_id, conn_id)
        await incoming.forget_deleted(c, org_id, conn_id)


async def _stop_at_source(conn, org_id: str) -> None:
    if conn["provider_code"] == "loyverse":
        await loyverse_oauth.disconnect(dict(conn), org_id)
    elif conn["provider_code"] == "woocommerce":
        await woocommerce_auth.disconnect(dict(conn), org_id)
    elif conn["provider_code"] == store_api.PROVIDER:
        await store_api.revoke(conn["id"], org_id)
    elif (conn["config"] or {}).get("store_api_key"):
        await store_key.disconnect(dict(conn), org_id)


@router.post("/connections/{conn_id}/remove")
async def remove_connection(conn_id: str, ctx: Ctx = Depends(require("manage_integrations"))):
    conn = await db.fetchrow("select id, provider_code, account_ref, config, status from pos_connections where id=$1 and org_id=$2",
                             conn_id, ctx.org_id)
    if not conn:
        raise HTTPException(404, "Connection not found")
    await _stop_at_source(conn, ctx.org_id)
    await _deactivate(conn_id, ctx.org_id, remove=True)
    kept = await db.fetchval("select count(*) from sales where pos_connection_id=$1 and org_id=$2", conn_id, ctx.org_id)
    await db.audit(ctx.org_id, ctx.user.id, "pos.removed", "pos_connection", conn_id,
                   {"provider": conn["provider_code"], "sales_kept": kept})
    db.cache_clear()
    return {"ok": True, "removed": True, "sales_kept": kept}


class StoreKeyIn(BaseModel):
    store_url: str
    api_key: str


@router.post("/store-key/test")
async def store_key_test(body: StoreKeyIn, ctx: Ctx = Depends(require("manage_integrations"))):
    await _allow_internal_tools(ctx)
    if not store_key.available_for(ctx.org_id):
        raise HTTPException(503, "Online store linking is not available")
    return JSONResponse(await store_key.test(body.store_url, body.api_key, ctx), headers={"Cache-Control": "no-store"})


@router.post("/store-key/connect")
async def store_key_connect(body: StoreKeyIn, ctx: Ctx = Depends(require("manage_integrations"))):
    await _allow_internal_tools(ctx)
    if not store_key.available_for(ctx.org_id):
        raise HTTPException(503, "Online store linking is not available")
    linked = await store_key.connect(body.store_url, body.api_key, ctx)
    conn = await db.fetchrow(f"select {_CONN_COLS} from pos_connections c where c.id=$1 and c.org_id=$2", linked["connection_id"], ctx.org_id)
    result = await pipeline.run_sync(ctx.org_id, ctx.user.id, dict(conn), trigger="manual" if linked["reconnected"] else "initial",
                                     initial=not linked["reconnected"])
    return JSONResponse({"connection": _public(await _detail(linked["connection_id"], ctx.org_id), ctx), "sync": result,
                         "reconnected": linked["reconnected"], "notifications": linked["notifications"]},
                        headers={"Cache-Control": "no-store"})


@router.post("/store/notify", status_code=202)
async def store_notify(request: Request):
    raw = bytearray()
    async for chunk in request.stream():
        raw.extend(chunk)
        if len(raw) > store_key.MAX_BODY:
            raise HTTPException(413, "Too large")
    try:
        result = await store_key.handle_notify(bytes(raw), request.headers.get("x-idrak-signature", ""))
    except store_key.Rejected:
        raise HTTPException(401, "Invalid notification") from None
    return JSONResponse(result, status_code=202, headers={"Cache-Control": "no-store"})


@router.get("/cron/connect-sync")
async def cron_connect_sync(request: Request):
    if not store_key.cron_authorized(request.headers.get("authorization")):
        raise HTTPException(401, "Unauthorized")
    readmitted = await jobs.schedule_readmissions()
    scheduled = await jobs.schedule_due()
    for kind in jobs.STREAM_KINDS:
        await jobs.schedule_streams_due(kind, every=jobs.DUE_AFTER)
    await jobs.schedule_maintenance_due("webhook_health", every="6 hours")
    result = await jobs.drain()
    await jobs.run_maintenance(20, 40, ("webhook_health",))
    for work in (orders.read_waiting, orders.remind, alerts.run_due):
        try:
            await work()
        except Exception as e:
            print(f"{work.__name__} failed: {type(e).__name__}", flush=True)
    caller = (request.headers.get("user-agent") or "unknown")[:40]
    await db.execute(
        """insert into pos_scheduler_heartbeat(id, observed_at, caller) values(true, now(), $1)
           on conflict (id) do update set observed_at=now(), caller=excluded.caller""", caller)
    print(f"connect-sync ran: readmitted={readmitted} scheduled={scheduled} "
          f"synced={result['processed']} streams={result['streams']} "
          f"status={result['status']} caller={caller}", flush=True)
    return JSONResponse({"readmitted": readmitted, "scheduled": scheduled,
                         "synced": result["processed"],
                         "streams": result["streams"], "status": result["status"]},
                        headers={"Cache-Control": "no-store"})


@router.get("/cron/connect-maintenance")
async def cron_connect_maintenance(request: Request):
    if not store_key.cron_authorized(request.headers.get("authorization")):
        raise HTTPException(401, "Unauthorized")
    queued = {kind: await jobs.schedule_maintenance_due(kind) for kind in jobs.MAINTENANCE_KINDS}
    queued |= {kind: await jobs.schedule_streams_due(kind) for kind in jobs.STREAM_KINDS}
    worked = await jobs.run_maintenance()
    await woocommerce_webhooks.purge_deliveries()
    return JSONResponse({"queued": queued, "processed": worked["processed"]},
                        headers={"Cache-Control": "no-store"})


@router.get("/cron/store-catch-up")
async def cron_store_catch_up(request: Request):
    if not store_key.cron_authorized(request.headers.get("authorization")):
        raise HTTPException(401, "Unauthorized")
    if not store_key.available():
        return JSONResponse({"status": "disabled"}, headers={"Cache-Control": "no-store"})
    return JSONResponse(await store_key.catch_up_all(), headers={"Cache-Control": "no-store"})


@router.post("/catch-up")
async def catch_up(background: BackgroundTasks, ctx: Ctx = Depends(require("view_dashboard"))):
    due = await jobs.enqueue_stale(ctx.org_id)
    for conn_id in due:
        background.add_task(jobs.refresh, ctx.org_id, conn_id)
    return {**await store_key.catch_up(ctx.org_id), "started": len(due)}


@router.post("/connections/{conn_id}/test")
async def test_connection(conn_id: str, ctx: Ctx = Depends(require("manage_integrations"))):
    conn = await db.fetchrow(
        f"select {_CONN_COLS} from pos_connections c where c.id=$1 and c.org_id=$2", conn_id, ctx.org_id)
    if not conn:
        raise HTTPException(404, "Connection not found")
    if conn["status"] == "disconnected":
        raise HTTPException(409, "Connection is disconnected")
    return await pipeline.test_connection(dict(conn), ctx.org_id)


@router.post("/webhooks/{provider_code}/{conn_id}")
async def webhook(provider_code: str, conn_id: str, request: Request, background: BackgroundTasks):
    if provider_code == "woocommerce":
        return await woocommerce_webhook(conn_id, request, background)
    conn = await db.fetchrow(
        """select c.id, c.org_id, c.provider_code, c.account_ref, c.config, c.status
           from pos_connections c where c.id=$1 and c.provider_code=$2""", conn_id, provider_code)
    if not conn:
        raise HTTPException(404, "Unknown connection")
    if conn["status"] == "disconnected":
        raise HTTPException(409, "Connection is disconnected")
    body = await read_body(request, WEBHOOK_BYTES)
    try:
        result = await pipeline.run_webhook(conn["org_id"], None, dict(conn), dict(request.headers), body)
    except pipeline.WebhookRejected as exc:
        raise HTTPException(401, "Invalid webhook signature") from exc
    except NotImplementedError as exc:
        raise HTTPException(501, "Webhook verification not implemented for this connector") from exc
    except ValueError as exc:
        log.warning("A %s notification for %s couldn't be read", provider_code, conn_id, exc_info=exc)
        raise HTTPException(400, "The notification couldn't be read") from exc
    return result


async def _detail(conn_id: str, org_id: str) -> dict | None:
    conn = await db.fetchrow(
        f"""select {_CONN_COLS}, p.name as provider_name, p.name_ar as provider_name_ar,
                   p.category as provider_category, p.capabilities as provider_capabilities
            from pos_connections c join pos_providers p on p.code=c.provider_code
            where c.id=$1 and c.org_id=$2""", conn_id, org_id)
    if not conn:
        return None
    conn["recent_jobs"] = await db.fetch(
        """select id, trigger, status, counts, error, started_at, finished_at
           from pos_sync_jobs where connection_id=$1 order by started_at desc limit 10""", conn_id)
    conn["open_errors"] = await db.fetchval(
        "select count(*) from pos_sync_errors where connection_id=$1 and status='open'", conn_id)
    conn["sales_count"] = await db.fetchval(
        "select count(*) from sales where pos_connection_id=$1 and org_id=$2", conn_id, org_id)
    conn["running"] = bool(await db.fetchval(
        """select true from pos_jobs where connection_id=$1 and state='leased'
             and lease_until > clock_timestamp() limit 1""", conn_id))
    latest = await db.fetchrow(
        """select state job_state, last_error job_error, attempts job_attempts,
                  updated_at job_at
           from pos_jobs where org_id=$2 and connection_id=$1
             and kind in ('initial_import','incremental')
           order by created_at desc limit 1""", conn_id, org_id)
    conn |= dict(latest) if latest else {}
    if conn["provider_code"] == "loyverse":
        from ..services.pos import loyverse_oauth, woocommerce_auth
        conn["permissions"] = await loyverse_oauth.connection_scopes(dict(conn), org_id)
    return conn
