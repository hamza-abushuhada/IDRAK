"""IDRAK Connect — راوتر ربط أنظمة نقاط البيع.

كل المسارات محميّة بإطار الصلاحيات نفسه (require): القراءة بـ view_dashboard،
والإدارة (ربط/مزامنة/قطع) بـ manage_integrations (مدير فأعلى). كل استعلام
مقيّد بـ ctx.org_id فلا يرى اتصال مؤسسةٍ أخرى. لا يُرجَع أيّ سرّ أو مرجع
اعتماد للواجهة.
"""

from fastapi import APIRouter, BackgroundTasks, Depends, HTTPException, Request
from fastapi.responses import JSONResponse
from pydantic import BaseModel
import datetime as dt
import hashlib
import json
import os

from .. import db
from ..auth import Ctx, is_support, require
from ..services.pos import jobs, pipeline, registry
from ..services.pos import pairing
from ..services.pos import autosync
from ..services.pos import coverage, review
from ..services.pos import loyverse_oauth, woocommerce_auth, woocommerce_webhooks
from ..services.pos import store_key

router = APIRouter(prefix="/integrations", tags=["integrations"])


async def _allow_internal_tools(ctx: Ctx) -> None:
    """Linking IDRAK's own test systems is support's work on a live server.

    The page shows these behind ?internal=1, and an address anyone can type is
    not a permission: the server decides. A business that already has such a
    system keeps its way back to it, and staging and a developer's own machine,
    which hold no merchants, are not restricted.
    """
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
    """Start linking a Lab shop by redirect (the owner signs in to the Lab and approves)."""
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
    # How far back to import, chosen by the client (T2.4). Months, or an explicit
    # UTC start date; absent keeps the historical default.
    import_months: int | None = None
    import_since: str | None = None


@router.post('/loyverse/authorize')
async def loyverse_authorize(body: LoyverseAuthorizeIn, ctx: Ctx = Depends(require("manage_integrations"))):
    """Start Loyverse OAuth: the owner signs in and approves at Loyverse."""
    return JSONResponse(loyverse_oauth.new_authorization(ctx.org_id, ctx.user.id, body.locale), headers={'Cache-Control': 'no-store'})


@router.post('/loyverse/connect')
async def loyverse_connect(body: LoyverseConnectIn, background: BackgroundTasks,
                           ctx: Ctx = Depends(require("manage_integrations"))):
    """Finish OAuth: server-to-server code exchange; tokens are stored encrypted and never returned."""
    result = await loyverse_oauth.connect(body.code, body.intent, body.state, ctx,
                                          import_months=body.import_months, import_since=body.import_since)
    background.add_task(jobs.refresh, ctx.org_id, result["connection_id"])
    return JSONResponse(result, headers={'Cache-Control': 'no-store'})


class WooBeginIn(BaseModel):
    # The merchant's own store address. Treated as hostile input throughout:
    # validated by the outbound guard before anything is stored or contacted.
    store_url: str
    locale: str = "ar"
    # Whether the owner chose instant updates, having been shown what the store
    # will ask them to approve. Absent, only reading is asked for.
    instant: bool = False


class WooFinishIn(BaseModel):
    intent: str
    # How much history to import, on the same terms as every other source (T2.4).
    import_months: int | None = None
    import_since: str | None = None


@router.post('/woocommerce/begin')
async def woocommerce_begin(body: WooBeginIn, ctx: Ctx = Depends(require("manage_integrations"))):
    """Validate a store address and hand back its own approval URL."""
    return JSONResponse(await woocommerce_auth.begin(body.store_url, ctx, locale=body.locale, instant=body.instant),
                        headers={'Cache-Control': 'no-store'})


