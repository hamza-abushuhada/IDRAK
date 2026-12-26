from __future__ import annotations

import base64
import binascii
import dataclasses
import datetime as dt
import hashlib
import hmac
import html
import time
from decimal import Decimal

import httpx

from . import adapter, identity, model, net_guard

API_PATH = '/wp-json/wc/v3'
PER_PAGE = 100
MAX_PAGES = 60
TOLERANCE = Decimal('0.011')

OVERLAP = dt.timedelta(minutes=5)
INITIAL_WINDOW = dt.timedelta(days=7)
MAX_WINDOWS = 30
MAX_EVENTS = 1000
FULL_READ_EVERY = dt.timedelta(hours=24)
WEBHOOK_TOPICS = ('order.created', 'order.updated', 'order.deleted', 'order.restored',
                  'product.created', 'product.updated', 'product.deleted', 'product.restored')
STOCK_PARENT = 'parent'

STATUSES = ('pending', 'processing', 'on-hold', 'completed', 'cancelled',
            'refunded', 'failed', 'trash', 'checkout-draft')
REALISED_STATUSES = ('processing', 'completed')
VOID_STATUSES = ('cancelled',)
RETURNED_STATUSES = ('refunded',)
ELIGIBLE_STATUSES = REALISED_STATUSES + VOID_STATUSES + RETURNED_STATUSES
WATCHED_STATUSES = ELIGIBLE_STATUSES + ('pending', 'on-hold', 'failed', 'trash')

CORE_GATEWAYS = {'cod': 'cash', 'cheque': 'check', 'bacs': 'other', 'paypal': 'online'}


class SourceAuthError(adapter.SourceAuthError):
    pass


class SourceTemporaryError(adapter.SourceTemporaryError):
    pass


class ReconciliationError(model.InvalidEvent):
    pass


def _d(value) -> Decimal:
    if value is None or value == '':
        return Decimal('0')
    return model.q3(value)


def _gmt(value) -> dt.datetime:
    if not isinstance(value, str) or not value.strip():
        raise model.InvalidEvent(f'bad timestamp: {value!r}')
    text = value.strip().replace('Z', '')
    try:
        stamp = dt.datetime.fromisoformat(text)
    except ValueError:
        raise model.InvalidEvent(f'bad timestamp: {value!r}') from None
    if stamp.tzinfo is None:
        stamp = stamp.replace(tzinfo=dt.timezone.utc)
    return stamp.astimezone(dt.timezone.utc)


def _fmt(when: dt.datetime) -> str:
    return model._to_utc(when).replace(tzinfo=None).isoformat(timespec='seconds')


def payment_method_for(gateway_id) -> str:
    if not isinstance(gateway_id, str) or not gateway_id.strip():
        return 'unspecified'
    return CORE_GATEWAYS.get(gateway_id.strip().lower(), 'other')


def payment_breakdown(order: dict) -> list[dict]:
    gateway = order.get('payment_method')
    if not isinstance(gateway, str) or not gateway.strip():
        return []
    paid = order.get('date_paid_gmt')
    return [{'source_type': gateway.strip().lower(), 'source_type_id': order.get('transaction_id') or None,
             'source_name': str(order.get('payment_method_title') or '').strip() or None,
             'method': payment_method_for(gateway),
             'amount': _d(order.get('total')),
             'paid_at': _gmt(paid) if paid else None}]


def eligibility(order: dict) -> str:
    status = str(order.get('status') or '').strip().lower()
    if status not in STATUSES:
        raise model.InvalidEvent(f'unknown order status: {order.get("status")!r}')
    if status in VOID_STATUSES:
        return 'void'
    if status in RETURNED_STATUSES:
        return 'returned'
    if status in REALISED_STATUSES:
        return 'realised' if order.get('date_paid_gmt') else 'not_realised'
    return 'not_realised'


def _stated_cost(doc: dict, field: str) -> "Decimal | None":
    cogs = doc.get('cost_of_goods_sold')
    value = cogs.get(field) if isinstance(cogs, dict) else None
    try:
        cost = abs(_d(value)) if value not in (None, '') else Decimal('0')
    except Exception:
        return None
    return cost if cost > 0 else None


