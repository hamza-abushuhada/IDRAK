import hashlib
import hmac
import json
import logging
import os
import secrets
import time
from urllib.error import HTTPError, URLError
from urllib.parse import urlsplit
from urllib.request import HTTPRedirectHandler, Request, build_opener

import demo_server as lab

log = logging.getLogger(__name__)
PATH = '/integrations/lab/notify'
TIMEOUT = 20
STORE_KEY_TIMEOUT = 5
SIG_PREFIX = b'idrak-lab-notify:'

import contextvars
_DEFERRED: contextvars.ContextVar = contextvars.ContextVar('idrak_notify_deferred', default=None)


def start_deferring():
    queue = []
    _DEFERRED.set(queue)
    return queue


def defer(shop, channel):
    queue = _DEFERRED.get()
    if queue is None:
        return False
    if (shop, channel) not in queue:
        queue.append((shop, channel))
    return True


def flush(queue):
    for shop, channel in queue or []:
        try:
            notify(shop, channel)
        except Exception as exc:
            log.warning('IDRAK deferred notify error: %s', type(exc).__name__)


class _NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, *args, **kwargs):
        return None


def target():
    value = os.environ.get('IDRAK_CONNECT_NOTIFY_URL', '').strip()
    if not value:
        return None
    parts = urlsplit(value)
    if (parts.scheme != 'https' or not parts.hostname or parts.username or parts.password or parts.port not in (None, 443)
            or parts.path != PATH or parts.query or parts.fragment):
        log.warning('IDRAK_CONNECT_NOTIFY_URL is not a valid HTTPS notify address; notifications disabled')
        return None
    return f'https://{parts.hostname}{PATH}'


def body_for(shop, org_id, channel):
    return json.dumps({'shop_id': shop, 'org_id': org_id, 'channel': channel, 'ts': int(time.time()),
                       'nonce': secrets.token_urlsafe(16)}, separators=(',', ':')).encode()


def signature(shop, raw):
    return hmac.new(lab.shop_secret(shop).encode(), SIG_PREFIX + raw, hashlib.sha256).hexdigest()


STORE_KEY_PATH = '/integrations/store/notify'
STORE_SIG_PREFIX = b'idrak-store-notify:'


def store_key_body(shop, key_id):
    return json.dumps({'key_id': key_id, 'shop_id': shop, 'channel': 'web', 'ts': int(time.time()),
                       'nonce': secrets.token_urlsafe(16)}, separators=(',', ':')).encode()


def store_key_signature(key_id, raw):
    import api_keys
    return hmac.new(api_keys.notify_secret(key_id).encode(), STORE_SIG_PREFIX + raw, hashlib.sha256).hexdigest()


def notify(shop, channel, opener=None):
    if channel == 'web':
        notify_store_keys(shop, opener)
    try:
        url = target()
        if not url or channel not in ('pos', 'web'):
            return None
        with lab.connect(lab.SOURCE_DB) as db:
            row = db.execute('SELECT org_id FROM lab_bindings WHERE shop_id=?', (shop,)).fetchone()
        if not row:
            return None
        raw = body_for(shop, row['org_id'], channel)
        return _send(url, raw, signature(shop, raw), opener)
    except Exception as exc:
        log.warning('IDRAK notify error: %s', type(exc).__name__)
        return None


def notify_store_keys(shop, opener=None):
    statuses = []
    try:
        url = target()
        if not url:
            return statuses
        url = url[:-len(PATH)] + STORE_KEY_PATH
        import api_keys
        for key_id in api_keys.subscribers(shop):
            raw = store_key_body(shop, key_id)
            statuses.append(_send(url, raw, store_key_signature(key_id, raw), opener, timeout=STORE_KEY_TIMEOUT, attempts=1))
    except Exception as exc:
        log.warning('IDRAK store notify error: %s', type(exc).__name__)
    return statuses


def _send(url, raw, sig, opener=None, timeout=TIMEOUT, attempts=2):
    request = Request(url, data=raw, method='POST', headers={
        'Content-Type': 'application/json', 'X-Idrak-Signature': sig, 'User-Agent': 'IDRAK-Connect-Lab'})
    opener = opener or build_opener(_NoRedirect)
    status = 0
    for attempt in range(attempts):
        try:
            with opener.open(request, timeout=timeout) as response:
                return response.status
        except HTTPError as exc:
            if exc.code < 500:
                log.warning('IDRAK notify rejected: status=%s', exc.code)
                return exc.code
            status = exc.code
        except (URLError, TimeoutError, OSError):
            status = 0
        if attempt + 1 < attempts:
            time.sleep(0.5)
    log.warning('IDRAK notify failed after retry: status=%s', status)
    return status