@router.post('/woocommerce/callback')
async def woocommerce_callback(request: Request):
    """The store posts the new key here. Unauthenticated by design — WooCommerce,
    not the owner's browser, makes this request — so it is bound to a signed,
    single-use, ten-minute intent, and it must answer HTTP 200 or WooCommerce
    deletes the key. A key with any access but the one the owner was asked for is
    refused for exactly that reason: refusing makes the store delete it."""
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
    """The owner is back from their store: check the key's currency and connect.

    Then start what connecting queued, exactly as the Loyverse flow does. Without
    this the jobs sat in the queue until some global caller arrived. Production
    showed the result — a shop connected and verified at 22:28, three jobs queued,
    none claimed, and a screen that read "never synchronised" because it truly
    never had been.

    Where the owner approved instant updates the store's webhooks come first, so
    an order placed while the history is still being read is announced too.

    The catalogue and stock go first: a sale is attributed to a product, and the
    balance of record comes from the store. Both run after the response is sent,
    through the ordinary claim and lease, so a global caller arriving at the same
    moment finds the work already held rather than doing it twice.
    """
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
    """A store's own notification, verified by X-WC-Webhook-Signature (HMAC-SHA256
    with this connection's secret) before anything else. IDRAK then reads what
    changed from the store itself."""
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
    """Loyverse receipts.update notifications. Verified by X-Loyverse-Signature (HMAC-SHA1, app
    client secret) before anything else; then IDRAK re-fetches receipts from the API."""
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
    """Signed "something changed" signal from a paired Lab shop (server-to-server).
    No user session: authenticity is the per-shop HMAC signature. Carries no sales
    data; IDRAK pulls the changes itself. Responses never reveal why a call failed."""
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

# الحقول الآمنة للعرض من اتصال — لا credential_ref، لا أسرار. مؤهَّلة بالاسم
# المستعار c حتى تعمل مع/بدون انضمام لجدول providers (الذي يشاركها status/config).
_CONN_COLS = ("c.id, c.provider_code, c.account_ref, c.display_name, c.status, c.config, c.cursor, c.last_sync_at, "
             "c.last_success_at, c.last_error, c.sync_count, c.created_at, c.updated_at, "
             # When a scheduled run of the sync route was last seen. A scalar
             # subquery on a one-row table, so every screen that already reads a
             # connection learns it without a second round trip.
             "(select observed_at from pos_scheduler_heartbeat) as scheduler_seen_at")


_PUBLIC_CONFIG = ("channel", "auto_sync", "paired_lab", "store_api_key")


def _public(conn, ctx: Ctx | None = None) -> dict:
    """What the browser may see of a connection: no endpoint URLs, cursors or
    credentials; the source account reference only for integration managers."""
    if conn is None:
        return None
    out = dict(conn)
    # The one thing in a cursor that is the merchant's business: a plan that only
    # shares recent sales, and from which day.
    cursor = out.pop("cursor", None)
    out["history_from"] = cursor.get("history_from") if isinstance(cursor, dict) else None
    cfg = out.get("config") or {}
    out["config"] = {k: cfg[k] for k in _PUBLIC_CONFIG if k in cfg}
    # Opaque key that groups the channels (POS + online store) of one source
    # account for display, without revealing the source's internal id.
    family = "lab" if out.get("provider_code") in ("lab_pos", "lab_web") else out.get("provider_code", "")
    out["group_key"] = hashlib.sha256(f"{family}:{conn.get('account_ref') or out.get('id')}".encode()).hexdigest()[:16]
    if ctx is not None and not ctx.can("manage_integrations"):
        out.pop("account_ref", None)
    # Honest per-connection flag: true only when sales really sync without "Sync
    # now". On a serverless host the in-process scheduler never runs, so this
    # used to be false for every connection even while an external scheduler was
    # driving them — and it would have stayed false just the same had that
    # scheduler been silently dead, which production turned out to be. The
    # deciding fact is therefore an observation, not a configuration: a
    # scheduled run of the sync route seen within the last two hours, which a
    # fifteen-minute cadence with fifteen minutes of jitter comfortably clears.
    seen_at = out.pop("scheduler_seen_at", None)
    out["scheduler_seen_at"] = seen_at
    scheduled_recently = _seen_recently(seen_at)
    out["auto_sync_effective"] = bool(
        ((auto_sync_active() or scheduled_recently) and cfg.get("auto_sync"))
        or autosync.effective(dict(conn)))
    # T5.2: one of the four states and what this link really covers, derived from
    # the granted consent, the live job rows and the recorded errors. Never a
    # percentage, and never a zero standing in for something unavailable.
    running = bool(out.pop("running", None))
    # The newest sales job, when the caller selected it: the connection column
    # says a sync has stopped, and only the job row can say whether another
    # attempt is still coming. Absent, the health falls back to the column alone.
    job = {"state": out.pop("job_state", None), "error": out.pop("job_error", None),
           "attempts": out.pop("job_attempts", None), "at": out.pop("job_at", None)}
    job = job if job["state"] else None
    out["status_detail"] = coverage.summary(
        dict(conn), running=running, open_errors=int(out.get("open_errors") or 0),
        permissions=out.get("permissions"), job=job)
    # The merchant sees what the link covers; the raw scope strings stay a
    # manager's detail, behind the same gate as the source account reference.
    if ctx is not None and not ctx.can("manage_integrations"):
        out.pop("permissions", None)
    return out