def _line(li: dict, *, as_return: bool = False) -> "model.SaleLine | None":
    qty = _d(li.get('quantity'))
    if qty == 0:
        return None
    subtotal, total = _d(li.get('subtotal')), _d(li.get('total'))
    if as_return:
        subtotal, total = abs(subtotal), abs(total)
    name = str(li.get('name') or '').strip() or li.get('sku') or 'Item'
    external = li.get('variation_id') or li.get('product_id')
    gtin = li.get('global_unique_id')
    cost = _stated_cost(li, 'value')
    return model.SaleLine(
        product=model.ProductRef(name=name, sku=str(li.get('sku') or '').strip() or None,
                                 barcode=str(gtin).strip() if isinstance(gtin, str) and gtin.strip() else None,
                                 external_id=(str(external) if external else
                                              'name:' + ' '.join(name.lower().split())[:100])),
        quantity=abs(qty), unit_price=(subtotal / abs(qty)),
        unit_cost=cost / abs(qty) if cost else Decimal('0'), cost_known=cost is not None,
        discount=model.q3(subtotal - total))


def _charges(doc: dict, *, as_return: bool = False) -> dict:
    sign = Decimal('-1') if as_return else Decimal('1')
    out = {'shipping': Decimal('0'), 'fees': Decimal('0'), 'charges_tax': Decimal('0')}
    for key, field in (('shipping_lines', 'shipping'), ('fee_lines', 'fees')):
        for row in doc.get(key) or []:
            if isinstance(row, dict):
                out[field] += sign * _d(row.get('total'))
                out['charges_tax'] += sign * _d(row.get('total_tax'))
    return {k: model.q3(v) for k, v in out.items()}


def _line_tax(doc: dict) -> Decimal:
    return model.q3(sum((abs(_d(li.get('total_tax'))) for li in doc.get('line_items') or []
                         if isinstance(li, dict)), Decimal('0')))


def _tolerance(doc: dict) -> Decimal:
    return max(TOLERANCE, Decimal('0.005') * len(doc.get('line_items') or []))


def map_order(order: dict, *, branch: str | None = None, store_id: str | None = None) -> "model.Event | None":
    if not isinstance(order, dict):
        raise model.InvalidEvent('order is not an object')
    oid = order.get('id')
    if not isinstance(oid, int) or isinstance(oid, bool) or oid <= 0:
        raise model.InvalidEvent('order has no id')
    number = str(order.get('number') or oid).strip()
    if not number:
        raise model.InvalidEvent('order has no number')
    state = eligibility(order)
    if state == 'not_realised':
        return None
    when = _gmt(order.get('date_paid_gmt') or order.get('date_created_gmt'))
    version = str(order.get('date_modified_gmt') or order.get('date_created_gmt') or '')
    lines = [l for l in (_line(li) for li in order.get('line_items') or []) if l is not None]
    if state == 'void':
        void = model.Sale(external_id=str(oid), invoice_number=number, occurred_at=when,
                          lines=lines or [model.SaleLine(product=model.ProductRef(name='Cancelled order'),
                                                         quantity=Decimal('1'), unit_price=Decimal('0'),
                                                         cost_known=False)],
                          branch=branch, store_id=store_id, status='void',
                          payment_method=payment_method_for(order.get('payment_method')))
        return model.Event(type=model.EVENT_SALE_VOID, external_id=str(oid), occurred_at=when,
                           payload=void, version=version)
    if not lines:
        raise model.InvalidEvent(f'order {number}: no line items to import')
    booked = 'completed'
    sale = model.Sale(external_id=str(oid), invoice_number=number, occurred_at=when, lines=lines,
                      branch=branch, store_id=store_id,
                      customer_external_id=(str(order['customer_id']) if order.get('customer_id') else None),
                      customer_email=str(((order.get('billing') or {}).get('email') or '')).strip() or None,
                      customer_phone=str(((order.get('billing') or {}).get('phone') or '')).strip() or None,
                      payment_method=payment_method_for(order.get('payment_method')),
                      discount=Decimal('0'), tax=_line_tax(order), status=booked,
                      payments=payment_breakdown(order), **_charges(order))
    mapped = model.q3(sale.total() + sale.charges())
    stated = _d(order.get('total'))
    if abs(mapped - stated) > _tolerance(order):
        raise ReconciliationError(
            f'order {number}: parts come to {mapped} but the store states {stated}')
    return model.Event(type=model.EVENT_SALE, external_id=str(oid),
                       occurred_at=when, payload=sale, version=version)


