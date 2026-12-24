"""What a connection really brings, and what it honestly cannot (T5.2).

Two questions a merchant is entitled to a truthful answer to: *is this link
working right now*, and *what does it actually cover*. Both are derived here from
things that are true — the consent the source granted, the credentials actually
held, the job rows, the recorded errors — and never from a table of assumptions
about what a platform "should" support.

The rule that shapes all of it: **missing is not zero**. A platform that keeps no
cost of goods must be shown as not providing one, not as a cost of zero; stock
IDRAK was never allowed to read is unavailable, not empty. A zero is a fact about
the business; unavailable is a fact about the link, and conflating them is how a
report comes to lie.

Nothing here is shown as a percentage. There is no honest way to say a sync is
"62% done" when the source tells us only what changed since a timestamp, so the
only progress IDRAK shows is `last_success_at`, a real moment that really
happened.
"""

from __future__ import annotations

import datetime as dt

# The data types a merchant cares about, in the order they matter to them.
KINDS = ('sales', 'catalog', 'inventory', 'cost', 'customers', 'employees', 'expenses')

# Per kind: 'yes' (the link provides it), 'partial' (only in some cases, stated),
# 'no' (the platform does not provide it at all — never rendered as zero).
YES, PARTIAL, NO = 'yes', 'partial', 'no'

# The client-facing states (TECHNICAL_DESIGN §9), in the order they are
# checked: the most actionable wins, because a merchant can only act on one thing.
RECONNECT = 'needs_reconnection'
SYNCING = 'syncing'
DELAYED = 'update_delayed'
REVIEW = 'needs_review'
CONNECTED = 'connected'
DISCONNECTED = 'disconnected'

# How long a quiet connection stays "connected" before it is honestly "delayed".
# Generous on purpose: a shop that closes on Friday has not broken anything.
FRESHNESS_HOURS = 36

# Reasons a connection cannot recover by itself, so the state must ask for action.
RECONNECT_ERRORS = ('reconnect_required', 'revoked', 'invalid_grant', 'cost_policy_pending')

# Reasons the sync has stopped although the credentials are still good. A shop
# whose till was unplugged, or whose store went off the air, must never be told
# to reconnect: no amount of re-authorising fixes a cable, and sending a merchant
# through an OAuth round-trip to cure a network outage is a lie about the cause.
# These are therefore deliberately NOT in RECONNECT_ERRORS.
SOURCE_UNREACHABLE = 'source_unreachable'   # the source could not be reached
SYNC_FAILED = 'sync_failed'                 # IDRAK's own worker failed
SYNC_STOPPED_ERRORS = (SOURCE_UNREACHABLE, SYNC_FAILED)

# The job-level errors that mean "transport", not "this record is wrong".
TRANSPORT_ERRORS = ('temporarily_unavailable', 'worker_error', 'lease_expired')

# How the sync itself is doing, which is a finer question than the badge: a link
# can be healthy, trying again by itself, stopped until something changes, or
# waiting on the merchant. Only the last of those is the merchant's to act on.
SYNC_OK, SYNC_RETRYING, SYNC_STOPPED, SYNC_BLOCKED = 'ok', 'retrying', 'stopped', 'blocked'


def _as_aware(value):
    """A timestamp from the database, made comparable; None stays None."""
    if not isinstance(value, dt.datetime):
        return None
    return value.replace(tzinfo=dt.timezone.utc) if value.tzinfo is None else value


def _job_still_speaks_for(job: dict | None, last_success) -> bool:
    """Whether a job row is still the newest word on this connection.

    A failure that predates a later success is history, not news: a webhook or a
    catch-up window can succeed without ever writing a job row, and a stale
    `failed` must not be allowed to paint a working link as broken. So the job
    is believed only while nothing has succeeded after it.
    """
    if not job:
        return False
    at, done = _as_aware(job.get('at')), _as_aware(last_success)
    if at is None:
        return False
    return done is None or at >= done