def _now() -> dt.datetime:
    return dt.datetime.now(dt.timezone.utc)


def _seen_recently(seen) -> bool:
    """Whether a recorded observation is recent enough to promise on.

    The value arrives as a timestamp from the driver and as a string from a
    serialized row, and a naive one is read as UTC, which is how it was stored.
    """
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


# How long a seen scheduled run keeps standing for "this syncs by itself".
SCHEDULER_SEEN_WINDOW = 2 * 60 * 60


async def scheduler_seen_recently() -> bool:
    """Whether a scheduled run of the sync route happened lately. The one fact
    that may turn the merchant-facing promise of automatic sync from false to
    true, and the one that turns it back to false if the scheduler stops."""
    try:
        seen = await db.fetchval("select observed_at from pos_scheduler_heartbeat")
    except Exception:
        # Never let a side fact break the screen. Unreadable means unobserved,
        # which is the cautious answer: the promise is withheld, not invented.
        return False
    return _seen_recently(seen)


def auto_sync_active() -> bool:
    """True only when the background scheduler really runs in this deployment.
    It never runs on serverless hosts, and POS_AUTOSYNC=0 disables it.

    A scheduler outside the process could drive the queue just as well, and on
    Vercel one is configured to. It is deliberately NOT counted here: holding a
    CRON_SECRET proves only that such a caller *could* get in, never that one
    exists and runs. Promising a merchant automatic sync that nobody performs
    is the expensive mistake — they stop looking, and the data quietly ages.
    Count an external scheduler once a run of it has been *observed*, by the
    heartbeat cron_connect_sync writes, not because the config looks right —
    which is what scheduler_seen_recently() now does, beside this."""
    return not db.SERVERLESS and os.getenv("POS_AUTOSYNC", "1") != "0"


@router.get("/status")
async def integration_status(ctx: Ctx = Depends(require("view_dashboard"))):
    # lab_linking: the UI offers the Lab only where linking is really configured
    # (e.g. Staging). Demo POS never depends on it.
    return {"auto_sync_active": auto_sync_active() or await scheduler_seen_recently(),
            "lab_linking": pairing.linking_available(),
            # Both read through connectable(), the same function the catalogue
            # uses, so /status and /providers can never contradict each other.
            "loyverse_available": connectable("loyverse", ctx.org_id),
            # Online store by API key: Staging first (IDRAK_STORE_API_KEYS=on), then production.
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
    """Can a merchant actually start this link *on this deployment*, right now?

    One function, used by both the catalogue and /status, so the two can never
    disagree again: a provider that /status calls available and the catalogue
    calls "coming soon" is the defect this replaces. Availability is a property
    of the connector and the server's configuration, never of an organization —
    the only per-org gate is the store-key allow-list, which is explicitly
    per-tenant by design.
    """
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
    """The catalogue, derived — never a hand-maintained set of flags.

    Three things used to be stored and went stale. `is_implemented` was seeded
    false for Loyverse and WooCommerce and never corrected, because the
    migrations that introduced them wrote ON CONFLICT DO NOTHING over rows the
    first migration had already seeded as architecture-only. `capabilities` kept
    its own copy of what each connector can do, so Loyverse still advertised no
    stock after it was given stock authority. And `status` had no way of knowing
    whether *this* deployment is configured to start the link at all.

    So the row is now display text — name, description, ordering — and every
    claim about behaviour is read from the code that implements it: the adapter
    for the capabilities, the registry for implementation, the server
    configuration for whether a merchant can start. A provider the build cannot
    serve is reported as coming_soon however the table is seeded, and one it can
    is reported as available without anyone editing a flag. That makes the
    answer right for every organization, including ones created tomorrow.

    Internal test connectors are left out unless support asks for them, so they
    cannot reach a merchant's wizard. Asking is not enough: anyone can add a
    parameter to an address, so it is honoured for support accounts only.
    Nothing is hidden from the database, and no existing connection or its
    history is touched.
    """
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
                           ctx: Ctx = Depends(require("manage_integrations"))):
    """The systems this business has linked, as a merchant should see them.

    IDRAK's own test connectors — Demo POS and the Connect Lab — are left out
    unless they are asked for. They are development tooling that happened to be
    linkable, and a commercial product must not offer a merchant a "practice
    cashier" beside their real till. Nothing is deleted: the rows, the sales
    they imported, the inventory, the costs, the conflicts and the audit trail
    all stay exactly where they are, keep counting in every figure IDRAK
    reports, and are still reachable by id for an operator who asks for them.
    The parameter is honoured for support accounts only; from anyone else it
    changes nothing.
    """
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
    # A real shop found this: without the granted consent the list fell back to
    # "nothing but sales", so the integrations screen told the merchant that
    # products, stock, cost and staff were unavailable while the detail view of
    # the same connection said otherwise. Coverage is derived from the consent
    # on every surface that shows it (T5.2), not only on the detail page.
    for r in rows:
        if r.get("provider_code") == "loyverse":
            from ..services.pos import loyverse_oauth
            r["permissions"] = await loyverse_oauth.connection_scopes(dict(r), ctx.org_id)
    return [_public(r, ctx) for r in rows]


