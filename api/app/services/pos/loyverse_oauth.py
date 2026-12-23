"""Loyverse OAuth 2.0 (authorization code), encrypted tokens, account binding, webhooks.

Flow (same protections as the Lab redirect flow):
1. authorize: signed request bound to org + user + sha256(state), 10 minutes;
   the browser goes to https://api.loyverse.com/oauth/authorize with the EXACT
   registered redirect_uri and the state.
2. Loyverse sends the owner back to the IDRAK callback page (?code&state); the
   page checks the state it stored and posts code + request + state here.
3. connect: re-verifies request + state against the signed-in user and org,
   exchanges the code SERVER-TO-SERVER with the client secret, reads the
   merchant (currency must match the organization) and its stores, binds the
   Loyverse account to this organization ONLY, stores tokens encrypted
   (Fernet, IDRAK_CONNECT_ENCRYPTION_KEY), and registers a receipts.update
   webhook owned by the app (signed by Loyverse).
Tokens never reach the browser or logs. Access tokens are refreshed under a
per-account advisory lock (refresh tokens may rotate). A revoked or lapsed
account marks the connection as needing reconnection.

Configuration (server only): LOYVERSE_ENABLED=on, LOYVERSE_CLIENT_ID,
LOYVERSE_CLIENT_SECRET, LOYVERSE_REDIRECT_URI (exact registered HTTPS URL),
LOYVERSE_WEBHOOK_URL (HTTPS URL of /integrations/loyverse/webhook).
"""
from __future__ import annotations

import base64
import datetime as dt
import hashlib
import hmac
import json
import logging
import os
import re
import secrets
import time
from urllib.parse import urlencode, urlsplit
from uuid import UUID, uuid4

import httpx
from fastapi import HTTPException

from ... import db
from . import jobs, loyverse, pairing

AUTHORIZE_URL = 'https://api.loyverse.com/oauth/authorize'
TOKEN_URL = 'https://api.loyverse.com/oauth/token'
# Least privilege, in the order of value set out in TECHNICAL_DESIGN §3. Every
# string is a documented Loyverse read permission; no write permission is asked
# for. Widening this tuple invalidates existing consent — see missing_scopes.
CORE_SCOPES = ('MERCHANT_READ', 'STORES_READ', 'RECEIPTS_READ')
WIDER_SCOPES = ('ITEMS_READ', 'INVENTORY_READ', 'TAXES_READ', 'PAYMENT_TYPES_READ',
                'SUPPLIERS_READ', 'CUSTOMERS_READ', 'EMPLOYEES_READ')
SCOPES = CORE_SCOPES + WIDER_SCOPES
# What each capability needs. A connection granted less is not asked to do it:
# calling anyway would spend the merchant's rate budget to earn a 403.
CAPABILITY_SCOPES = {'sales': ('RECEIPTS_READ',), 'catalog': ('ITEMS_READ',),
                     'inventory': ('INVENTORY_READ',), 'employees': ('EMPLOYEES_READ',)}
# One event per webhook (documented), each worth having only with its scope.
WEBHOOK_EVENTS = {'receipts.update': 'sales', 'items.update': 'catalog',
                  'inventory_levels.update': 'inventory'}
TTL = 600
IMPORT_DAYS = 30
# The client chooses how far back the first import reaches (T2.4). Loyverse
# documents created_at_min/updated_at_min with no lower bound, so the limit here
# is IDRAK's own: a sane ceiling, and whole months because that is what the
# wizard offers. How much history the merchant's own account really holds is
# unverified until T0.2.
IMPORT_MONTHS_MAX = 36
IMPORT_MONTHS_CHOICES = (1, 3, 6, 12, 24, 36)
_STATE = re.compile(r'[A-Za-z0-9_-]{43}')
_ACCOUNT = re.compile(r'[A-Za-z0-9-]{1,64}')
PROVIDER = 'loyverse'


def _https(name):
    value = os.environ.get(name, '').strip()
    parts = urlsplit(value)
    if parts.scheme != 'https' or not parts.hostname or parts.username or parts.password or parts.fragment:
        raise ValueError(name)
    return value


_LOGGED = False


def _log_config_once(cfg):
    """One log line per process with the NON-secret addresses only, so the deployed
    configuration can be verified from runtime logs (no client id/secret values)."""
    global _LOGGED
    if not _LOGGED:
        _LOGGED = True
        import logging
        logging.getLogger(__name__).warning('loyverse config: redirect_uri=%s webhook_url=%s client_id_len=%d',
                                            cfg['redirect_uri'], cfg['webhook_url'], len(cfg['client_id']))


