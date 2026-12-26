from __future__ import annotations

import datetime as dt
import hashlib
import hmac
import json
import os
import time
from urllib.parse import urlencode, urlsplit
from uuid import UUID, uuid4

from fastapi import HTTPException

from ... import db
from . import jobs, net_guard, pairing, woocommerce
from .loyverse_oauth import import_start

PROVIDER = 'woocommerce'
TTL = 600
AUDIENCE = 'idrak-woocommerce-intent-v1'
AUTH_PATH = '/wc-auth/v1/authorize'
SCOPE = 'read'
INSTANT_SCOPE = 'read_write'
SCOPES = (SCOPE, INSTANT_SCOPE)
MAX_BODY = 8192


def _https(name: str) -> str:
    value = os.environ.get(name, '').strip()
    parts = urlsplit(value)
    if parts.scheme != 'https' or not parts.hostname or parts.username or parts.password or parts.fragment:
        raise ValueError(name)
    return value


def config() -> dict:
    if os.environ.get('WOOCOMMERCE_ENABLED', 'off').strip().lower() != 'on':
        raise HTTPException(503, 'WooCommerce is not available')
    try:
        return {'callback_url': _https('WOOCOMMERCE_CALLBACK_URL'),
                'return_url': _https('WOOCOMMERCE_RETURN_URL'),
                'app_name': (os.environ.get('WOOCOMMERCE_APP_NAME') or 'IDRAK').strip()[:60]}
    except ValueError:
        raise HTTPException(503, 'WooCommerce is not available') from None


def available() -> bool:
    try:
        config(); pairing.cipher()
        return True
    except HTTPException:
        return False


def _intent_key() -> bytes:
    pairing.cipher()
    return hmac.new(os.environ['IDRAK_CONNECT_ENCRYPTION_KEY'].encode(),
                    b'idrak-woocommerce-intent-v1', hashlib.sha256).digest()


def sign_intent(nonce: str, org_id, user_id, origin: str, expires: int, scope: str = SCOPE) -> str:
    body = f'{AUDIENCE}|{nonce}|{org_id}|{user_id}|{origin}|{expires}'
    if scope != SCOPE:
        body += f'|{scope}'
    return f'{nonce}.{expires}.' + hmac.new(_intent_key(), body.encode(), hashlib.sha256).hexdigest()


def parse_intent(token) -> dict:
    try:
        if not isinstance(token, str) or len(token) > 256:
            raise ValueError()
        nonce, expires, sig = token.split('.')
        UUID(nonce)
        expires = int(expires)
        if len(sig) != 64 or not all(c in '0123456789abcdef' for c in sig):
            raise ValueError()
        return {'nonce': nonce, 'expires': expires, 'sig': sig}
    except (ValueError, AttributeError):
        raise HTTPException(400, 'Invalid WooCommerce connection request') from None


def localized_return(return_url: str, locale: str | None) -> str:
    if locale not in ('ar', 'en'):
        return return_url
    parts = urlsplit(return_url)
    segments = parts.path.split('/')
    if len(segments) > 1 and segments[1] in ('ar', 'en'):
        segments[1] = locale
        return parts._replace(path='/'.join(segments)).geturl()
    return return_url


def authorize_url(origin: str, cfg: dict, token: str, locale: str | None = None, scope: str = SCOPE) -> str:
    query = urlencode({'app_name': cfg['app_name'], 'scope': scope, 'user_id': token,
                       'return_url': localized_return(cfg['return_url'], locale),
                       'callback_url': cfg['callback_url']})
    return f'{origin}{AUTH_PATH}?{query}'


def _encrypt(payload: dict) -> str:
    return pairing.cipher().encrypt(json.dumps(payload).encode()).decode()


def _decrypt(blob: str) -> dict:
    return json.loads(pairing.cipher().decrypt(blob.encode()))


def valid_key(value) -> bool:
    return (isinstance(value, str) and 8 <= len(value) <= 256
            and not any(ch.isspace() or ord(ch) < 32 or ord(ch) == 127 for ch in value))