def map_refund(refund: dict, order: dict, *, branch: str | None = None,
               store_id: str | None = None) -> "model.Event":
    if not isinstance(refund, dict) or not isinstance(order, dict):
        raise model.InvalidEvent('refund is not an object')
    rid, oid = refund.get('id'), order.get('id')
    if not isinstance(rid, int) or not isinstance(oid, int):
        raise model.InvalidEvent('refund has no id')
    number = str(order.get('number') or oid).strip()
    rows = [li for li in refund.get('line_items') or [] if isinstance(li, dict)]
    lines = [l for l in (_line(li, as_return=True) for li in rows) if l is not None]
    charges = _charges(refund, as_return=True)
    when = _gmt(refund.get('date_created_gmt'))
    stated = refund.get('amount')
    returned = abs(_d(stated)) if stated not in (None, '') else abs(_d(refund.get('total')))
    tax = _line_tax(refund)
    by_amount = model.q3(sum((abs(_d(li.get('total'))) for li in rows if _d(li.get('quantity')) == 0),
                             Decimal('0')))
    if not lines and not by_amount:
        by_amount = max(Decimal('0'), model.q3(returned - tax - sum(charges.values())))
    if not lines and returned <= 0:
        raise NoRefundLines(
            f'refund {rid} on order {number}: no line items and no amount')
    sale = model.Sale(external_id=f'{oid}-r{rid}', invoice_number=f'{number}-R{rid}',
                      occurred_at=when, lines=lines, branch=branch, store_id=store_id,
                      payment_method=payment_method_for(order.get('payment_method')),
                      discount=Decimal('0'), tax=tax, adjustment=by_amount,
                      status='returned', **charges)
    if stated not in (None, ''):
        mapped = model.q3(sale.total() + sale.charges())
        if abs(mapped - returned) > _tolerance(refund):
            raise ReconciliationError(
                f'refund {rid} on order {number}: parts come to {mapped} '
                f'but the store states {returned}')
    return model.Event(type=model.EVENT_REFUND, external_id=f'{oid}-r{rid}', occurred_at=when,
                       payload=sale, version=str(refund.get('date_created_gmt') or ''))


def _variation_name(parent: dict, variation: dict) -> str:
    base = str(parent.get('name') or '').strip()
    bits = [str(a.get('option') or '').strip() for a in (variation.get('attributes') or [])
            if isinstance(a, dict) and str(a.get('option') or '').strip()]
    return f"{base} — {', '.join(bits)}" if base and bits else (base or f"#{variation.get('id')}")


def product_event(row: dict, *, parent: dict | None = None) -> 'model.Event | None':
    if not isinstance(row, dict):
        raise model.InvalidEvent('product is not an object')
    pid = row.get('id')
    if not isinstance(pid, int) or pid <= 0:
        raise model.InvalidEvent('product has no id')
    if parent is None and str(row.get('type') or '') == 'variable':
        return None
    if str(row.get('status') or 'publish') not in ('publish', 'private'):
        return None
    name = _variation_name(parent, row) if parent is not None else str(row.get('name') or '').strip()
    if not name:
        raise model.InvalidEvent('product has no name')
    cats = [str(c.get('name') or '').strip() for c in ((parent or row).get('categories') or [])
            if isinstance(c, dict) and str(c.get('name') or '').strip()]
    ref = model.ProductRef(name=name, sku=str(row.get('sku') or '').strip() or None,
                           barcode=str(row.get('global_unique_id') or '').strip() or None,
                           category=cats[0] if cats else None, also_in=tuple(cats[1:]),
                           external_id=str(pid))
    price = row.get('price')
    if price in (None, ''):
        price = row.get('regular_price')
    try:
        unit = None if price in (None, '') else _d(price)
    except Exception:
        raise model.InvalidEvent('product price is not a number')
    version = str(row.get('date_modified_gmt') or row.get('date_created_gmt') or '')
    return model.Event(type=model.EVENT_PRODUCT, external_id=str(pid),
                       occurred_at=_gmt(version) if version else dt.datetime.now(dt.timezone.utc),
                       payload=model.ProductUpdate(external_id=str(pid), product=ref,
                                                   cost=_stated_cost(row, 'total_value'), price=unit),
                       version=version)