def config() -> dict:
    """All-or-nothing server configuration; never echoed to clients."""
    if os.environ.get('LOYVERSE_ENABLED', 'off').strip().lower() != 'on':
        raise HTTPException(503, 'Loyverse is not available')
    try:
        cid, secret = os.environ['LOYVERSE_CLIENT_ID'].strip(), os.environ['LOYVERSE_CLIENT_SECRET'].strip()
        if not cid or len(secret) < 16:
            raise ValueError()
        cfg = {'client_id': cid, 'client_secret': secret, 'redirect_uri': _https('LOYVERSE_REDIRECT_URI'),
               'webhook_url': _https('LOYVERSE_WEBHOOK_URL')}
        _log_config_once(cfg)
        return cfg
    except (KeyError, ValueError):
        raise HTTPException(503, 'Loyverse is not available') from None


def available() -> bool:
    try:
        config(); pairing.cipher()
        return True
    except HTTPException:
        return False


def _state_key() -> bytes:
    # Derived from the encryption key; separate purpose label.
    pairing.cipher()  # validates the configured key
    return hmac.new(os.environ['IDRAK_CONNECT_ENCRYPTION_KEY'].encode(), b'idrak-loyverse-oauth-v1', hashlib.sha256).digest()


def new_authorization(org_id, user_id, locale) -> dict:
    cfg = config()
    state = secrets.token_urlsafe(32)
    data = {'aud': 'idrak-loyverse-oauth-v1', 'org': str(org_id), 'user': str(user_id), 'nonce': str(uuid4()),
            'exp': int(time.time()) + TTL, 'sh': hashlib.sha256(state.encode()).hexdigest(), 'lang': locale if locale in ('ar', 'en') else 'ar'}
    encoded = base64.urlsafe_b64encode(json.dumps(data, separators=(',', ':')).encode()).decode()
    intent = encoded + '.' + hmac.new(_state_key(), encoded.encode(), hashlib.sha256).hexdigest()
    url = AUTHORIZE_URL + '?' + urlencode({'client_id': cfg['client_id'], 'scope': ' '.join(SCOPES), 'response_type': 'code',
                                            'redirect_uri': cfg['redirect_uri'], 'state': state})
    return {'authorize_url': url, 'intent': intent, 'state': state, 'expires_at': data['exp']}


def validate_intent(intent, state, org_id, user_id) -> dict:
    try:
        if not isinstance(intent, str) or len(intent) > 2048 or not isinstance(state, str) or not _STATE.fullmatch(state):
            raise ValueError()
        encoded, sig = intent.split('.')
        if not hmac.compare_digest(hmac.new(_state_key(), encoded.encode(), hashlib.sha256).hexdigest(), sig):
            raise ValueError()
        data = json.loads(base64.urlsafe_b64decode(encoded))
        if data['aud'] != 'idrak-loyverse-oauth-v1' or data['org'] != str(org_id) or data['user'] != str(user_id):
            raise ValueError()
        if type(data['exp']) is not int or not time.time() < data['exp'] <= time.time() + TTL + 5:
            raise ValueError()
        if not hmac.compare_digest(hashlib.sha256(state.encode()).hexdigest(), data['sh']):
            raise ValueError()
        UUID(data['nonce'])
        return data
    except (ValueError, KeyError, TypeError):
        raise HTTPException(400, 'Invalid or expired Loyverse authorization for this user and organization') from None


def _tokens_from(resp: dict) -> dict:
    try:
        access, refresh = resp['access_token'], resp.get('refresh_token')
        expires = int(resp.get('expires_in') or 0)
        if not isinstance(access, str) or not 8 <= len(access) <= 4096 or str(resp.get('token_type', 'Bearer')).lower() != 'bearer':
            raise ValueError()
        if refresh is not None and (not isinstance(refresh, str) or len(refresh) > 4096):
            raise ValueError()
        return {'access_token': access, 'refresh_token': refresh, 'expires_at': int(time.time()) + max(60, expires),
                'scope': str(resp.get('scope') or '')}
    except (KeyError, ValueError, TypeError):
        raise HTTPException(502, 'Unexpected Loyverse token response') from None