async def begin(store_url, ctx, transport=None, locale: str | None = None, instant: bool = False) -> dict:
    cfg = config()
    scope = INSTANT_SCOPE if instant is True else SCOPE
    try:
        parts = net_guard.normalise_origin(store_url)
    except net_guard.UnsafeDestination as exc:
        raise HTTPException(400, f'This store address cannot be used: {exc}') from None
    account_ref = parts['account_ref']
    bound = await db.fetchrow(
        'select org_id from pos_wc_credentials where provider_code=$1 and account_ref=$2',
        PROVIDER, account_ref)
    if bound and str(bound['org_id']) != str(ctx.org_id):
        raise HTTPException(409, 'This store is already linked to another business')
    client = woocommerce.Client(parts['origin'], 'probe', 'probe', transport=transport)
    try:
        import anyio
        index = await anyio.to_thread.run_sync(client.index)
    except net_guard.UnsafeDestination as exc:
        raise HTTPException(400, f'This store address cannot be used: {exc}') from None
    except woocommerce.SourceAuthError:
        raise HTTPException(400, 'No WooCommerce REST API was found at this address') from None
    except woocommerce.SourceTemporaryError:
        raise HTTPException(502, 'The store did not answer; check the address and try again') from None
    finally:
        client.close()
    if not isinstance(index, dict) or 'namespace' not in index and 'routes' not in index:
        raise HTTPException(400, 'No WooCommerce REST API was found at this address')
    nonce, expires = str(uuid4()), int(time.time()) + TTL
    token = sign_intent(nonce, ctx.org_id, ctx.user.id, parts['origin'], expires, scope)
    await db.execute(
        '''insert into pos_wc_intents(nonce, org_id, user_id, origin, scope, expires_at)
           values($1,$2,$3,$4,$5, now() + interval '10 minutes')''',
        UUID(nonce), ctx.org_id, ctx.user.id, parts['origin'], scope)
    return {'authorize_url': authorize_url(parts['origin'], cfg, token, locale, scope), 'intent': token,
            'instant': scope == INSTANT_SCOPE, 'store': account_ref, 'expires_at': expires,
            'wc_version': str((index or {}).get('version') or '') if isinstance(index, dict) else ''}


async def callback(payload: dict) -> dict:
    config()
    if not isinstance(payload, dict) or len(json.dumps(payload)) > MAX_BODY:
        raise HTTPException(400, 'Invalid WooCommerce callback')
    key, secret = payload.get('consumer_key'), payload.get('consumer_secret')
    if not valid_key(key) or not valid_key(secret):
        raise HTTPException(400, 'Invalid WooCommerce callback')
    permissions = str(payload.get('key_permissions') or '').strip().lower()
    parsed = parse_intent(payload.get('user_id'))
    async with db.transaction() as c:
        row = await c.fetchrow(
            '''update pos_wc_intents set used_at = now(), key_id = $2
               where nonce = $1 and used_at is null and expires_at > now()
               returning org_id, user_id, origin, scope''',
            UUID(parsed['nonce']), str(payload.get('key_id') or '')[:64])
        if not row:
            raise HTTPException(400, 'This WooCommerce connection request is expired or already used')
        origin = row['origin']
        if not hmac.compare_digest(sign_intent(parsed['nonce'], row['org_id'], row['user_id'],
                                               origin, parsed['expires'], row['scope']),
                                   str(payload.get('user_id'))):
            raise HTTPException(400, 'Invalid WooCommerce connection request')
        if permissions != row['scope']:
            raise HTTPException(400, 'IDRAK only accepts the access the owner was asked for')
        account_ref = net_guard.normalise_origin(origin)['account_ref']
        await c.execute('select pg_advisory_xact_lock(hashtext($1))', 'woocommerce:' + account_ref)
        bound = await c.fetchrow(
            'select org_id from pos_wc_credentials where provider_code=$1 and account_ref=$2 for update',
            PROVIDER, account_ref)
        if bound and str(bound['org_id']) != str(row['org_id']):
            raise HTTPException(409, 'This store is already linked to another business')
        await c.execute(
            '''insert into pos_wc_credentials(provider_code, account_ref, org_id,
                                              credentials_encrypted, key_id, key_permissions, created_by)
               values($1,$2,$3,$4,$5,$6,$7)
               on conflict (provider_code, account_ref) do update
                 set credentials_encrypted = excluded.credentials_encrypted,
                     key_id = excluded.key_id, key_permissions = excluded.key_permissions,
                     updated_at = now()''',
            PROVIDER, account_ref, row['org_id'],
            _encrypt({'consumer_key': key, 'consumer_secret': secret, 'origin': origin,
                      'permissions': permissions, 'received_at': int(time.time())}),
            str(payload.get('key_id') or '')[:64], permissions, row['user_id'])
    return {'stored': True, 'store': account_ref}


