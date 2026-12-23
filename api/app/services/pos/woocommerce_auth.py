"""WooCommerce store linking: signed single-use intent, read-only key, binding (T3.1).

WooCommerce has no OAuth. Its documented Application Authentication Endpoint
works the other way round from Loyverse: the owner approves on their own store,
and then **the store** — not the owner's browser — posts the new key to a URL we
nominate, as JSON:

    {"key_id": 1, "user_id": "...", "consumer_key": "ck_…",
     "consumer_secret": "cs_…", "key_permissions": "read"}

The reference is explicit that this callback must answer HTTP 200, or
WooCommerce deletes the key it just made and shows the owner an error. That one
line shapes the whole flow:

1. `begin` validates the merchant's store address through the outbound guard
   (net_guard: https only, public host, no credentials in the URL), refuses an
   address already bound to another business, confirms a WooCommerce store by
   reading its unauthenticated API index, and records an **intent**: one row in
   pos_wc_intents for this organization, this user and this store origin, valid
   for ten minutes. The owner is sent to
   `https://{store}/wc-auth/v1/authorize` with `scope=read` — read only, never
   `read_write`, so the key cannot change anything in the merchant's store.
2. The callback endpoint cannot be authenticated, because the request comes from
   the store. What binds it to a real approval is the signed intent travelling
   as `user_id`: the signature is checked, the nonce is claimed in the same
   statement that reads it (`used_at is null`), so a replayed callback finds
   nothing to claim, and an intent that has expired claims nothing either.
   A key whose `key_permissions` is anything but `read` is **refused**, and
   because refusing means not answering 200, WooCommerce deletes that key at the
   source — the safest possible outcome for a key we did not want.
3. `finish` runs under the owner's own session when the store sends them back.
   It re-checks the intent against the signed-in user and organization, reads
   the store's currency and refuses a mismatch with the business, binds the
   store origin to this organization only, and creates the connection.

The key pair is Fernet-encrypted with IDRAK_CONNECT_ENCRYPTION_KEY the moment it
arrives and never appears in a log line, an API response, an error message or the
browser. Nothing here echoes a consumer secret back, not even truncated.

Configuration (server only): WOOCOMMERCE_ENABLED=on, WOOCOMMERCE_CALLBACK_URL
(HTTPS, the API endpoint the store posts to), WOOCOMMERCE_RETURN_URL (HTTPS, the
IDRAK page the owner lands on), WOOCOMMERCE_APP_NAME (optional, shown on the
store's approval screen).
"""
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
TTL = 600                      # ten minutes, as for every other connect flow
AUDIENCE = 'idrak-woocommerce-intent-v1'
AUTH_PATH = '/wc-auth/v1/authorize'
SCOPE = 'read'                 # what a store is asked for unless its owner chose instant updates
# WooCommerce lets a webhook be created only with a key that may write, and has no
# narrower permission. What IDRAK writes with it is webhooks and nothing else; that
# is enforced where the writing is done (woocommerce_webhooks.HookClient).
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
    """All-or-nothing server configuration; never echoed to clients."""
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
    pairing.cipher()  # validates the configured key
    return hmac.new(os.environ['IDRAK_CONNECT_ENCRYPTION_KEY'].encode(),
                    b'idrak-woocommerce-intent-v1', hashlib.sha256).digest()


def sign_intent(nonce: str, org_id, user_id, origin: str, expires: int, scope: str = SCOPE) -> str:
    """The token that travels as `user_id`: the nonce plus a signature over every
    thing it is bound to, so a tampered token fails before any lookup."""
    body = f'{AUDIENCE}|{nonce}|{org_id}|{user_id}|{origin}|{expires}'
    if scope != SCOPE:
        # So an approval started for reading can never be finished for more.
        body += f'|{scope}'
    return f'{nonce}.{expires}.' + hmac.new(_intent_key(), body.encode(), hashlib.sha256).hexdigest()


def parse_intent(token) -> dict:
    """Shape and expiry only; what it is bound to is checked against the row."""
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


def verify_intent(token, org_id, user_id, origin: str, scope: str = SCOPE) -> str:
    """Returns the nonce when the token is genuinely ours and still live."""
    parsed = parse_intent(token)
    expected = sign_intent(parsed['nonce'], org_id, user_id, origin, parsed['expires'], scope)
    if not hmac.compare_digest(expected, token):
        raise HTTPException(400, 'Invalid WooCommerce connection request')
    if not time.time() < parsed['expires'] <= time.time() + TTL + 5:
        raise HTTPException(400, 'This WooCommerce connection request has expired')
    return parsed['nonce']


