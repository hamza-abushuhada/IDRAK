"""WooCommerce notifications: made by IDRAK, checked by IDRAK, and only triggers.

The same shape as Loyverse. A notification says that something changed; what
changed is then read from the store's own API by the ordinary worker, through the
same queue, lease, identity and checkpoint as every other pass. So a notification
that arrives twice, late or out of order can at worst cost one extra read, and one
that never arrives is made up for by the scheduled pass.

What IDRAK writes to a store. Creating a webhook needs a key that may write, and
WooCommerce has no narrower permission than that. The width of the key is
therefore not what keeps a merchant's orders, products, prices and stock safe:
the code is. `HookClient` can send a write to one address, `/webhooks`, and
nowhere else, and the client that reads a store can only read.

Whose hook is it. A store has hooks of its own, made for other services. Ours
deliver to an address holding this connection's own id, which nobody else has a
reason to write, and that address is the only thing that makes a hook ours. The
rest are never changed, disabled or removed.

A hook WooCommerce gave up on. After several failed deliveries in a row, which one
outage of ours is enough to cause, WooCommerce disables a hook and says nothing.
`assert_webhooks` runs on a schedule, finds ours by address, and puts it back.
"""
from __future__ import annotations

import datetime as dt
import hashlib
import json
import re
import secrets
from urllib.parse import urlsplit
from uuid import UUID

import httpx

from ... import db
from . import autosync, jobs, net_guard, pairing, woocommerce

PROVIDER = 'woocommerce'
SCOPE = 'read_write'
HOOKS_PATH = woocommerce.API_PATH + '/webhooks'
RECEIVER = '/integrations/woocommerce/webhook/'
MAX_BODY = 5_000_000
KEEP_DAYS = 30
TOPICS = woocommerce.WEBHOOK_TOPICS
# Without these two a shop's sales do not arrive by notification, whatever else does.
ESSENTIAL = ('order.created', 'order.updated')
# WooCommerce checks a new address by posting this to it, unsigned.
_PING = re.compile(rb'webhook_id=\d{1,20}')


class Rejected(Exception):
    """Not a notification from this connection's store. No reason is given."""


def receiver_url(conn_id) -> str:
    """Where this connection's store posts, beside the address its key came to."""
    from . import woocommerce_auth
    parts = urlsplit(woocommerce_auth.config()['callback_url'])
    base = parts.path.removesuffix('/integrations/woocommerce/callback')
    return parts._replace(path=f'{base}{RECEIVER}{UUID(str(conn_id))}', query='').geturl()


def is_ours(hook: dict, conn_id) -> bool:
    """By address, not by a stored id: an id survives in our records after a
    merchant restores an old copy of the store, and could be someone else's by then."""
    return urlsplit(str(hook.get('delivery_url') or '')).path.endswith(f'{RECEIVER}{UUID(str(conn_id))}')


class HookClient(woocommerce.Client):
    """Reads like the ordinary client, and writes webhooks. Nothing else."""

    def list(self) -> list[dict]:
        return self._paged(HOOKS_PATH, {'status': 'all'})

    def create(self, body: dict) -> dict:
        return self._write('POST', None, body)

    def update(self, hook_id: int, body: dict) -> dict:
        return self._write('PUT', hook_id, body)

    def delete(self, hook_id: int) -> dict:
        return self._write('DELETE', hook_id, None)

    def _write(self, method: str, hook_id, body) -> dict:
        path = HOOKS_PATH if hook_id is None else f'{HOOKS_PATH}/{int(hook_id)}'
        try:
            with self._http.stream(method, path, json=body,
                                   params={'force': 'true'} if method == 'DELETE' else None) as r:
                if r.status_code in (401, 403):
                    raise woocommerce.SourceAuthError('the store did not allow webhooks')
                if r.status_code not in (200, 201):
                    raise woocommerce.SourceTemporaryError(f'the store did not accept the webhook ({r.status_code})')
                data = json.loads(net_guard.read_capped(r))
        except (httpx.HTTPError, ValueError):
            raise woocommerce.SourceTemporaryError('the store is unreachable') from None
        return data if isinstance(data, dict) else {}


def _settle(client: HookClient, conn_id, url: str, secret: str, everything: bool) -> dict:
    """Make the store hold exactly one live hook of ours for each topic.

    `everything` rewrites the secret on the ones that already look right. A store
    never shows a secret back, so after a new one is chosen that is the only way
    to know both sides hold the same.
    """
    ours: dict[str, list] = {}
    for hook in client.list():
        if is_ours(hook, conn_id) and hook.get('id'):
            ours.setdefault(str(hook.get('topic') or ''), []).append(hook)
    ids, live, changed, problem = [], [], False, None
    for topic in TOPICS:
        have = sorted(ours.pop(topic, []), key=lambda h: (h.get('status') != 'active', int(h['id'])))
        want = {'name': f'IDRAK {topic}', 'topic': topic, 'delivery_url': url, 'secret': secret, 'status': 'active'}
        try:
            for extra in have[1:]:
                client.delete(extra['id'])
                changed = True
            if have and have[0].get('status') == 'active' and have[0].get('delivery_url') == url and not everything:
                ids.append(int(have[0]['id']))
            else:
                kept = client.update(have[0]['id'], want) if have else client.create(want)
                ids.append(int(kept.get('id') or have[0]['id']))
                changed = True
            live.append(topic)
        except woocommerce.SourceAuthError:
            raise
        except woocommerce.SourceTemporaryError as exc:
            # A store that knows no such topic still delivers the others.
            problem = str(exc)
    # Ours, for a topic IDRAK no longer listens to.
    for hook in [h for hooks in ours.values() for h in hooks]:
        try:
            client.delete(hook['id'])
        except woocommerce.SourceTemporaryError:
            pass
    return {'ids': ids, 'live': live, 'changed': changed, 'problem': problem}