def stock_quantity(row: dict, parent: dict | None = None):
    if not isinstance(row, dict):
        return None
    managed = row.get('manage_stock')
    if managed == STOCK_PARENT:
        if parent is None or parent.get('manage_stock') is not True:
            return None
        qty = parent.get('stock_quantity')
    elif managed is True:
        qty = row.get('stock_quantity')
    else:
        return None
    if isinstance(qty, bool) or not isinstance(qty, (int, float)):
        return None
    return Decimal(str(qty))


def stock_event(row: dict, *, parent: dict | None = None, branch: str | None = None,
                store_id: str | None = None, checked_at: dt.datetime | None = None) -> 'model.Event | None':
    qty = stock_quantity(row, parent)
    if qty is None:
        return None
    pev = product_event(row, parent=parent)
    if pev is None:
        return None
    pid = str(row.get('id'))
    when = checked_at or dt.datetime.now(dt.timezone.utc)
    key = f"{store_id or 'store'}:{pid}"
    return model.Event(
        type=model.EVENT_INVENTORY, external_id=key, occurred_at=when,
        payload=model.InventoryMovement(
            external_id=key, product=pev.payload.product, branch=branch or '',
            delta=qty, occurred_at=when, reason='woocommerce_balance',
            absolute=True, store_id=store_id),
        version=str(row.get('date_modified_gmt') or ''))


def verify_signature(body: bytes, secret: str, signature: str) -> bool:
    if not secret or not signature:
        return False
    try:
        sent = base64.b64decode(str(signature).strip(), validate=True)
    except (binascii.Error, ValueError):
        return False
    mac = hmac.new(secret.encode('utf-8'), body, hashlib.sha256).digest()
    return hmac.compare_digest(mac, sent)


class NoRefundLines(model.InvalidEvent):
    pass

class UnimportableOrder(model.Event):
    @classmethod
    def of(cls, order: dict, exc: Exception):
        oid = str((order or {}).get('id') or 'unknown')
        ev = cls(type=model.EVENT_SALE, external_id=oid, occurred_at=dt.datetime.now(dt.timezone.utc),
                 payload=model.Sale(external_id=oid, invoice_number=oid,
                                    occurred_at=dt.datetime.now(dt.timezone.utc), lines=[]))
        ev.reason = str(exc) or exc.__class__.__name__
        return ev

    def validate(self) -> None:
        raise model.InvalidEvent(getattr(self, 'reason', 'order cannot be imported'))


class UnattributableRefund(model.Event):
    @classmethod
    def of(cls, key: str, order: dict, refund: dict):
        when = dt.datetime.now(dt.timezone.utc)
        ev = cls(type=model.EVENT_REFUND, external_id=key, occurred_at=when,
                 payload=model.Sale(external_id=key, invoice_number=key, occurred_at=when, lines=[]))
        ev.order_number = str((order or {}).get('number') or (order or {}).get('id') or '')
        ev.amount = str((refund or {}).get('amount') or '')
        return ev

    def validate(self) -> None:
        raise identity.Conflict('refund', 'refund_without_lines', self.external_id)


class Withdrawn(model.Event):
    pass