def localized_return(return_url: str, locale: str | None) -> str:
    """Send the owner back to the language they were working in.

    The configured return URL names one locale, because IDRAK's app routes are
    locale-prefixed. A merchant connecting in English should not be returned to
    an Arabic page, so the first path segment is swapped when it is a locale we
    serve and the caller asked for the other one. Only that segment is touched:
    the host, the rest of the path and the scheme are the configured ones, so
    this can never redirect anywhere the configuration did not already allow.
    The return URL is not part of the signed intent, so nothing about the
    approval's integrity depends on it.
    """
    if locale not in ('ar', 'en'):
        return return_url
    parts = urlsplit(return_url)
    segments = parts.path.split('/')
    if len(segments) > 1 and segments[1] in ('ar', 'en'):
        segments[1] = locale
        return parts._replace(path='/'.join(segments)).geturl()
    return return_url


def authorize_url(origin: str, cfg: dict, token: str, locale: str | None = None, scope: str = SCOPE) -> str:
    """The documented endpoint and its five mandatory parameters, fully encoded."""
    query = urlencode({'app_name': cfg['app_name'], 'scope': scope, 'user_id': token,
                       'return_url': localized_return(cfg['return_url'], locale),
                       'callback_url': cfg['callback_url']})
    return f'{origin}{AUTH_PATH}?{query}'


def _encrypt(payload: dict) -> str:
    return pairing.cipher().encrypt(json.dumps(payload).encode()).decode()


def _decrypt(blob: str) -> dict:
    return json.loads(pairing.cipher().decrypt(blob.encode()))


def valid_key(value) -> bool:
    """Sane bounds only. WooCommerce documents the `ck_`/`cs_` prefixes by example
    and nothing more, so the store's own answer to an authenticated request is
    what proves a key, not its shape."""
    return (isinstance(value, str) and 8 <= len(value) <= 256
            and not any(ch.isspace() or ord(ch) < 32 or ord(ch) == 127 for ch in value))


async def begin(store_url, ctx, transport=None, locale: str | None = None, instant: bool = False) -> dict:
    """Validate the store address, record a single-use intent, and return the
    store's own approval URL. Nothing is stored for the store until it answers."""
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
    # Confirm a WooCommerce store before sending the owner anywhere, with an
    # unauthenticated read through the guard. A wrong address fails here rather
    # than on a confusing page in their own admin.
    client = woocommerce.Client(parts['origin'], 'probe', 'probe', transport=transport)
    try:
        import anyio
        index = await anyio.to_thread.run_sync(client.index)
    except net_guard.UnsafeDestination as exc:
        raise HTTPException(400, f'This store address cannot be used: {exc}') from None
    except woocommerce.SourceAuthError:
        # The index answered, but not as an open WooCommerce API would.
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
    """The store's unauthenticated POST with the new key. Must answer 200.

    Everything that could make this endpoint a way in is closed here: the intent
    is signed, claimed once, bound to one organization and one store origin, and
    a key that is not read-only is refused — and refusing means the store deletes
    it, because WooCommerce deletes any key whose callback does not return 200.
    """
    config()
    if not isinstance(payload, dict) or len(json.dumps(payload)) > MAX_BODY:
        raise HTTPException(400, 'Invalid WooCommerce callback')
    key, secret = payload.get('consumer_key'), payload.get('consumer_secret')
    if not valid_key(key) or not valid_key(secret):
        raise HTTPException(400, 'Invalid WooCommerce callback')
    permissions = str(payload.get('key_permissions') or '').strip().lower()
    parsed = parse_intent(payload.get('user_id'))
    async with db.transaction() as c:
        # Claimed and spent in one statement: a replay finds used_at already set.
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
            # Exactly what the owner was asked for, neither less nor more. Not
            # stored, and not answered with 200, so WooCommerce removes it.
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
    # Deliberately no secret, no key, no fragment of either.
    return {'stored': True, 'store': account_ref}


async def credentials(connection: dict, org_id: str) -> dict:
    """The decrypted key for a connection of this organization, or an auth error."""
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
    """The store's currency as the store states it.

    The settings endpoint needs a key whose WordPress user may manage the store;
    where it is refused, the currency an order itself records is used instead.
    Nothing is assumed: when neither answers, the caller refuses the connection
    rather than guessing a currency.
    """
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
    """Who answers today at the address an existing connection uses, or None."""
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
    """Does this store hold the very orders an older connection imported?

    For connections made before IDRAK recorded a store's own id. An order number
    alone proves nothing, since every shop has an order 25; its number, the second
    it was paid and what it came to, all three, for several orders, do.
    """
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
    # All of them, not most: one that differs means a shop with its own history.
    return all(theirs.get(r['external_id']) and
               theirs[r['external_id']][0] == dt.datetime.fromisoformat(r['sold_at']) and
               abs(theirs[r['external_id']][1] - woocommerce._d(r['paid'])) <= woocommerce.TOLERANCE * 2
               for r in rows)