async def assert_webhooks(connection: dict, org_id: str, transport=None) -> dict:
    """Register our hooks, or find out that they are still there and put right what is not.

    States: healthy | recreated | consent_needed | failed. Only the store's own
    refusal is final; anything else is tried again by the queue. Reading carries
    on by schedule in every one of them.
    """
    import anyio

    from . import woocommerce_auth
    conn_id = str(connection['id'])
    creds = await woocommerce_auth.credentials(connection, org_id)
    if creds.get('permissions') != SCOPE:
        return {'state': 'consent_needed', 'detail': 'the owner approved reading only'}
    async with db.transaction() as c:
        # Chosen once and stored before the store learns it: the first
        # notification can arrive before the store has finished answering us.
        row = await c.fetchrow(
            '''select webhook_secret_encrypted, webhook_ids from pos_wc_credentials
               where provider_code=$1 and account_ref=$2 and org_id=$3 for update''',
            PROVIDER, connection['account_ref'], org_id)
        if not row:
            raise woocommerce.SourceAuthError('This store needs to be linked again')
        fresh = not row['webhook_secret_encrypted'] or not row['webhook_ids']
        if row['webhook_secret_encrypted']:
            secret = woocommerce_auth._decrypt(row['webhook_secret_encrypted'])['secret']
        else:
            secret = secrets.token_urlsafe(32)
            await c.execute(
                '''update pos_wc_credentials set webhook_secret_encrypted=$4, updated_at=now()
                   where provider_code=$1 and account_ref=$2 and org_id=$3''',
                PROVIDER, connection['account_ref'], org_id, woocommerce_auth._encrypt({'secret': secret}))
    client = HookClient((connection.get('config') or {}).get('origin') or creds['origin'],
                        creds['consumer_key'], creds['consumer_secret'], transport=transport)
    try:
        done = await anyio.to_thread.run_sync(
            lambda: _settle(client, conn_id, receiver_url(conn_id), secret, fresh))
    except woocommerce.SourceAuthError as exc:
        # The store may refuse this and still let us read, so it does not by
        # itself end the connection: the next read finds out about the key.
        await _remember(connection, org_id, [], [])
        return {'state': 'failed', 'detail': str(exc), 'final': True}
    except (woocommerce.SourceTemporaryError, net_guard.UnsafeDestination) as exc:
        # Asked and not answered. What was confirmed before still stands.
        await db.execute(
            '''update pos_connections set config = coalesce(config,'{}'::jsonb) || '{"webhooks_checked": true}'::jsonb
               where id=$1 and org_id=$2''', connection['id'], org_id)
        return {'state': 'failed', 'detail': str(exc)}
    finally:
        client.close()
    working = all(t in done['live'] for t in ESSENTIAL)
    await _remember(connection, org_id, done['ids'], done['live'] if working else [])
    if not working:
        return {'state': 'failed', 'detail': done['problem'] or 'the store did not accept the order webhooks'}
    return {'state': 'recreated' if done['changed'] else 'healthy', 'detail': done['problem']}


async def _remember(connection: dict, org_id, ids: list, topics: list) -> None:
    """The ids beside the key; on the connection, only what a screen needs to say."""
    async with db.transaction() as c:
        # A connection its owner ended while this ran stays ended.
        alive = await c.fetchval(
            "select 1 from pos_connections where id=$1 and org_id=$2 and status<>'disconnected' for update",
            connection['id'], org_id)
        if not alive:
            return
        await c.execute(
            '''update pos_wc_credentials set webhook_ids=$4, updated_at=now()
               where provider_code=$1 and account_ref=$2 and org_id=$3''',
            PROVIDER, connection['account_ref'], org_id, ids)
        await c.execute(
            '''update pos_connections set updated_at=now(), config = (coalesce(config,'{}'::jsonb) - 'webhooks')
                   || jsonb_build_object('webhooks_checked', true)
                   || case when $3::jsonb = '[]'::jsonb then '{}'::jsonb else jsonb_build_object('webhooks', $3::jsonb) end
               where id=$1 and org_id=$2''', connection['id'], org_id, sorted(topics))