def sync_health(conn: dict, job: dict | None = None,
                permissions: dict | None = None) -> dict:
    """Why the sync is or is not running, in four honest kinds.

    `job` is the newest sales job of this connection, if one is known. The
    connection's own `last_error` is the durable record — written when a retry
    budget runs out — and the job row adds the one thing a column cannot say:
    whether another attempt is still coming.
    """
    if conn.get('status') == 'disconnected':
        return {'health': SYNC_OK, 'reason': None, 'attempts': 0,
                'last_success_at': conn.get('last_success_at')}
    error = (conn.get('last_error') or '').strip() or None
    last_success = conn.get('last_success_at')
    fresh = _job_still_speaks_for(job, last_success)
    job_error = ((job or {}).get('error') or '').strip() or None
    health, reason = SYNC_OK, None
    if error in RECONNECT_ERRORS or (permissions or {}).get('needs_reconsent'):
        health, reason = SYNC_BLOCKED, error or 'reconnect_required'
    elif fresh and (job or {}).get('state') == 'failed' and job_error in TRANSPORT_ERRORS:
        # The retry budget is spent. Nothing tries again until a readmission.
        health, reason = SYNC_STOPPED, error if error in SYNC_STOPPED_ERRORS else SYNC_FAILED
    elif error in SYNC_STOPPED_ERRORS:
        health, reason = SYNC_STOPPED, error
    elif fresh and (job or {}).get('state') in ('queued', 'leased') and job_error in TRANSPORT_ERRORS:
        # It failed, but its own budget will try again: late, not broken.
        health, reason = SYNC_RETRYING, job_error
    elif error:
        health, reason = SYNC_RETRYING, error
    return {'health': health, 'reason': reason,
            'attempts': int((job or {}).get('attempts') or 0) if fresh else 0,
            'last_success_at': last_success}


def _never_from_a_platform_that_has_none() -> dict:
    """Both supported platforms keep no operating expenses and no purchase orders.

    Stated here once so no screen has to guess, and so Money Leaks and the
    Reorder Planner can say "not from this link" rather than imply zero.
    """
    return {'expenses': NO}


def _loyverse(permissions: dict | None) -> dict:
    """Derived from the consent Loyverse actually granted, scope by scope.

    A merchant who approved the original three scopes and nothing since has a
    working sales link and no catalogue, stock or staff — which is exactly what
    this says, so the UI can offer reconnection instead of showing empty stock.
    """
    caps = ((permissions or {}).get('capabilities') or {})
    return {'sales': YES if caps.get('sales', True) else NO,
            'catalog': YES if caps.get('catalog') else NO,
            'inventory': YES if caps.get('inventory') else NO,
            # Loyverse states a cost per item, and only with the items scope.
            'cost': YES if caps.get('catalog') else NO,
            'customers': YES,
            'employees': YES if caps.get('employees') else NO,
            **_never_from_a_platform_that_has_none()}


def _woocommerce() -> dict:
    """The documented v3 API, nothing assumed beyond it.

    Stock is `partial` because WooCommerce reports a quantity only for products
    whose stock it manages; for the rest it reports a status, and reading
    `outofstock` as a zero would invent a count the store never kept. Cost is
    `partial` for the same reason: WooCommerce keeps one only when the merchant
    turned the setting on, and only for the products they filled in. A sale
    without one is imported in full and its cost recorded as unknown.
    """
    return {'sales': YES, 'catalog': YES, 'inventory': PARTIAL, 'cost': PARTIAL,
            'customers': YES, 'employees': NO,
            **_never_from_a_platform_that_has_none()}


def _lab_or_store(provider_code: str) -> dict:
    """Internal tooling and the API-key store: unchanged from how they behave."""
    return {'sales': YES, 'catalog': YES, 'inventory': YES, 'cost': YES,
            'customers': YES, 'employees': NO, 'expenses': NO}


def data_coverage(conn: dict, permissions: dict | None = None) -> dict:
    """What this link covers, as its own granted access makes true."""
    code = conn.get('provider_code') or ''
    if code == 'loyverse':
        return _loyverse(permissions)
    if code == 'woocommerce':
        return _woocommerce()
    return _lab_or_store(code)