async def credentials(connection: dict, org_id: str) -> dict:
    row = await db.fetchrow(
        '''select credentials_encrypted, org_id from pos_wc_credentials
           where provider_code=$1 and account_ref=$2''', PROVIDER, connection['account_ref'])
    if not row or not row['credentials_encrypted'] or str(row['org_id']) != str(org_id):
        raise woocommerce.SourceAuthError('This store needs to be linked again')
    data = _decrypt(row['credentials_encrypted'])
    if data.get('permissions') not in SCOPES:
        raise woocommerce.SourceAuthError('This store key is not one the owner approved here')
    return data


async def store_currency(client) -> str:
    import anyio
    try:
        currency = await anyio.to_thread.run_sync(client.settings_currency)
        if currency:
            return currency
    except (woocommerce.SourceAuthError, woocommerce.SourceTemporaryError):
        pass
    try:
        data, _ = await anyio.to_thread.run_sync(
            lambda: client.get(woocommerce.API_PATH + '/orders',
                               {'per_page': 1, 'orderby': 'date', 'order': 'desc'}))
    except (woocommerce.SourceAuthError, woocommerce.SourceTemporaryError):
        return ''
    for order in data if isinstance(data, list) else []:
        code = str((order or {}).get('currency') or '').strip().upper()
        if code:
            return code
    return ''


def _same_site(a, b) -> bool:
    return bool(a) and bool(b) and a.split('://')[-1] == b.split('://')[-1]


async def _still_there(connection: dict, org_id: str, transport=None) -> dict | None:
    import anyio
    client = None
    try:
        creds = await credentials(connection, org_id)
        client = woocommerce.Client((connection.get('config') or {}).get('origin') or creds['origin'],
                                    creds['consumer_key'], creds['consumer_secret'], transport=transport)
        return await anyio.to_thread.run_sync(client.identity)
    except (woocommerce.SourceAuthError, woocommerce.SourceTemporaryError,
            net_guard.UnsafeDestination, ValueError):
        return None
    finally:
        if client:
            client.close()


async def _same_orders(client, connection: dict, org_id: str) -> bool:
    import anyio
    rows = await db.fetch(
        '''select r.external_id, s.sold_at, (s.total + s.shipping + s.fees + s.charges_tax) paid
           from pos_source_records r join sales s on s.id = r.internal_id and s.org_id = r.org_id
           where r.org_id=$1 and r.provider_code=$2 and r.account_ref=$3 and r.entity='sales'
             and s.status='completed' and r.external_id ~ '^[0-9]+$'
           order by s.sold_at desc limit 5''', org_id, PROVIDER, connection['account_ref'])
    if len(rows) < 2:
        return False
    try:
        orders = await anyio.to_thread.run_sync(
            lambda: client.orders_by_id([r['external_id'] for r in rows]))
    except (woocommerce.SourceAuthError, woocommerce.SourceTemporaryError):
        return False
    theirs = {}
    for o in orders:
        try:
            theirs[str(o.get('id'))] = (woocommerce._gmt(o.get('date_paid_gmt')), woocommerce._d(o.get('total')))
        except Exception:
            continue
    return all(theirs.get(r['external_id']) and
               theirs[r['external_id']][0] == dt.datetime.fromisoformat(r['sold_at']) and
               abs(theirs[r['external_id']][1] - woocommerce._d(r['paid'])) <= woocommerce.TOLERANCE * 2
               for r in rows)


async def find_existing(client, who: dict, origin: str, account_ref: str, org_id: str,
                        transport=None) -> tuple[dict | None, bool]:
    uid = who.get('store_uuid')
    rows = await db.fetch(
        '''select id, org_id, account_ref, status, config, created_at from pos_connections
           where org_id=$1 and provider_code=$2
             and coalesce(config->>'superseded_by','') = ''
           order by (status='connected') desc, created_at''', org_id, PROVIDER)
    here = next((r for r in rows if r['account_ref'] == account_ref
                 or _same_site((r['config'] or {}).get('origin'), origin)), None)
    if here:
        known = (here['config'] or {}).get('store_uuid')
        if not (uid and known and uid != known):
            return here, False
    for r in rows:
        if r is here:
            continue
        known = (r['config'] or {}).get('store_uuid')
        if uid and known:
            if known != uid:
                continue
        elif not await _same_orders(client, r, org_id):
            continue
        if r['status'] != 'disconnected':
            there = await _still_there(r, org_id, transport)
            if there and (there.get('store_uuid') or uid) == uid \
                    and there.get('home_url') and not _same_site(there['home_url'], who.get('home_url')):
                continue
        return r, bool(here)
    return None, bool(here)