async def _token_request(form: dict, transport=None) -> dict:
    try:
        async with httpx.AsyncClient(timeout=20, follow_redirects=False, trust_env=False, transport=transport) as c:
            r = await c.post(TOKEN_URL, data=form, headers={'Accept': 'application/json'})
    except httpx.HTTPError:
        raise HTTPException(502, 'Loyverse is unreachable; try again') from None
    if r.status_code in (400, 401):
        raise loyverse.SourceAuthError('Loyverse rejected the authorization')
    if r.status_code != 200 or len(r.content) > 20000:
        raise HTTPException(502, 'Loyverse token service unavailable; try again')
    return _tokens_from(r.json())


def _encrypt(tokens: dict) -> str:
    return pairing.cipher().encrypt(json.dumps(tokens).encode()).decode()


def _decrypt(blob: str) -> dict:
    return json.loads(pairing.cipher().decrypt(blob.encode()))


def valid_code(code) -> bool:
    """Loyverse documents no format for the authorization code: only sane bounds here;
    the exchange at Loyverse (single-use, bound to our redirect_uri and secret) decides."""
    return isinstance(code, str) and 1 <= len(code) <= 4096 and not any(ch.isspace() or ord(ch) < 32 or ord(ch) == 127 for ch in code)


def import_start(months=None, since=None, *, now=None) -> str:
    """The first import's start, as the client chose it (T2.4).

    An explicit date wins over a number of months; both are clamped to the
    ceiling and to now, so neither a typo nor a future date can ask for a window
    the source cannot serve. The result is the documented UTC format.
    """
    moment = now or dt.datetime.now(dt.timezone.utc)
    floor = moment - dt.timedelta(days=IMPORT_MONTHS_MAX * 31)
    if since is not None:
        try:
            parsed = dt.datetime.fromisoformat(str(since).replace('Z', '+00:00'))
        except ValueError:
            raise HTTPException(400, 'Invalid import start date') from None
        if parsed.tzinfo is None:
            parsed = parsed.replace(tzinfo=dt.timezone.utc)
        start = min(max(parsed.astimezone(dt.timezone.utc), floor), moment)
    elif months is not None:
        if not isinstance(months, int) or isinstance(months, bool) or months < 1:
            raise HTTPException(400, 'Invalid import range')
        start = moment - dt.timedelta(days=min(months, IMPORT_MONTHS_MAX) * 31)
    else:
        start = moment - dt.timedelta(days=IMPORT_DAYS)
    return start.strftime('%Y-%m-%dT%H:%M:%S.000Z')