async def remove(connection: dict, org_id: str, creds: dict, transport=None) -> int:
    """Take our hooks out of a store its owner is disconnecting. Best effort: a
    store that is off the air keeps hooks that no longer mean anything here, and
    disables them itself once they go unanswered."""
    import anyio
    if creds.get('permissions') != SCOPE:
        return 0

    def clear() -> int:
        client = HookClient((connection.get('config') or {}).get('origin') or creds['origin'],
                            creds['consumer_key'], creds['consumer_secret'], transport=transport)
        try:
            mine = [h for h in client.list() if is_ours(h, connection['id']) and h.get('id')]
            for hook in mine:
                client.delete(hook['id'])
            return len(mine)
        finally:
            client.close()
    try:
        with anyio.move_on_after(20):
            return await anyio.to_thread.run_sync(clear, abandon_on_cancel=True)
    except Exception:  # noqa: BLE001 - the key is wiped regardless
        pass
    return 0


def _source_time(body: dict) -> dt.datetime | None:
    try:
        return woocommerce._gmt(body.get('date_modified_gmt') or body.get('date_created_gmt'))
    except Exception:
        return None


async def receive(conn_id: str, headers, raw: bytes, background=None) -> dict:
    """One delivery. Authenticated by the connection's own secret, over the raw
    bytes, before anything in it is believed; bound to one business by the row the
    secret came from. Nothing in the body is ever written to the books."""
    if not headers.get('x-wc-webhook-signature') and _PING.fullmatch(raw or b''):
        return {'status': 'ok'}
    try:
        conn_id = str(UUID(str(conn_id)))
    except ValueError:
        raise Rejected() from None
    conn = await db.fetchrow(
        '''select p.id, p.org_id, p.provider_code, p.account_ref, p.config, p.status, k.webhook_secret_encrypted
           from pos_connections p join pos_wc_credentials k
             on k.provider_code=p.provider_code and k.account_ref=p.account_ref and k.org_id=p.org_id
           where p.id=$1 and p.provider_code=$2 and p.status<>'disconnected'
             and k.webhook_secret_encrypted is not null and k.credentials_encrypted is not null''', conn_id, PROVIDER)
    if not conn:
        raise Rejected()
    from . import woocommerce_auth
    secret = woocommerce_auth._decrypt(conn['webhook_secret_encrypted'])['secret']
    if not woocommerce.verify_signature(raw, secret, headers.get('x-wc-webhook-signature') or ''):
        raise Rejected()
    topic = str(headers.get('x-wc-webhook-topic') or '')
    try:
        body = json.loads(raw)
    except ValueError:
        body = None
    if topic not in TOPICS or not isinstance(body, dict):
        return {'status': 'ignored'}
    if not autosync.enabled_globally() or not autosync.connection_enabled(dict(conn)):
        return {'status': 'ignored'}
    # A variation is read through the product it belongs to.
    named = body.get('parent_id') if topic.startswith('product.') and body.get('parent_id') else body.get('id')
    named = [int(named)] if isinstance(named, int) and not isinstance(named, bool) and named > 0 else []
    stream = 'incremental' if topic.startswith('order.') else 'inventory'
    # The store numbers each delivery; the body is part of the identity too, so a
    # number used twice for different news does not hide the second.
    event_id = (f"{topic}:{str(headers.get('x-wc-webhook-delivery-id') or '')[:64]}:"
                f'{hashlib.sha256(raw).hexdigest()[:32]}')
    org_id = conn['org_id']
    async with db.transaction() as c:
        # The connection first, as everywhere; then record and queue together, so
        # a delivery is never marked as seen without the work it asked for.
        await c.fetchval('select 1 from pos_connections where id=$1 and org_id=$2 for update', conn_id, org_id)
        new = await c.fetchval(
            '''insert into pos_webhook_deliveries(org_id,connection_id,event_id,topic,stream,source_at,received_at)
               values($1,$2,$3,$4,$5,$6,clock_timestamp()) on conflict (connection_id,event_id) do nothing
               returning id''', org_id, conn_id, event_id, topic, stream, _source_time(body))
        if not new:
            return {'status': 'duplicate'}
        if stream == 'incremental':
            queued = await jobs.enqueue(org_id, conn_id, trigger='webhook', named=named, conn=c)
        else:
            queued = None
            for kind in jobs.STREAM_KINDS:
                queued = await jobs.enqueue_stream(org_id, conn_id, kind, trigger='webhook', named=named, conn=c)
    if not queued:
        return {'status': 'ignored'}
    if background is not None:
        background.add_task(jobs.refresh, org_id, conn_id)
    return {'status': 'queued'}


async def purge_deliveries(keep_days: int = KEEP_DAYS) -> None:
    """The record of what arrived is for measuring and for spotting a repeat, and
    a repeat from last month cannot double anything: records have identities of
    their own. Only the kinds that carry a stream; the rest rely on theirs."""
    await db.execute(
        '''delete from pos_webhook_deliveries where stream is not null
             and received_at < now() - make_interval(days => $1)''', int(keep_days))