class ConnectIn(BaseModel):
    provider_code: str
    display_name: str | None = None
    account_ref: str | None = None  # حساب/تاجر المصدر (هوية ثابتة). للتجريبي 'demo'.


def _account_ref_for(provider_code: str, requested: str | None) -> str:
    """هوية الحساب الثابتة للمصدر. حساب ثابت لكل مصدر تجريبي حتى تتطابق الهوية
    عبر إعادة الربط؛ للمورّد الحقيقي تُشتقّ من إعداد الاتصال."""
    if provider_code == "demo":
        return "demo"
    if provider_code in ("lab_pos", "lab_web"):
        return "idrak-test-shop-001"  # account_id الثابت لمختبر إدراك
    return (requested or "default").strip() or "default"


def _config_for(provider_code: str) -> dict:
    """إعداد غير سرّي افتراضي للاتصال (قناة البيع، مصدر المخزون، المزامنة التلقائية).
    موصّلات المختبر ترسل أرصدة مخزون صريحة فنعطّل اشتقاق المخزون من البيع (لا ازدواج)."""
    if provider_code == "demo":
        # التجريبي يدويّ (Sync now) — مزامنته التلقائية تولّد مبيعات اصطناعية بلا توقّف.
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
    # الموصّل غير المنفَّذ لا يُنشئ اتصالاً فعّالاً: نرفض بوضوح بدل زرّ وهمي.
    if not provider["is_implemented"] or not registry.is_implemented(body.provider_code):
        raise HTTPException(400, "This connector type is supported architecturally but not available to connect yet")
    if body.provider_code in ("lab_pos", "lab_web"):
        # Unpaired Lab connections may only target an allowed Lab URL (loopback in
        # local dev). Elsewhere a Lab shop is linked through pairing instead.
        from ..services.pos.pairing import legacy_lab_base_url
        # On hosted servers a Lab shop is only ever linked with its owner's approval
        # (redirect or pairing code), never by creating or reactivating a connection here.
        if db.SERVERLESS or os.environ.get("VERCEL"):
            raise HTTPException(400, "Connect a Lab shop with its owner's approval")
        try:
            legacy_lab_base_url(_config_for(body.provider_code).get("base_url"))
        except ValueError:
            raise HTTPException(400, "Connect a Lab shop with a pairing code") from None

    account_ref = _account_ref_for(body.provider_code, body.account_ref)
    # إعادة ربط نفس المصدر (مؤسسة+مزوّد+حساب): نعيد تفعيل الاتصال القائم بدل
    # إنشاء اتصال جديد — فلا تُعاد المبيعات القديمة. الهوية الثابتة في خريطة
    # المصدر تضمن أن المزامنة التالية لا تُنتج أي تكرار. (إصلاح 49→96.)
    existing = await db.fetchrow(
        """select id, status from pos_connections
           where org_id=$1 and provider_code=$2 and account_ref=$3
           order by created_at desc limit 1""",
        ctx.org_id, body.provider_code, account_ref)
    # IDRAK's own test connectors are not part of the commercial product: on a
    # hosted server no *new* one may be created, so a merchant cannot be handed a
    # synthetic till beside their real one. The Lab already refused this above;
    # Demo POS did not. Reactivating one that already exists stays allowed —
    # preserving existing records includes preserving the way back to them, and
    # the merchant-facing list leaves them out either way.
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
        # استئناف تزايديّ من المؤشّر المحفوظ — لا استيراد أوّلي، فلا تكرار.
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
    # الاستيراد الأولي يعمل فوراً للموصّل التجريبي (في العملية، سريع).
    result = await pipeline.run_sync(ctx.org_id, ctx.user.id, conn, trigger="initial", initial=True)
    return {"connection": _public(await _detail(str(cid), ctx.org_id), ctx), "sync": result, "reconnected": False}