async def connect(code: str, intent: str, state: str, ctx, transport=None, api_transport=None,
                  *, import_months=None, import_since=None) -> dict:
    validate_intent(intent, state, ctx.org_id, ctx.user.id)
    # Validated before the code is spent, so a bad range cannot burn the approval.
    chosen_since = import_start(import_months, import_since)
    cfg = config()
    if not valid_code(code):
        raise HTTPException(400, 'Invalid authorization code')
    try:
        tokens = await _token_request({'client_id': cfg['client_id'], 'client_secret': cfg['client_secret'],
                                       'redirect_uri': cfg['redirect_uri'], 'code': code, 'grant_type': 'authorization_code'}, transport)
    except loyverse.SourceAuthError:
        raise HTTPException(409, 'The Loyverse approval is invalid, expired or already used') from None
    import anyio
    # What the merchant actually approved, as the token response reports it.
    granted = tokens.get('scope') or ''
    client = loyverse.Client(tokens['access_token'], transport=api_transport)
    try:
        merchant = await anyio.to_thread.run_sync(client.merchant)
        stores = await anyio.to_thread.run_sync(client.stores)
    except loyverse.SourceAuthError:
        raise HTTPException(403, 'Loyverse did not grant the required permissions') from None
    except loyverse.SourceTemporaryError:
        raise HTTPException(502, 'Loyverse is unreachable; try again') from None
    merchant_id = str(merchant.get('id') or '')
    if not _ACCOUNT.fullmatch(merchant_id):
        raise HTTPException(502, 'Unexpected Loyverse merchant response')
    currency = ((merchant.get('currency') or {}).get('code') or '').upper()
    org_currency = await db.fetchval('select currency from organizations where id=$1', ctx.org_id)
    if not currency or currency != (org_currency or '').upper():
        raise HTTPException(409, f'This Loyverse account uses {currency or "an unknown currency"}, but this business uses {org_currency}')
    active = [s for s in stores if isinstance(s, dict) and s.get('id') and not s.get('deleted_at')]
    names = {str(s['id']): str(s.get('name') or 'Store')[:60] for s in active}
    encrypted = _encrypt(tokens)
    async with db.transaction() as c:
        await c.execute('SELECT pg_advisory_xact_lock(hashtext($1))', 'loyverse:' + merchant_id)
        bound = await c.fetchrow('SELECT org_id FROM pos_oauth_credentials WHERE provider_code=$1 AND account_ref=$2 FOR UPDATE', PROVIDER, merchant_id)
        if bound and str(bound['org_id']) != str(ctx.org_id):
            raise HTTPException(409, 'This Loyverse account is already linked to another business')
        await c.execute('''INSERT INTO pos_oauth_credentials(provider_code,account_ref,org_id,credentials_encrypted,created_by)
                           VALUES($1,$2,$3,$4,$5) ON CONFLICT(provider_code,account_ref) DO UPDATE
                           SET credentials_encrypted=excluded.credentials_encrypted, updated_at=now()''',
                        PROVIDER, merchant_id, ctx.org_id, encrypted, ctx.user.id)
        row = await c.fetchrow('''SELECT id, config FROM pos_connections WHERE org_id=$1 AND provider_code=$2 AND account_ref=$3
                                  ORDER BY created_at LIMIT 1 FOR UPDATE''', ctx.org_id, PROVIDER, merchant_id)
        since = chosen_since
        previous = row['config'] or {} if row else {}
        branch_map = dict(previous.get('branch_map') or {})
        # A legacy store may already have sales on a branch chosen by name.
        # Leave it for review rather than silently splitting its history.
        legacy_stores = set(previous.get('allowed_store_ids') or [])
        for store_id, name in names.items():
            if store_id not in branch_map and store_id not in legacy_stores:
                branch_id = await c.fetchval(
                    'INSERT INTO branches(org_id,name,name_ar) VALUES($1,$2,$2) RETURNING id',
                    ctx.org_id, name)
                branch_map[store_id] = str(branch_id)
        # The shop owns its stock: it publishes absolute levels under
        # INVENTORY_READ, so a sale here must not also move a balance the source
        # will restate. A real merchant proved the cost of the old default -
        # -9.000 of an item the shop does not track, invented from sales alone.
        # The Lab, the store key and WooCommerce refuse this for the same reason.
        conf = {'channel': 'in_store', 'auto_sync': True, 'autosync': 'webhook', 'store_names': names,
                'sales_adjust_inventory': False,
                'branch_map': branch_map,
                'allowed_store_ids': sorted(names), 'currency': currency, 'import_since': since}
        if row:
            cid = row['id']
            await c.execute("UPDATE pos_connections SET status='connected', config=$3, last_error=null, updated_at=now() WHERE id=$1 AND org_id=$2",
                            cid, ctx.org_id, {**(row['config'] or {}), **conf,
                                              # Reconnecting never narrows the history already
                                              # imported; choosing a longer range widens it.
                                              'import_since': min(
                                                  [x for x in ((row['config'] or {}).get('import_since'), since) if x])})
        else:
            cid = await c.fetchval('''INSERT INTO pos_connections(org_id,provider_code,account_ref,display_name,status,config,created_by)
                                      VALUES($1,$2,$3,$4,'connected',$5,$6) RETURNING id''',
                                   ctx.org_id, PROVIDER, merchant_id, str(merchant.get('business_name') or 'Loyverse')[:60], conf, ctx.user.id)
        if row:
            # Fence a worker still using the previous authorization.
            await jobs.cancel(c, ctx.org_id, cid)
        await jobs.enqueue(ctx.org_id, cid, conn=c, user_id=ctx.user.id,
                           kind='incremental' if row else 'initial_import',
                           trigger='manual' if row else 'initial')
        # Catalogue and stock are pulled once the sales cursor is set, and only
        # for the permissions this merchant actually granted.
        for stream in ('catalog', 'inventory'):
            if capability_available(granted, stream):
                await c.execute(
                    """insert into pos_jobs(org_id, connection_id, kind, payload)
                       values($1,$2,$3,'{"trigger":"initial"}'::jsonb)
                       on conflict (org_id, connection_id, kind)
                           where kind in ('catalog','inventory') and state in ('queued','leased')
                       do nothing""", ctx.org_id, cid, stream)
    subscribe = tuple(event for event, capability in WEBHOOK_EVENTS.items()
                      if capability_available(granted, capability))
    webhook = await ensure_webhook(merchant_id, tokens['access_token'], cfg, api_transport,
                                   org_id=ctx.org_id, events=subscribe)
    await db.audit(ctx.org_id, ctx.user.id, 'pos.loyverse_connected', 'pos_connection', str(cid),
                   {'stores': len(names), 'webhook': bool(webhook),
                    'granted': sorted(scope_set(granted)), 'subscribed': list(subscribe)})
    return {'connection_id': str(cid), 'name': str(merchant.get('business_name') or 'Loyverse')[:60],
            'stores': [{'name': n} for n in names.values()], 'automatic_updates': bool(webhook)}