class Client:
    def __init__(self, origin: str, consumer_key: str, consumer_secret: str, transport=None,
                 before_request=None):
        parts = net_guard.normalise_origin(origin)
        self.origin = parts['origin']
        self.host = parts['host']
        self.before_request = before_request
        self._http = httpx.Client(
            base_url=self.origin, follow_redirects=False, trust_env=False,
            transport=transport if transport is not None else net_guard.guarded_transport(),
            timeout=httpx.Timeout(net_guard.TOTAL_TIMEOUT, connect=net_guard.CONNECT_TIMEOUT,
                                  read=net_guard.READ_TIMEOUT),
            auth=(consumer_key, consumer_secret),
            headers={'Accept': 'application/json', 'User-Agent': 'IDRAK-Connect'})

    def close(self) -> None:
        self._http.close()

    def get(self, path: str, params: dict | None = None) -> tuple:
        if self.before_request:
            self.before_request()
        url = self._http.build_request('GET', path, params=params).url
        if f'{url.scheme}://{url.netloc.decode()}' != self.origin:
            raise SourceAuthError('refusing to send store credentials to another origin')
        try:
            with self._http.stream('GET', path, params=params) as r:
                if r.status_code in (301, 302, 303, 307, 308):
                    raise SourceTemporaryError('the store redirected the API request')
                if r.status_code in (401, 403):
                    raise SourceAuthError('the store rejected the API key')
                if r.status_code == 404:
                    raise SourceAuthError('the WooCommerce REST API is not available at this address')
                if r.status_code == 429 or r.status_code >= 500:
                    raise SourceTemporaryError(f'the store is temporarily unavailable ({r.status_code})')
                if r.status_code != 200:
                    raise SourceTemporaryError(f'the store refused the request ({r.status_code})')
                body = net_guard.read_capped(r)
                total = r.headers.get('X-WP-TotalPages') or r.headers.get('x-wp-totalpages')
        except net_guard.UnsafeDestination:
            raise
        except httpx.HTTPError:
            raise SourceTemporaryError('the store is unreachable') from None
        import json
        try:
            return json.loads(body), (int(total) if total and str(total).isdigit() else None)
        except ValueError:
            raise SourceTemporaryError('the store sent a response that is not JSON') from None

    def _paged(self, path: str, params: dict) -> list[dict]:
        out = []
        for page in range(1, MAX_PAGES + 1):
            data, pages = self.get(path, {**params, 'per_page': PER_PAGE, 'page': page})
            if not isinstance(data, list):
                raise SourceTemporaryError('the store sent an unexpected collection')
            out += [row for row in data if isinstance(row, dict)]
            if len(data) < PER_PAGE or (pages is not None and page >= pages):
                return out
        raise SourceTemporaryError('too many order pages')

    def index(self) -> dict:
        data, _ = self.get(API_PATH)
        return data if isinstance(data, dict) else {}

    def settings_currency(self) -> str:
        data, _ = self.get(f'{API_PATH}/settings/general/woocommerce_currency')
        value = (data or {}).get('value') if isinstance(data, dict) else None
        return str(value or '').strip().upper()

    def identity(self) -> dict:
        data, _ = self.get(f'{API_PATH}/system_status',
                           {'_fields': 'environment.store_id,environment.home_url'})
        env = (data or {}).get('environment') if isinstance(data, dict) else None
        env = env if isinstance(env, dict) else {}
        uid = str(env.get('store_id') or '').strip().lower()
        return {'store_uuid': uid if 8 <= len(uid) <= 64 else None,
                'home_url': str(env.get('home_url') or '').strip().rstrip('/').lower() or None}

    def site_title(self) -> str:
        data, _ = self.get('/wp-json/', {'_fields': 'name'})
        name = (data or {}).get('name') if isinstance(data, dict) else None
        return ' '.join(html.unescape(str(name or '')).split())[:60]

    def orders_by_id(self, ids) -> list[dict]:
        ids, out = sorted({int(i) for i in ids if str(i).isdigit()}), []
        for at in range(0, len(ids), PER_PAGE):
            out += self._paged(f'{API_PATH}/orders', {'include': ','.join(map(str, ids[at:at + PER_PAGE])),
                                                     'status': ','.join(WATCHED_STATUSES),
                                                     'orderby': 'id', 'order': 'asc'})
        return out

    def products_by_id(self, ids) -> list[dict]:
        ids, out = sorted({int(i) for i in ids if str(i).isdigit()}), []
        for at in range(0, len(ids), PER_PAGE):
            out += self._paged(f'{API_PATH}/products', {'include': ','.join(map(str, ids[at:at + PER_PAGE])),
                                                       'status': 'any', 'orderby': 'id', 'order': 'asc'})
        return out

    def orders(self, *, modified_after: str | None = None, statuses=REALISED_STATUSES) -> list[dict]:
        params = {'orderby': 'modified', 'order': 'asc', 'dates_are_gmt': 'true',
                  'status': ','.join(statuses)}
        if modified_after:
            params['modified_after'] = modified_after
        return self._paged(f'{API_PATH}/orders', params)

    def orders_window(self, start: str, end: str, statuses=WATCHED_STATUSES) -> list[dict]:
        params = {'orderby': 'modified', 'order': 'asc', 'dates_are_gmt': 'true',
                  'modified_after': start, 'modified_before': end,
                  'status': ','.join(statuses)}
        return self._paged(f'{API_PATH}/orders', params)

    def order_refunds(self, order_id: int) -> list[dict]:
        return self._paged(f'{API_PATH}/orders/{int(order_id)}/refunds', {})

    def products(self, modified_after: str | None = None) -> list[dict]:
        params = {'orderby': 'modified', 'order': 'asc', 'dates_are_gmt': 'true',
                  'status': 'any'}
        if modified_after:
            params['modified_after'] = modified_after
        return self._paged(f'{API_PATH}/products', params)

    def variations(self, product_id: int) -> list[dict]:
        return self._paged(f'{API_PATH}/products/{int(product_id)}/variations',
                           {'orderby': 'id', 'order': 'asc'})