@router.get("/connections/{conn_id}")
async def get_connection(conn_id: str, ctx: Ctx = Depends(require("manage_integrations"))):
    detail = await _detail(conn_id, ctx.org_id)
    if detail is None:
        raise HTTPException(404, "Connection not found")
    return _public(detail, ctx)


@router.post("/connections/{conn_id}/sync")
async def sync_now(conn_id: str, background: BackgroundTasks, ctx: Ctx = Depends(require("manage_integrations"))):
    """Recovery: read this connection again now. Merchants are not asked to press
    anything. Support may always ask; a manager may when nothing else is keeping
    this connection current, which is the server's own observation and not
    something the browser can claim. Asked for while the connection is already
    being read, the answer is that it is being read: no second worker starts."""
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


@router.get("/connections/{conn_id}/jobs")
async def connection_jobs(conn_id: str, ctx: Ctx = Depends(require("manage_integrations"))):
    conn = await db.fetchval("select 1 from pos_connections where id=$1 and org_id=$2", conn_id, ctx.org_id)
    if not conn:
        raise HTTPException(404, "Connection not found")
    return await db.fetch(
        """select id, trigger, status, counts, error, started_at, finished_at
           from pos_sync_jobs where connection_id=$1 and org_id=$2 order by started_at desc limit 50""",
        conn_id, ctx.org_id)


@router.get("/connections/{conn_id}/errors")
async def connection_errors(conn_id: str, ctx: Ctx = Depends(require("manage_integrations"))):
    conn = await db.fetchval("select 1 from pos_connections where id=$1 and org_id=$2", conn_id, ctx.org_id)
    if not conn:
        raise HTTPException(404, "Connection not found")
    return await db.fetch(
        """select id, event_type, external_id, error, status, created_at
           from pos_sync_errors where connection_id=$1 and org_id=$2 and status='open'
           order by created_at desc limit 100""", conn_id, ctx.org_id)


# --------------------------------------------------------------------------
# Conflict review (T4.1) and inventory authority (T4.2).
# --------------------------------------------------------------------------
class ConflictDecision(BaseModel):
    action: str                      # resolve | dismiss
    note: str | None = None


class StoreMapIn(BaseModel):
    store_id: str
    branch_id: str


class AuthorityIn(BaseModel):
    branch_id: str
    connection_id: str | None = None   # None clears the authority for that branch


@router.get("/conflicts")
async def list_conflicts(status: str = "open", limit: int = 100,
                         ctx: Ctx = Depends(require("manage_integrations"))):
    """Everything Connect could not decide for itself, for the whole business.

    Until now a conflict was recorded faithfully and seen by nobody: an unmatched
    product, a store with no branch, a sale that looked like another source's. This
    is that queue. It is read for the organization rather than one connection,
    because an owner wants the list, not a tour of their connections.
    """
    if status not in ("open", "resolved", "dismissed"):
        raise HTTPException(400, "Unknown status")
    return await review.questions(ctx.org_id, status, limit)


@router.get("/conflicts/summary")
async def conflicts_summary(ctx: Ctx = Depends(require("manage_integrations"))):
    """One line per kind, so a screen can show a badge without reading the list."""
    rows = await db.fetch(
        """select kind, reason, count(*) n from pos_conflicts
           where org_id=$1 and status='open' group by kind, reason order by n desc""",
        ctx.org_id)
    return {"open": await review.waiting(ctx.org_id), "by_kind": rows}