def webhook_list(data) -> list[dict]:
    """GET /webhooks/ list. Observed on the real API (2026-11-27): {"webhooks": [...]}.
    The reference shows a bare array; both are accepted, anything else is treated as empty."""
    items = data.get('webhooks') if isinstance(data, dict) else data
    return [w for w in items if isinstance(w, dict)] if isinstance(items, list) else []


# --------------------------------------------------------------------------
# Granted permissions (T2.1). The token response states the scope that was
# actually granted; it is stored at connect time and is the only thing trusted
# here. A connection authorized before the widening holds the three core scopes,
# so the wider capabilities are reported as needing reconnection rather than
# attempted — and an existing connection keeps importing sales meanwhile.
# --------------------------------------------------------------------------
def scope_set(granted) -> set:
    """The granted scope string (space separated, as documented) as a set."""
    if isinstance(granted, (list, tuple, set)):
        return {str(x).strip().upper() for x in granted if str(x).strip()}
    return {part.strip().upper() for part in str(granted or '').replace(',', ' ').split() if part.strip()}


def effective_scopes(granted) -> set:
    """What a consent permits.

    A connection authorized before the scope string was recorded reports nothing,
    yet it demonstrably has the three scopes IDRAK has always asked for: it is
    importing sales. Treating an empty record as the core consent keeps those
    connections working exactly as before, while the wider capabilities are still
    reported as needing re-consent.
    """
    return scope_set(granted) or set(CORE_SCOPES)


def missing_scopes(granted, capability: str | None = None) -> tuple:
    """Which required scopes this consent lacks, in the order they are asked for."""
    have = effective_scopes(granted)
    wanted = CAPABILITY_SCOPES[capability] if capability else SCOPES
    return tuple(scope for scope in wanted if scope not in have)


def capability_available(granted, capability: str) -> bool:
    return not missing_scopes(granted, capability)


async def granted_for(account_ref: str, org_id: str | None = None):
    """The scope recorded for this account at its last authorization."""
    row = await db.fetchrow(
        'SELECT credentials_encrypted FROM pos_oauth_credentials WHERE provider_code=$1 AND account_ref=$2'
        + (' AND org_id=$3' if org_id is not None else ''),
        *( (PROVIDER, account_ref, org_id) if org_id is not None else (PROVIDER, account_ref) ))
    if not row or not row['credentials_encrypted']:
        return ''
    try:
        return str(_decrypt(row['credentials_encrypted']).get('scope') or '')
    except Exception:  # noqa: BLE001 - an unreadable credential grants nothing
        return ''


async def connection_scopes(connection: dict, org_id: str | None = None) -> dict:
    """What this connection may do, for the status payload and the stream jobs."""
    granted = await granted_for(connection['account_ref'], str(org_id or connection['org_id']))
    granted = sorted(effective_scopes(granted))
    return {'granted': sorted(scope_set(granted)),
            'missing': list(missing_scopes(granted)),
            'capabilities': {name: capability_available(granted, name) for name in CAPABILITY_SCOPES},
            'needs_reconsent': bool(missing_scopes(granted))}


async def record_subscription(org_id, account_ref, events) -> None:
    """Record on the CONNECTION which webhook events it is subscribed to.

    A real shop found this: the ids were stored against the credentials only,
    where coverage.updates_by cannot see them, so a connection with three live
    signed webhooks was reported to the merchant as "polling" for ever. The ids
    themselves stay with the credentials, which is where secret-bearing material
    belongs; the connection carries just the event names, which is all any screen
    needs in order to say near-real-time truthfully.
    """
    if org_id is None or not events:
        return
    await db.execute(
        """UPDATE pos_connections SET config = coalesce(config,'{}'::jsonb) || jsonb_build_object('webhooks', $4::jsonb),
                  updated_at=now()
           WHERE org_id=$1 AND provider_code=$2 AND account_ref=$3""",
        org_id, PROVIDER, account_ref, sorted(events))