def updates_by(conn: dict, *, webhook_secret: bool = False) -> str:
    """'webhook', 'polling' or 'manual' — never flattered.

    A webhook is reported only where one can really deliver: IDRAK registers its
    own, at Loyverse and at a WooCommerce store whose owner approved it, and the
    connection records the ones the source confirmed. Without that, polling is
    the truth and is what the merchant is told, so nobody waits for an update
    that was never going to arrive.
    """
    cfg = conn.get('config') or {}
    if conn.get('status') == 'disconnected':
        return 'manual'
    if cfg.get('webhooks') or cfg.get('webhook_ids') or webhook_secret:
        return 'webhook'
    return 'polling' if cfg.get('auto_sync') or cfg.get('autosync') else 'manual'


def instant_updates(conn: dict) -> str | None:
    """Where a WooCommerce store stands with instant updates, or None elsewhere.

    'on'         the store confirmed the webhooks;
    'setting_up' approved, and the store has not been asked yet;
    'problem'    approved, and the store would not hold them: read on the
                 schedule meanwhile, and tried again;
    'off'        the owner approved reading only, and may turn them on.
    """
    if conn.get('provider_code') != 'woocommerce' or conn.get('status') == 'disconnected':
        return None
    cfg = conn.get('config') or {}
    if cfg.get('key_scope') != 'read_write':
        return 'off'
    if cfg.get('webhooks'):
        return 'on'
    return 'problem' if cfg.get('webhooks_checked') else 'setting_up'


def state(conn: dict, *, running: bool = False, open_errors: int = 0,
          permissions: dict | None = None, job: dict | None = None,
          now: dt.datetime | None = None) -> str:
    """One of the four states, from real rows only.

    Order matters: something the merchant must act on outranks something that is
    merely late, and being late outranks a reassuring green tick. An insufficient
    consent is a reconnection, not an error to shrug at, because no amount of
    waiting will grant a scope.
    """
    status = conn.get('status')
    if status == 'disconnected':
        return DISCONNECTED
    error = (conn.get('last_error') or '').strip()
    if error in RECONNECT_ERRORS or (permissions or {}).get('needs_reconsent'):
        return RECONNECT
    if running:
        return SYNCING
    if error:
        return DELAYED
    if sync_health(conn, job, permissions)['health'] == SYNC_STOPPED:
        # The column may not carry it -- a window that died before this was
        # written, or a job that ended somewhere that does not touch the
        # connection. A spent budget is still a stopped link, and a stopped
        # link is never a green tick.
        return DELAYED
    last = conn.get('last_success_at')
    if last is None:
        # Nothing has ever succeeded. Not an error yet — a link that has not
        # delivered — but never reported as up to date.
        return DELAYED if status in ('error', 'paused') else SYNCING if status == 'pending' else DELAYED
    if isinstance(last, dt.datetime):
        moment = now or dt.datetime.now(dt.timezone.utc)
        if last.tzinfo is None:
            last = last.replace(tzinfo=dt.timezone.utc)
        if (moment - last) > dt.timedelta(hours=FRESHNESS_HOURS):
            return DELAYED
    if open_errors:
        # Everything is arriving on time and some of it is waiting for an answer.
        # That is not a late sync, and calling it one sent the shop to check a
        # connection that had nothing wrong with it.
        return REVIEW
    return CONNECTED


def summary(conn: dict, *, running: bool = False, open_errors: int = 0,
            permissions: dict | None = None, webhook_secret: bool = False,
            job: dict | None = None, now: dt.datetime | None = None) -> dict:
    """The whole honest picture of one connection, for the browser.

    Deliberately without: any percentage, any estimated finish time, any
    "up to date" that is not backed by `last_success_at`, and anything that could
    carry a credential — only the shapes of what is covered and what is not.
    """
    cov = data_coverage(conn, permissions)
    return {'state': state(conn, running=running, open_errors=open_errors,
                           permissions=permissions, job=job, now=now),
            'coverage': cov,
            'unavailable': [k for k in KINDS if cov.get(k) == NO],
            'partial': [k for k in KINDS if cov.get(k) == PARTIAL],
            'updates_by': updates_by(conn, webhook_secret=webhook_secret),
            'instant_updates': instant_updates(conn),
            'last_success_at': conn.get('last_success_at'),
            'sync': sync_health(conn, job, permissions),
            'needs_reconsent': bool((permissions or {}).get('needs_reconsent'))}