class WooCommerceAdapter(adapter.POSAdapter):
    provider_code = 'woocommerce'
    display_name = 'WooCommerce'
    implemented = True
    capabilities = adapter.Capabilities(initial_import=True, incremental=True, refunds=True,
                                        webhook=True, inventory=True)

    def __init__(self, origin: str, consumer_key: str, consumer_secret: str, config: dict | None = None,
                 transport=None, *, before_request=None, single_window: bool = False, now=None,
                 store_id: str | None = None, budget_seconds: float | None = None):
        self.client = Client(origin, consumer_key, consumer_secret, transport=transport,
                             before_request=before_request)
        self.config = config or {}
        self.branch = self.config.get('branch_name')
        self.store_id = store_id or net_guard.normalise_origin(origin)['account_ref']
        self.budget_seconds = budget_seconds
        self.single_window = single_window
        self.has_more = False
        self._now = now or (lambda: dt.datetime.now(dt.timezone.utc))

    def probe(self) -> list:
        self.client.index()
        data, _ = self.client.get(f'{API_PATH}/orders', {'per_page': 5, 'orderby': 'date',
                                                         'order': 'desc', 'dates_are_gmt': 'true'})
        out = []
        for order in data if isinstance(data, list) else []:
            try:
                ev = map_order(order, branch=self.branch, store_id=self.store_id)
            except model.InvalidEvent as exc:
                ev = UnimportableOrder.of(order, exc)
            if ev is not None:
                out.append(ev)
        return out

    def initial_events(self, ctx=None):
        return []

    def fetch_changes(self, ctx):
        cur = ctx.cursor or {}
        cfg = ctx.config or {}
        now = self._now()
        origin = _gmt(cur.get('updated_at_min')) if cur.get('updated_at_min') else None
        floor = _gmt(cfg['import_since']) if cfg.get('import_since') else None
        if origin is None:
            origin = floor or now
        start = origin
        if cur.get('updated_at_min'):
            start = origin - OVERLAP
            if floor is not None and start < floor:
                start = floor
        window = dt.timedelta(seconds=int(cur.get('window_seconds') or INITIAL_WINDOW.total_seconds()))
        events: list = []
        seen_refunds: set[str] = set()
        seen_orders: set[int] = set()
        sold: dict[int, bool] = {}
        began = time.monotonic()
        for order in self.client.orders_by_id({str(r).split('-r')[0] for r in ctx.retry or []}):
            seen_orders.add(order.get('id'))
            events.extend(self._order_events(order, seen_refunds))
            self._note_sold(order, sold)
        for _ in range(MAX_WINDOWS):
            if start >= now:
                break
            end = min(now, start + window)
            try:
                window_orders = self.client.orders_window(_fmt(start), _fmt(end))
            except SourceTemporaryError:
                if start <= origin:
                    raise
                break
            for order in window_orders:
                if order.get('id') in seen_orders:
                    continue
                seen_orders.add(order.get('id'))
                events.extend(self._order_events(order, seen_refunds))
                self._note_sold(order, sold)
            start = end
            if self.single_window or len(events) >= MAX_EVENTS:
                break
            if self.budget_seconds is not None and time.monotonic() - began >= self.budget_seconds:
                break
        self.has_more = start < now
        if sold and not self.has_more and len(sold) <= PER_PAGE:
            events.extend(self._balances_of(sold))
        return events, {'updated_at_min': _fmt(start), 'window_seconds': int(window.total_seconds())}

    @staticmethod
    def _note_sold(order: dict, sold: dict) -> None:
        for li in order.get('line_items') or []:
            if isinstance(li, dict) and li.get('product_id'):
                sold[li['product_id']] = sold.get(li['product_id'], False) or bool(li.get('variation_id'))

    def _balances_of(self, sold: dict) -> list:
        checked = self._now()
        out = []
        try:
            for product in self.client.products_by_id(sold):
                rows = [(product, None)]
                if str(product.get('type') or '') == 'variable':
                    rows = [(v, product) for v in self.client.variations(product.get('id') or 0)]
                for row, parent in rows:
                    ev = stock_event(row, parent=parent, branch=self.branch,
                                     store_id=self.store_id, checked_at=checked)
                    if ev is not None:
                        out.append(ev)
        except (SourceTemporaryError, SourceAuthError, model.InvalidEvent):
            return []
        return out

    def _order_events(self, order: dict, seen_refunds: set) -> list:
        out = []
        try:
            ev = map_order(order, branch=self.branch, store_id=self.store_id)
        except model.InvalidEvent as exc:
            out.append(UnimportableOrder.of(order, exc))
            return out
        if ev is None:
            return self._withdrawn(order)
        out.append(ev)
        oid = order.get('id')
        if not (isinstance(oid, int) and (order.get('refunds') or [])):
            return out
        for refund in self.client.order_refunds(oid):
            if not isinstance(refund, dict):
                continue
            key = f"{oid}-r{refund.get('id')}"
            if key in seen_refunds:
                continue
            seen_refunds.add(key)
            try:
                rev = map_refund(refund, order, branch=self.branch, store_id=self.store_id)
            except NoRefundLines:
                out.append(UnattributableRefund.of(key, order, refund))
                continue
            except model.InvalidEvent as exc:
                out.append(UnimportableOrder.of({**order, 'number': key}, exc))
                continue
            if rev is not None:
                out.append(rev)
        return out

    def _withdrawn(self, order: dict) -> list:
        gone = map_order({**order, 'status': 'cancelled'}, branch=self.branch, store_id=self.store_id)
        keys = [gone.external_id] + [f"{gone.external_id}-r{r['id']}" for r in order.get('refunds') or []
                                     if isinstance(r, dict) and r.get('id')]
        return [Withdrawn(type=gone.type, external_id=key, occurred_at=gone.occurred_at, version=gone.version,
                          payload=dataclasses.replace(gone.payload, external_id=key)) for key in keys]

    def _catalogue_rows(self, since: str | None, named=()):
        changed = self.client.products(since)
        have = {p.get('id') for p in changed}
        for product in changed + self.client.products_by_id(
                i for i in named or [] if str(i).isdigit() and int(i) not in have):
            if str(product.get('type') or '') == 'variable':
                for variation in self.client.variations(product.get('id') or 0):
                    if isinstance(variation, dict):
                        yield variation, product
            else:
                yield product, None

    def fetch_catalog(self, ctx):
        cur = ctx.cursor or {}
        started = self._now()
        events = []
        since, full = self._since(cur, 'catalog')
        for row, parent in self._catalogue_rows(since, ctx.retry):
            try:
                ev = product_event(row, parent=parent)
            except model.InvalidEvent as exc:
                ev = UnimportableOrder.of({'number': str(row.get('id') or '')}, exc)
            if ev is not None:
                events.append(ev)
        return events, {'catalog_updated_at_min': _fmt(started),
                        'catalog_checked_at': _fmt(self._now()), **full}

    def _since(self, cur: dict, stream: str) -> tuple:
        since, full_at = cur.get(f'{stream}_updated_at_min'), cur.get(f'{stream}_full_at')
        now = self._now()
        if since and full_at and now - _gmt(full_at) < FULL_READ_EVERY:
            return _fmt(_gmt(since) - OVERLAP), {}
        return None, {f'{stream}_full_at': _fmt(now)}

    def fetch_inventory(self, ctx):
        started = self._now()
        events = []
        cur = ctx.cursor or {}
        since, full = self._since(cur, 'inventory')
        if since and int(cur.get('inventory_size') or 0) <= PER_PAGE:
            since, full = None, {'inventory_full_at': _fmt(started)}
        seen = 0
        for row, parent in self._catalogue_rows(since, ctx.retry):
            seen += 1
            ev = stock_event(row, parent=parent, branch=self.branch,
                             store_id=self.store_id, checked_at=started)
            if ev is not None:
                events.append(ev)
        return events, {'inventory_updated_at_min': _fmt(started),
                        'inventory_checked_at': _fmt(self._now()), **full,
                        **({'inventory_size': seen} if since is None else {})}

    def verify_webhook(self, headers: dict, body: bytes, secret: str) -> bool:
        lower = {str(k).lower(): v for k, v in (headers or {}).items()}
        topic = str(lower.get('x-wc-webhook-topic') or '')
        if topic and topic not in WEBHOOK_TOPICS:
            return False
        return verify_signature(body or b'', secret or '', lower.get('x-wc-webhook-signature') or '')