async def ensure_webhook(merchant_id, access_token, cfg, api_transport=None, org_id=None, events=None):
    """Create (or reuse) the app-owned webhooks for the given events.
    One event per webhook, as documented; `events` defaults to receipts alone, so a
    caller that knows the granted scopes asks for items and inventory as well.
    Never raises: linking must not fail because of it. On failure the connection keeps
    working with Sync now and shows a clear, secret-free message."""
    wanted = tuple(events or ('receipts.update',))
    hooks, hook, problem = {}, None, None
    try:
        async with httpx.AsyncClient(base_url=loyverse.API_BASE, timeout=20, follow_redirects=False, trust_env=False,
                                     transport=api_transport, headers={'Authorization': 'Bearer ' + access_token}) as c:
            existing = await c.get('/webhooks/')
            if existing.status_code == 200:
                for w in webhook_list(existing.json()):
                    if w.get('type') in wanted and w.get('url') == cfg['webhook_url'] and w.get('status') == 'ENABLED' and w.get('id'):
                        hooks.setdefault(w['type'], str(w['id']))
            for event in wanted:
                if event in hooks:
                    continue
                r = await c.post('/webhooks/', json={'url': cfg['webhook_url'], 'type': event, 'status': 'ENABLED'})
                body = r.json() if r.content else {}
                created = body if isinstance(body, dict) and 'id' in body else (body.get('webhook') if isinstance(body, dict) else None)
                if r.status_code in (200, 201) and isinstance(created, dict) and created.get('id'):
                    hooks[event] = str(created['id'])
                elif event == 'receipts.update':
                    problem = f'Loyverse did not create the receipts webhook (HTTP {r.status_code})'
    except Exception as exc:  # noqa: BLE001 - recorded without secrets
        problem = f'Automatic updates could not be set up ({type(exc).__name__})'
    hook = hooks.get('receipts.update')
    if hooks:
        await db.execute("UPDATE pos_oauth_credentials SET webhook_ids=$3, updated_at=now() WHERE provider_code=$1 AND account_ref=$2",
                         PROVIDER, merchant_id, sorted(hooks.values()))
        await record_subscription(org_id, merchant_id, hooks)
    elif org_id is not None:
        await db.execute("""UPDATE pos_connections SET last_error=$4, updated_at=now()
                            WHERE org_id=$1 AND provider_code=$2 AND account_ref=$3""",
                         org_id, PROVIDER, merchant_id, (problem or 'Automatic updates are not set up') + '. Sync now still works.')
    return hook