@router.post("/conflicts/{conflict_id}")
async def decide_conflict(conflict_id: str, body: ConflictDecision,
                          ctx: Ctx = Depends(require("manage_integrations"))):
    """The owner's decision on one conflict, and nothing more.

    Deciding here closes the question; it never merges two sales or edits a number.
    Keeping two honest sales that the owner has seen is the safe outcome, and
    merging them is a judgement IDRAK does not make on their behalf — they
    delete or adjust in the app, where every such change is already audited.
    """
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
    product_id: str | None = None      # the shop's own product this item is
    create: bool = False               # or: it is a new one, add it


@router.post("/conflicts/{conflict_id}/product")
async def match_product(conflict_id: str, body: ProductMatchIn, background: BackgroundTasks,
                        ctx: Ctx = Depends(require("manage_integrations"))):
    """Say which product an unrecognised item is, and let what it held back in."""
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
async def list_stores(conn_id: str, ctx: Ctx = Depends(require("manage_integrations"))):
    """Every store this connection can see, and the branch its sales land in.

    A store with no branch is not a cosmetic gap. Every sale from it is refused
    with unmapped_store, and the sync reports a failure — correctly, because
    IDRAK will not guess which branch a sale belongs to.

    Until now there was no way to answer that question. branch_map is written
    while connecting, and connecting deliberately skips a store that already has
    history under the older name-matching scheme, so as not to split it. The
    result was a connection that could never import another sale and offered
    nobody a way to say where its sales go. This endpoint, and the POST beside
    it, are that way.
    """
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
    """Say which branch a store's sales belong to, and let the held ones in.

    Three refusals, each deliberate. A store the connection has never reported
    is refused, so a typo cannot create a mapping that silently matches nothing.
    A branch outside this organization is refused by the same query that reads
    it. And remapping a store that already has sales here is refused outright:
    moving it would split one shop's history across two branches and quietly
    restate every total that has already been shown. Disconnect and reconnect
    to start a store afresh.

    Mapping closes the open unmapped_store conflicts for that store and queues a
    sync, so the sales that were refused arrive without anyone pressing anything.
    """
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
    # A branch that has since been deleted holds nothing to split, and refusing
    # here would leave its store with no way back.
    if current and str(current) != str(body.branch_id) and await db.fetchval(
            "select 1 from branches where org_id=$1 and id::text=$2", ctx.org_id, str(current)):
        raise HTTPException(409, {
            "en": "That store is already mapped. Remapping would split its history "
                  "across two branches; disconnect and reconnect to start it afresh.",
            "ar": "هالمتجر مربوط من قبل. تغيير الربط بيقسم تاريخه بين فرعين. افصل النظام وارجع اربطه إذا بدك تبدأ من جديد."})
    async with db.transaction() as c:
        # jsonb_set cannot create a missing intermediate object, whatever
        # create_missing says: with no branch_map in config, setting
        # {branch_map, <store>} returned the config unchanged and the owner's
        # answer was silently dropped. The endpoint still answered ok, closed the
        # conflicts, wrote a successful audit entry and queued a sync, and the
        # very next sync refused the same sales with unmapped_store again —
        # which is exactly what happened to receipts 1-0007 and 1-0008 in
        # production. Merging the object in creates it when it is absent, so the
        # first mapping on a connection persists like any later one, and the
        # "already mapped" refusal below can finally see a previous value.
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
async def list_authority(ctx: Ctx = Depends(require("manage_integrations"))):
    """Who owns each branch's stock, and which other sources are only watching."""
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
    """Name the one source whose stock figures are this branch's truth, or clear it.

    At most one per branch, which the primary key enforces rather than this code.
    Clearing returns the branch to how it behaved before anyone chose: every
    connected source writes, which is what a single-source business wants and what
    every existing connection already does.
    """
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


