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

# The four client-facing states (TECHNICAL_DESIGN §9), in the order they are
# checked: the most actionable wins, because a merchant can only act on one thing.
RECONNECT = 'needs_reconnection'
SYNCING = 'syncing'
DELAYED = 'update_delayed'
CONNECTED = 'connected'
DISCONNECTED = 'disconnected'

# How long a quiet connection stays "connected" before it is honestly "delayed".
# Generous on purpose: a shop that closes on Friday has not broken anything.
FRESHNESS_HOURS = 36

# Reasons a connection cannot recover by itself, so the state must ask for action.
RECONNECT_ERRORS = ('reconnect_required', 'revoked', 'invalid_grant', 'cost_policy_pending')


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
    """A read key over the documented v3 API, nothing assumed beyond it.

    Stock is `partial` because WooCommerce reports a quantity only for products
    whose stock it manages; for the rest it reports a status, and reading
    `outofstock` as a zero would invent a count the store never kept. Cost is
    `no` because WooCommerce core keeps no cost of goods at all — the sale is
    imported in full and its cost recorded as unknown.
    """
    return {'sales': YES, 'catalog': YES, 'inventory': PARTIAL, 'cost': NO,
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

    A webhook is reported only where one can really deliver: Loyverse registers
    its own and the connection records it, and a WooCommerce store can only be
    near-real-time if the merchant created the hook themselves and gave IDRAK the
    secret, because a read key cannot create one. Without that, polling is the
    truth and is what the merchant is told, so nobody waits for an update that
    was never going to arrive.
    """
    cfg = conn.get('config') or {}
    if conn.get('status') == 'disconnected':
        return 'manual'
    if cfg.get('webhooks') or cfg.get('webhook_ids') or webhook_secret:
        return 'webhook'
    return 'polling' if cfg.get('auto_sync') or cfg.get('autosync') else 'manual'


def state(conn: dict, *, running: bool = False, open_errors: int = 0,
          permissions: dict | None = None, now: dt.datetime | None = None) -> str:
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
    if error or open_errors:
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
    return CONNECTED


def summary(conn: dict, *, running: bool = False, open_errors: int = 0,
            permissions: dict | None = None, webhook_secret: bool = False,
            now: dt.datetime | None = None) -> dict:
    """The whole honest picture of one connection, for the browser.

    Deliberately without: any percentage, any estimated finish time, any
    "up to date" that is not backed by `last_success_at`, and anything that could
    carry a credential — only the shapes of what is covered and what is not.
    """
    cov = data_coverage(conn, permissions)
    return {'state': state(conn, running=running, open_errors=open_errors,
                           permissions=permissions, now=now),
            'coverage': cov,
            'unavailable': [k for k in KINDS if cov.get(k) == NO],
            'partial': [k for k in KINDS if cov.get(k) == PARTIAL],
            'updates_by': updates_by(conn, webhook_secret=webhook_secret),
            'last_success_at': conn.get('last_success_at'),
            'needs_reconsent': bool((permissions or {}).get('needs_reconsent'))}