async def assert_webhook(connection: dict, org_id: str, api_transport=None) -> dict:
    """Re-assert every app-owned webhook this connection's consent justifies.

    Loyverse documents GET/POST /webhooks/ and GET/DELETE /webhooks/{id} and no
    update operation, so a DISABLED hook cannot be re-enabled: ours is deleted by
    the id stored at connect time — re-verified by url and type before the call —
    and a replacement is created. (event type, url) must be unique at the source,
    so the stale hook has to go first. A hook we do not own is never touched, and
    a failure is recorded without secrets. Events whose scope was never granted
    are not subscribed: the merchant must re-authorize first.
    """
    account = connection['account_ref']
    cfg = config()
    granted = await granted_for(account, org_id)
    wanted = [event for event, capability in WEBHOOK_EVENTS.items()
              if capability_available(granted, capability)]
    token = await access_token(connection, org_id)
    owned = await db.fetchval(
        'SELECT webhook_ids FROM pos_oauth_credentials WHERE provider_code=$1 AND account_ref=$2 AND org_id=$3',
        PROVIDER, account, org_id)
    if isinstance(owned, str):
        try:
            owned = json.loads(owned)
        except ValueError:
            owned = []
    owned_ids = {str(x) for x in (owned or []) if x} if isinstance(owned, list) else set()
    healthy, removed, foreign, missing = [], 0, [], []
    enabled_ids: set[str] = set()
    async with httpx.AsyncClient(base_url=loyverse.API_BASE, timeout=20, follow_redirects=False,
                                 trust_env=False, transport=api_transport,
                                 headers={'Authorization': 'Bearer ' + token}) as c:
        listed = await c.get('/webhooks/')
        if listed.status_code in (401, 403):
            raise loyverse.SourceAuthError('Loyverse denied access to webhooks')
        if listed.status_code != 200:
            return {'state': 'failed', 'detail': f'Loyverse did not list webhooks (HTTP {listed.status_code})'}
        hooks = [w for w in webhook_list(listed.json())
                 if w.get('type') in wanted and w.get('url') == cfg['webhook_url'] and w.get('id')]
        for event in wanted:
            ours = [w for w in hooks if w.get('type') == event]
            live = [w for w in ours if w.get('status') == 'ENABLED']
            if live:
                healthy.append(event)
                enabled_ids.update(str(w['id']) for w in live)
                continue
            # Only a hook that is ours by url and type, and whose id we recorded, is removed.
            deletable = [w for w in ours if str(w['id']) in owned_ids]
            if ours and not deletable:
                foreign.append(event)
                continue
            for hook in deletable:
                gone = await c.delete(f"/webhooks/{hook['id']}")
                removed += gone.status_code in (200, 202, 204)
            missing.append(event)
    if foreign:
        return {'state': 'failed',
                'detail': 'A disabled Loyverse webhook on this URL is not one IDRAK created; '
                          'remove it in Loyverse so automatic updates can resume.'}
    if not missing:
        if enabled_ids - owned_ids:
            # Record ids seen in the listing just made; no further API call.
            await db.execute(
                'UPDATE pos_oauth_credentials SET webhook_ids=$4::jsonb, updated_at=now()'
                ' WHERE provider_code=$1 AND account_ref=$2 AND org_id=$3',
                PROVIDER, account, org_id, json.dumps(sorted(owned_ids | enabled_ids)))
        await record_subscription(org_id, account, healthy)
        return {'state': 'healthy',
                'detail': None if wanted else 'no webhook is justified by the granted permissions'}
    created = await ensure_webhook(account, token, cfg, api_transport, org_id=org_id, events=tuple(wanted))
    if not created and 'receipts.update' in wanted:
        return {'state': 'failed', 'detail': 'Loyverse did not accept a replacement receipts webhook'}
    return {'state': 'replaced' if removed else 'recreated', 'detail': None}


async def access_token(connection: dict, org_id: str, transport=None) -> str:
    """A valid access token for this connection's account, refreshed under a lock when near expiry."""
    account = connection['account_ref']
    row = await db.fetchrow('SELECT org_id, credentials_encrypted FROM pos_oauth_credentials WHERE provider_code=$1 AND account_ref=$2', PROVIDER, account)
    if not row or str(row['org_id']) != str(org_id) or not row['credentials_encrypted']:
        raise loyverse.SourceAuthError('Loyverse is not connected; reconnect it')
    tokens = _decrypt(row['credentials_encrypted'])
    if tokens['expires_at'] - time.time() > 300:
        return tokens['access_token']
    cfg = config()
    async with db.transaction() as c:
        await c.execute('SELECT pg_advisory_xact_lock(hashtext($1))', 'loyverse-token:' + account)
        row = await c.fetchrow('SELECT credentials_encrypted FROM pos_oauth_credentials WHERE provider_code=$1 AND account_ref=$2 AND org_id=$3', PROVIDER, account, org_id)
        tokens = _decrypt(row['credentials_encrypted'])
        if tokens['expires_at'] - time.time() > 300:   # refreshed by a concurrent run
            return tokens['access_token']
        if not tokens.get('refresh_token'):
            raise loyverse.SourceAuthError('Loyverse access expired; reconnect it')
        fresh = await _token_request({'client_id': cfg['client_id'], 'client_secret': cfg['client_secret'],
                                      'refresh_token': tokens['refresh_token'], 'grant_type': 'refresh_token'}, transport)
        fresh['refresh_token'] = fresh['refresh_token'] or tokens['refresh_token']
        await c.execute('UPDATE pos_oauth_credentials SET credentials_encrypted=$3, updated_at=now() WHERE provider_code=$1 AND account_ref=$2',
                        PROVIDER, account, _encrypt(fresh))
        return fresh['access_token']