async def finish(token, ctx, transport=None, *, import_months=None, import_since=None) -> dict:
    config()
    chosen_since = import_start(import_months, import_since)
    parsed = parse_intent(token)
    row = await db.fetchrow(
        'select org_id, user_id, origin, used_at, scope from pos_wc_intents where nonce=$1',
        UUID(parsed['nonce']))
    if not row or str(row['org_id']) != str(ctx.org_id) or str(row['user_id']) != str(ctx.user.id):
        raise HTTPException(400, 'Invalid WooCommerce connection request for this user and business')
    if not hmac.compare_digest(sign_intent(parsed['nonce'], row['org_id'], row['user_id'],
                                           row['origin'], parsed['expires'], row['scope']), str(token)):
        raise HTTPException(400, 'Invalid WooCommerce connection request')
    if not row['used_at']:
        raise HTTPException(409, 'The store has not sent its key yet; approve the request in your store')
    origin = row['origin']
    account_ref = net_guard.normalise_origin(origin)['account_ref']
    creds = await credentials({'account_ref': account_ref}, ctx.org_id)
    instant = creds['permissions'] == INSTANT_SCOPE
    client = woocommerce.Client(origin, creds['consumer_key'], creds['consumer_secret'],
                                transport=transport)
    try:
        import anyio
        currency = await store_currency(client)
        try:
            who = await anyio.to_thread.run_sync(client.identity)
        except (woocommerce.SourceAuthError, woocommerce.SourceTemporaryError):
            who = {}
        try:
            title = await anyio.to_thread.run_sync(client.site_title)
        except (woocommerce.SourceAuthError, woocommerce.SourceTemporaryError):
            title = ''
        found, address_taken_over = await find_existing(client, who, origin, account_ref, ctx.org_id, transport)
    except net_guard.UnsafeDestination as exc:
        raise HTTPException(400, f'This store address cannot be used: {exc}') from None
    finally:
        client.close()
    org_currency = await db.fetchval('select currency from organizations where id=$1', ctx.org_id)
    if not currency:
        raise HTTPException(502, 'The store did not report its currency; try again')
    if currency != (org_currency or '').upper():
        raise HTTPException(409, f'This store uses {currency}, but this business uses {org_currency}')
    store_uuid = who.get('store_uuid')
    if store_uuid and await db.fetchval(
            '''select 1 from pos_connections where provider_code=$1 and org_id<>$2
                 and status<>'disconnected' and config->>'store_uuid'=$3
                 and config->>'home_url' is not distinct from $4 limit 1''',
            PROVIDER, ctx.org_id, store_uuid, who.get('home_url')):
        raise HTTPException(409, 'This store is already linked to another business')
    host_ref = account_ref
    if found:
        account_ref = found['account_ref']
    elif address_taken_over:
        account_ref = f'{host_ref}~{store_uuid[:8]}'
    name = title or host_ref[:60]
    async with db.transaction() as c:
        for key in sorted({host_ref, account_ref, store_uuid or host_ref}):
            await c.execute('select pg_advisory_xact_lock(hashtext($1))', 'woocommerce:' + key)
        existing = await c.fetchrow(
            '''select id, config, display_name, account_ref from pos_connections
               where org_id=$1 and provider_code=$2 and account_ref=$3
               order by created_at limit 1 for update''', ctx.org_id, PROVIDER, account_ref)
        if account_ref != host_ref:
            await c.execute(
                '''insert into pos_wc_credentials(provider_code, account_ref, org_id, credentials_encrypted,
                                                  key_id, key_permissions, created_by)
                   select provider_code, $3, org_id, credentials_encrypted, key_id, key_permissions, created_by
                     from pos_wc_credentials where provider_code=$1 and account_ref=$2 and org_id=$4
                   on conflict (provider_code, account_ref) do update
                     set credentials_encrypted=excluded.credentials_encrypted, key_id=excluded.key_id,
                         key_permissions=excluded.key_permissions, updated_at=now()
                     where pos_wc_credentials.org_id=excluded.org_id''',
                PROVIDER, host_ref, account_ref, ctx.org_id)
            await c.execute(
                '''update pos_wc_credentials set credentials_encrypted=null, updated_at=now()
                   where provider_code=$1 and account_ref=$2 and org_id=$3''', PROVIDER, host_ref, ctx.org_id)
        if address_taken_over:
            gone = await c.fetch(
                '''update pos_connections set status='disconnected', updated_at=now()
                   where org_id=$1 and provider_code=$2 and account_ref=$3 and account_ref<>$4
                     and status<>'disconnected' returning id''', ctx.org_id, PROVIDER, host_ref, account_ref)
            for old in gone:
                await jobs.cancel(c, ctx.org_id, old['id'])
        branch_id = (existing['config'] or {}).get('branch_id') if existing else None
        if not branch_id:
            branch_id = str(await c.fetchval(
                'insert into branches(org_id,name,name_ar) values($1,$2,$2) returning id',
                ctx.org_id, name))
        previous = (existing['config'] or {}) if existing else {}
        effective_since = min([x for x in (previous.get('import_since'), chosen_since) if x])
        conf = {'channel': 'online', 'auto_sync': True,
                'autosync': 'webhook' if instant else 'polling', 'key_scope': creds['permissions'],
                'webhooks': None, 'webhooks_checked': None, 'currency': currency,
                'origin': origin, 'branch_id': branch_id,
                'branch_name': previous.get('branch_name') or name,
                **{k: v for k, v in who.items() if v},
                'sales_adjust_inventory': False,
                'branch_map': {account_ref: branch_id},
                'import_since': chosen_since}
        if existing:
            cid = existing['id']
            await c.execute(
                """update pos_connections set status='connected', config=$3, last_error=null,
                   removed_at=null, updated_at=now() where id=$1 and org_id=$2""",
                cid, ctx.org_id, {k: v for k, v in {**previous, **conf,
                                  'import_since': effective_since,
                                  'sync_pending_task': None}.items() if v is not None})
        if existing:
            await jobs.cancel(c, ctx.org_id, cid)
        else:
            cid = await c.fetchval(
                '''insert into pos_connections(org_id,provider_code,account_ref,display_name,status,config,created_by)
                   values($1,$2,$3,$4,'connected',$5,$6) returning id''',
                ctx.org_id, PROVIDER, account_ref, name, {k: v for k, v in conf.items() if v is not None},
                ctx.user.id)
        await jobs.enqueue(ctx.org_id, cid, conn=c, user_id=ctx.user.id,
                           kind='incremental', trigger='initial')
        for stream in ('catalog', 'inventory'):
            await c.execute(
                """insert into pos_jobs(org_id, connection_id, kind, payload)
                   values($1,$2,$3,'{"trigger":"initial"}'::jsonb)
                   on conflict (org_id, connection_id, kind)
                       where kind in ('catalog','inventory') and state in ('queued','leased')
                   do nothing""", ctx.org_id, cid, stream)
        await c.execute(
            '''update pos_wc_credentials set webhook_secret_encrypted=null, webhook_ids='[]'::jsonb, updated_at=now()
               where provider_code=$1 and account_ref=$2 and org_id=$3''', PROVIDER, account_ref, ctx.org_id)
        if instant:
            await jobs.enqueue_maintenance(ctx.org_id, cid, 'webhook_health', conn=c)
    await db.audit(ctx.org_id, ctx.user.id, 'pos.woocommerce_connected', 'pos_connection', str(cid),
                   {'store': account_ref, 'currency': currency, 'scope': creds['permissions']})
    return {'connection_id': str(cid), 'name': (existing['display_name'] if existing else None) or name,
            'currency': currency, 'reconnected': bool(existing),
            'automatic_updates': True, 'instant': instant, 'import_since': effective_since}


async def disconnect(connection: dict, org_id: str, transport=None) -> None:
    from . import woocommerce_webhooks
    try:
        creds = await credentials(connection, org_id)
    except woocommerce.SourceAuthError:
        creds = {}
    if creds:
        await woocommerce_webhooks.remove(connection, org_id, creds, transport)
    await db.execute(
        '''update pos_wc_credentials set credentials_encrypted = null, webhook_secret_encrypted = null,
                  webhook_ids = '[]'::jsonb, updated_at = now()
           where provider_code=$1 and account_ref=$2 and org_id=$3''',
        PROVIDER, connection['account_ref'], org_id)