@router.get("/connections/{conn_id}/observed-stock")
async def observed_stock(conn_id: str, limit: int = 200,
                         ctx: Ctx = Depends(require("manage_integrations"))):
    """What a non-authoritative source thinks the stock is, beside what IDRAK holds.

    For comparison only: nothing here has been written to inventory_levels, and no
    report or total reads it.
    """
    conn = await db.fetchval("select 1 from pos_connections where id=$1 and org_id=$2",
                             conn_id, ctx.org_id)
    if not conn:
        raise HTTPException(404, "Connection not found")
    return await db.fetch(
        """select o.branch_id, b.name as branch, p.name as product, p.sku,
                  o.quantity as source_quantity, il.quantity as idrak_quantity, o.snapshot_at
           from pos_inventory_observed o
           join products p on p.id = o.product_id
           join branches b on b.id = o.branch_id
           left join inventory_levels il on il.branch_id = o.branch_id and il.product_id = o.product_id
           where o.org_id=$1 and o.connection_id=$2
           order by b.name, p.name limit $3""",
        ctx.org_id, conn_id, max(1, min(int(limit), 500)))


@router.delete("/connections/{conn_id}")
async def disconnect(conn_id: str, request: Request, ctx: Ctx = Depends(require("manage_integrations"))):
    """قطع الاتصال: يوقف المزامنة ويُبقي كل البيانات. لا يوجد أي مسار حذف دائم:
    الفواتير والمرتجعات والمنتجات وسجلات الاتصال والمزامنة تبقى دائمًا (أي مستخدم، أي دور).
    طلب purge مرفوض من الخادم قبل أي تغيير، ويُسجَّل في التدقيق."""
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


async def _stop_at_source(conn, org_id: str) -> None:
    """Stop the source side too (sales stay): Loyverse webhooks + tokens, store API key + notifications."""
    if conn["provider_code"] == "loyverse":
        await loyverse_oauth.disconnect(dict(conn), org_id)
    elif conn["provider_code"] == "woocommerce":
        await woocommerce_auth.disconnect(dict(conn), org_id)
    elif (conn["config"] or {}).get("store_api_key"):
        await store_key.disconnect(dict(conn), org_id)


@router.post("/connections/{conn_id}/remove")
async def remove_connection(conn_id: str, ctx: Ctx = Depends(require("manage_integrations"))):
    """«إزالة النظام»: قطع الاتصال + إخفاؤه من الأنظمة النشطة. لا يحذف أي فاتورة أو
    مرتجع أو سجلّ مزامنة أو تدقيق؛ وإعادة الربط لاحقًا تستأنف بنفس هوية المصدر فلا تكرار."""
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
    """Check the store address + API key with the store itself. Nothing is saved."""
    await _allow_internal_tools(ctx)
    if not store_key.available_for(ctx.org_id):
        raise HTTPException(503, "Online store linking is not available")
    return JSONResponse(await store_key.test(body.store_url, body.api_key, ctx), headers={"Cache-Control": "no-store"})


@router.post("/store-key/connect")
async def store_key_connect(body: StoreKeyIn, ctx: Ctx = Depends(require("manage_integrations"))):
    """Link the store to THIS business; the key is stored encrypted and never returned."""
    await _allow_internal_tools(ctx)
    if not store_key.available_for(ctx.org_id):
        raise HTTPException(503, "Online store linking is not available")
    linked = await store_key.connect(body.store_url, body.api_key, ctx)
    conn = await db.fetchrow(f"select {_CONN_COLS} from pos_connections c where c.id=$1 and c.org_id=$2", linked["connection_id"], ctx.org_id)
    # Reconnect resumes from the saved cursor; a new link imports the history. Identity prevents duplicates either way.
    result = await pipeline.run_sync(ctx.org_id, ctx.user.id, dict(conn), trigger="manual" if linked["reconnected"] else "initial",
                                     initial=not linked["reconnected"])
    return JSONResponse({"connection": _public(await _detail(linked["connection_id"], ctx.org_id), ctx), "sync": result,
                         "reconnected": linked["reconnected"], "notifications": linked["notifications"]},
                        headers={"Cache-Control": "no-store"})