async def disconnect(connection: dict, org_id: str, api_transport=None) -> None:
    """Stop: remove our webhooks at Loyverse (best effort) and wipe the stored tokens."""
    row = await db.fetchrow('SELECT credentials_encrypted, webhook_ids FROM pos_oauth_credentials WHERE provider_code=$1 AND account_ref=$2 AND org_id=$3',
                            PROVIDER, connection['account_ref'], org_id)
    if not row:
        return
    if row['credentials_encrypted']:
        try:
            token = _decrypt(row['credentials_encrypted'])['access_token']
            async with httpx.AsyncClient(base_url=loyverse.API_BASE, timeout=15, follow_redirects=False, trust_env=False,
                                         transport=api_transport, headers={'Authorization': 'Bearer ' + token}) as c:
                for hook in row['webhook_ids'] or []:
                    await c.delete(f'/webhooks/{hook}')
        except Exception:  # noqa: BLE001 - tokens are wiped regardless
            pass
    await db.execute("UPDATE pos_oauth_credentials SET credentials_encrypted=NULL, webhook_ids='[]'::jsonb, updated_at=now() "
                     "WHERE provider_code=$1 AND account_ref=$2 AND org_id=$3", PROVIDER, connection['account_ref'], org_id)


async def _note_delivery(conn, raw: bytes, body: dict, stream: str) -> None:
    """When a notification was about something and when it came, for measuring how
    fast the shop updates. A repeat is recorded once."""
    try:
        at = body.get('created_at')
        at = dt.datetime.fromisoformat(at.replace('Z', '+00:00')) if isinstance(at, str) else None
        await db.execute(
            '''insert into pos_webhook_deliveries(org_id,connection_id,event_id,topic,stream,source_at,received_at)
               values($1,$2,$3,$4,$5,$6,clock_timestamp()) on conflict (connection_id,event_id) do nothing''',
            conn['org_id'], conn['id'], hashlib.sha256(raw).hexdigest(), body['type'], stream, at)
    except Exception:  # noqa: BLE001 - a measurement never costs a sale
        logging.getLogger(__name__).warning('loyverse delivery was not recorded')


async def handle_webhook(raw: bytes, signature: str | None, background=None) -> dict:
    """Accept only an authenticated trigger. Fetch from the API in the worker."""
    cfg = config()
    if not loyverse.verify_signature(cfg['client_secret'], raw, signature):
        raise PermissionError()
    try:
        body = json.loads(raw)
        merchant_id, kind = str(body.get('merchant_id') or ''), body.get('type')
    except (ValueError, AttributeError):
        return {'status': 'ignored'}
    if kind not in WEBHOOK_EVENTS or not _ACCOUNT.fullmatch(merchant_id):
        return {'status': 'ignored'}
    from . import autosync
    bound = await db.fetchrow('SELECT org_id FROM pos_oauth_credentials WHERE provider_code=$1 AND account_ref=$2 AND credentials_encrypted IS NOT NULL',
                              PROVIDER, merchant_id)
    if not bound:
        return {'status': 'ignored'}
    conn = await db.fetchrow('''select id, org_id, provider_code, account_ref, display_name, status, config, cursor from pos_connections
                                where org_id=$1 and provider_code=$2 and account_ref=$3 and status='connected' order by created_at limit 1''',
                             bound['org_id'], PROVIDER, merchant_id)
    if not conn or not autosync.enabled_globally() or not autosync.connection_enabled(dict(conn)):
        return {'status': 'ignored'}
    if kind == 'receipts.update':
        # Noted first: a pass that starts the moment this is queued answers it.
        await _note_delivery(conn, raw, body, 'incremental')
        job_id = await jobs.enqueue(bound['org_id'], conn['id'], trigger='webhook')
        if not job_id:
            return {'status': 'ignored'}
        if background is not None:
            background.add_task(jobs.refresh, bound['org_id'], conn['id'])
        return {'status': 'queued'}
    # items.update / inventory_levels.update: queue the matching stream. The
    # notification is only a trigger — the data is read from the API by the
    # worker, within the merchant's shared request budget.
    stream = 'catalog' if kind == 'items.update' else 'inventory'
    await _note_delivery(conn, raw, body, stream)
    job_id = await jobs.enqueue_stream(bound['org_id'], conn['id'], stream, trigger='webhook')
    if not job_id:
        return {'status': 'ignored'}
    if background is not None:
        # This connection's own work. The unscoped claim could spend the
        # notification on another shop's job and leave this one waiting.
        background.add_task(jobs.refresh, bound['org_id'], conn['id'])
    return {'status': 'queued', 'stream': stream}