async def find_existing(client, who: dict, origin: str, account_ref: str, org_id: str,
                        transport=None) -> tuple[dict | None, bool]:
    """(the connection this store already has here, whether its address now belongs to another store).

    An address is where a store lives, not who it is. Moving to a new domain used
    to look like a second shop: another branch, the whole history imported again,
    and the same stock counted twice. So the store's own id decides, and where an
    older connection has none, the orders themselves do.

    Two installations can carry one id, because a staging copy inherits it. They
    are told apart by asking the old address: if it still answers, as a site of
    its own, both are real and each keeps its own connection.
    """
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
    """The owner is back from their store: verify, check currency, bind, connect."""
    config()
    # Validated before the intent is spent, so a bad range cannot burn the approval.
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
        # The connection keeps the identity its orders and balances were filed
        # under, whatever address the store answers at today.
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
            # The key arrived under the address; it belongs with the store. The
            # address stays bound to this business, holding no key of its own.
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
            # Another store answers here now, so the one that used to cannot be
            # read through this address again. Its history stays as it is.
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
        # The floor the connection ends up with: reconnecting never narrows the
        # history already imported, and the client is told the effective one, not
        # merely what this request asked for.
        effective_since = min([x for x in (previous.get('import_since'), chosen_since) if x])
        conf = {'channel': 'online', 'auto_sync': True,
                # Asked for, not promised: which hooks really exist is recorded
                # once the store has them, and until then the store is read on the
                # schedule and the merchant is told so.
                'autosync': 'webhook' if instant else 'polling', 'key_scope': creds['permissions'],
                'webhooks': None, 'webhooks_checked': None, 'currency': currency,
                'origin': origin, 'branch_id': branch_id,
                'branch_name': previous.get('branch_name') or name,
                **{k: v for k, v in who.items() if v},
                # The store keeps its own stock and the inventory pass reads it as the
                # balance of record. Letting imported sales move it as well would count
                # every order twice and invent a position for the products the store
                # does not track at all — so sales do not adjust it, exactly as for
                # every other source that owns its stock.
                'sales_adjust_inventory': False,
                # The identity resolver maps a source's own location id to a branch,
                # and a store addresses itself by its origin. Without this entry every
                # order and every balance would raise an unmapped-store conflict, even
                # though the branch exists — so the store is mapped as it is bound, by
                # id, never by name, exactly as a Loyverse store is.
                'branch_map': {account_ref: branch_id},
                'import_since': chosen_since}
        if existing:
            cid = existing['id']
            await c.execute(
                """update pos_connections set status='connected', config=$3, last_error=null,
                   removed_at=null, updated_at=now() where id=$1 and org_id=$2""",
                cid, ctx.org_id, {k: v for k, v in {**previous, **conf,
                                  'import_since': effective_since,
                                  # The cost question was answered: an unknown cost is
                                  # recorded as unknown. Clear the gate a reconnect of a
                                  # store linked before that decision would carry over.
                                  'sync_pending_task': None}.items() if v is not None})
        if existing:
            # Fence a worker still holding the previous key.
            await jobs.cancel(c, ctx.org_id, cid)
        else:
            cid = await c.fetchval(
                '''insert into pos_connections(org_id,provider_code,account_ref,display_name,status,config,created_by)
                   values($1,$2,$3,$4,'connected',$5,$6) returning id''',
                ctx.org_id, PROVIDER, account_ref, name, {k: v for k, v in conf.items() if v is not None},
                ctx.user.id)
        # The history the owner asked for is read by the ordinary worker, through the
        # same durable queue, lease fencing and rate budget as every other source.
        # Always `incremental`, even the first time. A WooCommerce store has no
        # separate historical endpoint: `initial_events` is empty by design and the
        # history is read by walking forward from the floor above, window by
        # window. Queueing `initial_import` would spend the first pass setting a
        # cursor and reading nothing, and report success having imported nothing.
        # 'initial' either way. Reconnecting a store re-reads its history from
        # the floor the owner chose, which is an initial import whether or not a
        # connection existed before; calling it 'manual' put a trigger in the
        # sync history that nobody had pressed.
        await jobs.enqueue(ctx.org_id, cid, conn=c, user_id=ctx.user.id,
                           kind='incremental', trigger='initial')
        # The catalogue first, then the stock: a sale can only be attributed to a
        # product that exists, and the balance of record comes from the store.
        for stream in ('catalog', 'inventory'):
            await c.execute(
                """insert into pos_jobs(org_id, connection_id, kind, payload)
                   values($1,$2,$3,'{"trigger":"initial"}'::jsonb)
                   on conflict (org_id, connection_id, kind)
                       where kind in ('catalog','inventory') and state in ('queued','leased')
                   do nothing""", ctx.org_id, cid, stream)
        # The secret is chosen again for every approval, so what an earlier one
        # left behind in the store cannot speak for this connection.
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
    """Take our webhooks out of the store, wipe the key, keep the binding: the
    store stays this organization's."""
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


async def purge_intents(older_than_hours: int = 24) -> int:
    """Housekeeping: spent and expired intents carry nothing, so they do not stay."""
    result = await db.execute(
        "delete from pos_wc_intents where expires_at < now() - make_interval(hours => $1)",
        int(older_than_hours))
    try:
        return int(str(result).split()[-1])
    except (ValueError, IndexError):
        return 0