@router.post("/store/notify", status_code=202)
async def store_notify(request: Request):
    """Signed "store changed" signal for a store linked by API key (server-to-server).
    Per-key HMAC + time window + single-use nonce; carries no order data."""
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
    """Schedule stale connections and process one due window, including expired leases."""
    if not store_key.cron_authorized(request.headers.get("authorization")):
        raise HTTPException(401, "Unauthorized")
    # A link parked by an outage is excluded from schedule_due by the very error
    # that parked it, so it is offered its readmission first — otherwise a store
    # that came back on the air would wait for a merchant to notice.
    readmitted = await jobs.schedule_readmissions()
    scheduled = await jobs.schedule_due()
    # The catalogue and the stock on every tick too, not once a day: a price or a
    # balance changed in the shop is as much news as a sale is.
    for kind in jobs.STREAM_KINDS:
        await jobs.schedule_streams_due(kind, every=jobs.DUE_AFTER)
    # A source that gave up on our webhooks after an outage says nothing about it.
    # Asked every few hours, a shop is not left on the schedule for a day.
    await jobs.schedule_maintenance_due("webhook_health", every="6 hours")
    # Drain, do not sip, and in the order the records depend on each other.
    result = await jobs.drain()
    await jobs.run_maintenance(20, 40, ("webhook_health",))
    # A heartbeat, so that "did the scheduler actually run?" is answerable from
    # the logs of any host. Counts and a status only, never connection details.
    # The caller is named because two schedulers may be configured at once, and
    # "something ran" is not the same answer as "this one ran".
    caller = (request.headers.get("user-agent") or "unknown")[:40]
    # The observation itself, so the connection screen can stop calling a shop
    # manual-only while a scheduler is in fact driving it — and start again if
    # this stops being written.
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
    """Daily reconciliation and webhook health: queue what is due, then work the
    queue within this invocation's budget. Counts only, never connection details."""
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
    """Scheduled (Vercel Cron) pull of API-key stores that missed notifications.
    Authenticated only by CRON_SECRET; returns counts only, never connection details."""
    if not store_key.cron_authorized(request.headers.get("authorization")):
        raise HTTPException(401, "Unauthorized")
    if not store_key.available():
        return JSONResponse({"status": "disabled"}, headers={"Cache-Control": "no-store"})
    return JSONResponse(await store_key.catch_up_all(), headers={"Cache-Control": "no-store"})


@router.post("/catch-up")
async def catch_up(background: BackgroundTasks, ctx: Ctx = Depends(require("view_dashboard"))):
    """Bring this business's own connections up to date while somebody is looking.

    Asked for quietly by an open app every few minutes. The platform's scheduler
    keeps every shop current whether or not anyone is; this only shortens the wait
    for the person in front of the screen. Nothing is read that was read lately.
    """
    due = await jobs.enqueue_stale(ctx.org_id)
    for conn_id in due:
        background.add_task(jobs.refresh, ctx.org_id, conn_id)
    return {**await store_key.catch_up(ctx.org_id), "started": len(due)}


@router.post("/connections/{conn_id}/test")
async def test_connection(conn_id: str, ctx: Ctx = Depends(require("manage_integrations"))):
    """فحص اتصال حقيقي قبل الاعتماد: الوصول، جلب عيّنة، صحّة التحويل، ودعم
    webhook. لا يكتب أي بيانات (قراءة فقط)."""
    conn = await db.fetchrow(
        f"select {_CONN_COLS} from pos_connections c where c.id=$1 and c.org_id=$2", conn_id, ctx.org_id)
    if not conn:
        raise HTTPException(404, "Connection not found")
    if conn["status"] == "disconnected":
        raise HTTPException(409, "Connection is disconnected")
    return await pipeline.test_connection(dict(conn), ctx.org_id)


# استقبال webhook موقّع: التحقّق من التوقيع (HMAC) + حماية إعادة التشغيل +
# idempotency ثم التطبيق. لا نقطة ابتلاع مفتوحة: الطلب غير الموقّع يُرفَض 401،
# والموصّل بلا تحقّق توقيع (NotImplemented) يُرفَض 501.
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
    body = await request.body()
    try:
        result = await pipeline.run_webhook(conn["org_id"], None, dict(conn), dict(request.headers), body)
    except pipeline.WebhookRejected as exc:
        raise HTTPException(401, "Invalid webhook signature") from exc
    except NotImplementedError as exc:
        raise HTTPException(501, "Webhook verification not implemented for this connector") from exc
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from exc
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
        # What this consent actually permits, so the client is told to reconnect
        # instead of meeting a 403 it cannot interpret (T2.1).
        from ..services.pos import loyverse_oauth, woocommerce_auth
        conn["permissions"] = await loyverse_oauth.connection_scopes(dict(conn), org_id)
    return conn
