from __future__ import annotations

import datetime as dt

KINDS = ('sales', 'catalog', 'inventory', 'cost', 'customers', 'employees', 'expenses')

YES, PARTIAL, NO = 'yes', 'partial', 'no'

RECONNECT = 'needs_reconnection'
SYNCING = 'syncing'
DELAYED = 'update_delayed'
REVIEW = 'needs_review'
CONNECTED = 'connected'
DISCONNECTED = 'disconnected'

PUSHED = ('store_api', 'file_export')

FRESHNESS_HOURS = 36

RECONNECT_ERRORS = ('reconnect_required', 'revoked', 'invalid_grant', 'cost_policy_pending')

SOURCE_UNREACHABLE = 'source_unreachable'
SYNC_FAILED = 'sync_failed'
SYNC_STOPPED_ERRORS = (SOURCE_UNREACHABLE, SYNC_FAILED)

TRANSPORT_ERRORS = ('temporarily_unavailable', 'worker_error', 'lease_expired')

SYNC_OK, SYNC_RETRYING, SYNC_STOPPED, SYNC_BLOCKED = 'ok', 'retrying', 'stopped', 'blocked'


def _as_aware(value):
    if not isinstance(value, dt.datetime):
        return None
    return value.replace(tzinfo=dt.timezone.utc) if value.tzinfo is None else value


def _job_still_speaks_for(job: dict | None, last_success) -> bool:
    if not job:
        return False
    at, done = _as_aware(job.get('at')), _as_aware(last_success)
    if at is None:
        return False
    return done is None or at >= done


def sync_health(conn: dict, job: dict | None = None,
                permissions: dict | None = None) -> dict:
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
        health, reason = SYNC_STOPPED, error if error in SYNC_STOPPED_ERRORS else SYNC_FAILED
    elif error in SYNC_STOPPED_ERRORS:
        health, reason = SYNC_STOPPED, error
    elif fresh and (job or {}).get('state') in ('queued', 'leased') and job_error in TRANSPORT_ERRORS:
        health, reason = SYNC_RETRYING, job_error
    elif error:
        health, reason = SYNC_RETRYING, error
    return {'health': health, 'reason': reason,
            'attempts': int((job or {}).get('attempts') or 0) if fresh else 0,
            'last_success_at': last_success}


def _never_from_a_platform_that_has_none() -> dict:
    return {'expenses': NO}


def _loyverse(permissions: dict | None) -> dict:
    caps = ((permissions or {}).get('capabilities') or {})
    return {'sales': YES if caps.get('sales', True) else NO,
            'catalog': YES if caps.get('catalog') else NO,
            'inventory': YES if caps.get('inventory') else NO,
            'cost': YES if caps.get('catalog') else NO,
            'customers': YES,
            'employees': YES if caps.get('employees') else NO,
            **_never_from_a_platform_that_has_none()}


def _woocommerce() -> dict:
    return {'sales': YES, 'catalog': YES, 'inventory': PARTIAL, 'cost': PARTIAL,
            'customers': YES, 'employees': NO,
            **_never_from_a_platform_that_has_none()}


def _pushed(conn: dict) -> dict:
    stock = (conn.get('config') or {}).get('sales_adjust_inventory') is False
    return {'sales': YES, 'catalog': YES, 'inventory': YES if stock else PARTIAL, 'cost': PARTIAL,
            'customers': YES, 'employees': PARTIAL if conn.get('provider_code') == 'file_export' else NO, **_never_from_a_platform_that_has_none()}


def _lab_or_store(provider_code: str) -> dict:
    return {'sales': YES, 'catalog': YES, 'inventory': YES, 'cost': YES,
            'customers': YES, 'employees': NO, 'expenses': NO}


def data_coverage(conn: dict, permissions: dict | None = None) -> dict:
    code = conn.get('provider_code') or ''
    if code == 'loyverse':
        return _loyverse(permissions)
    if code == 'woocommerce':
        return _woocommerce()
    if code in PUSHED:
        return _pushed(conn)
    return _lab_or_store(code)


def updates_by(conn: dict, *, webhook_secret: bool = False) -> str:
    cfg = conn.get('config') or {}
    if conn.get('status') == 'disconnected':
        return 'manual'
    if conn.get('provider_code') in PUSHED:
        return 'webhook'
    if cfg.get('webhooks') or cfg.get('webhook_ids') or webhook_secret:
        return 'webhook'
    return 'polling' if cfg.get('auto_sync') or cfg.get('autosync') else 'manual'


def instant_updates(conn: dict) -> str | None:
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
        return DELAYED
    if conn.get('provider_code') in PUSHED:
        return REVIEW if open_errors else CONNECTED
    last = conn.get('last_success_at')
    if last is None:
        return DELAYED if status in ('error', 'paused') else SYNCING if status == 'pending' else DELAYED
    if isinstance(last, dt.datetime):
        moment = now or dt.datetime.now(dt.timezone.utc)
        if last.tzinfo is None:
            last = last.replace(tzinfo=dt.timezone.utc)
        if (moment - last) > dt.timedelta(hours=FRESHNESS_HOURS):
            return DELAYED
    if open_errors:
        return REVIEW
    return CONNECTED


def summary(conn: dict, *, running: bool = False, open_errors: int = 0,
            permissions: dict | None = None, webhook_secret: bool = False,
            job: dict | None = None, now: dt.datetime | None = None) -> dict:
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
