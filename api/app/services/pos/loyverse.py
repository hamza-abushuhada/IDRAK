from __future__ import annotations

import datetime as dt
import hashlib
import hmac
import time
from decimal import Decimal
from urllib.parse import quote

import httpx

from . import adapter, model

API_BASE = 'https://api.loyverse.com/v1.0'
PAGE_LIMIT = 250
MAX_PAGES_PER_WINDOW = 40
INITIAL_WINDOW = dt.timedelta(days=1)
MAX_WINDOW = dt.timedelta(days=31)
HISTORY_STEPS = (dt.timedelta(days=31) - dt.timedelta(minutes=30), dt.timedelta(days=30), dt.timedelta(days=28))
MAX_EVENTS = 1000
MAX_RETRIES = 20
TOLERANCE = Decimal('0.011')
OVERLAP = dt.timedelta(minutes=5)


class SourceAuthError(adapter.SourceAuthError):
    pass


class SourceHistoryLimit(SourceAuthError):
    pass

class SourceTemporaryError(adapter.SourceTemporaryError):
    pass


class ReconciliationError(model.InvalidEvent):
    pass


def verify_signature(client_secret: str, raw: bytes, header: str | None) -> bool:
    if not client_secret or not isinstance(header, str) or len(header) != 40:
        return False
    expected = hmac.new(client_secret.encode('utf-8'), raw, hashlib.sha1).hexdigest()
    return hmac.compare_digest(expected, header.strip().lower())


def _d(value) -> Decimal:
    if value is None:
        return Decimal('0')
    if isinstance(value, bool) or not isinstance(value, (int, float, str, Decimal)):
        raise model.InvalidEvent(f'bad monetary value: {value!r}')
    try:
        d = Decimal(str(value))
    except Exception:
        raise model.InvalidEvent(f'bad monetary value: {value!r}') from None
    if not d.is_finite():
        raise model.InvalidEvent(f'bad monetary value: {value!r}')
    return d


def _iso(value: str) -> dt.datetime:
    if not isinstance(value, str) or not value:
        raise model.InvalidEvent('receipt has no date')
    d = dt.datetime.fromisoformat(value.replace('Z', '+00:00'))
    if d.tzinfo is None:
        d = d.replace(tzinfo=dt.timezone.utc)
    return d.astimezone(dt.timezone.utc)


PAYMENT_METHODS = {
    'CASH': 'cash',
    'CHECK': 'check',
    'NONINTEGRATEDCARD': 'card',
    'WORLDPAY': 'card', 'COINEY': 'card', 'IZETTLE': 'card', 'SUMUP': 'card', 'TYRO': 'card',
    'CHECURITY': 'card', 'SMARTPAY': 'card', 'YOCO': 'card', 'NICEPAY': 'card', 'PAYGATE': 'card',
    'EZETAP': 'card', 'FIRSTDATA': 'card', 'SOFTBANK': 'card', 'ONEPAY': 'card', 'KICC': 'card',
    'MERCADOPAGO': 'card',
    'OTHER': 'other',
}
ROUNDING_TYPE = 'CASHROUNDING'


def payment_method_for(source_type) -> str:
    return PAYMENT_METHODS.get(str(source_type or '').strip().upper(), 'other')


def payment_breakdown(payments: list) -> list[dict]:
    out = []
    for p in payments or []:
        if not isinstance(p, dict):
            raise model.InvalidEvent('receipt payment is not an object')
        source_type = str(p.get('type') or '').strip().upper() or None
        out.append({
            'source_type': source_type,
            'source_type_id': str(p.get('payment_type_id') or '') or None,
            'source_name': str(p.get('name') or '') or None,
            'method': None if source_type == ROUNDING_TYPE else payment_method_for(source_type),
            'amount': _d(p.get('money_amount')),
            'paid_at': _iso(p.get('paid_at')) if p.get('paid_at') else None,
        })
    return out


def _payment(payments: list) -> str:
    totals: dict[str, Decimal] = {}
    for p in payments or []:
        t = str(p.get('type') or '').upper()
        if t == ROUNDING_TYPE:
            continue
        method = payment_method_for(t)
        totals[method] = totals.get(method, Decimal('0')) + abs(_d(p.get('money_amount')))
    paying = {m: a for m, a in totals.items() if a > 0} or totals
    if not paying:
        return 'unspecified'
    if len(paying) > 1:
        return 'mixed'
    return next(iter(paying))


def _cashier(employee_id, employees: dict | None) -> str | None:
    if not isinstance(employee_id, str) or not employee_id or not employees:
        return None
    name = employees.get(employee_id)
    return str(name).strip() or None if name else None


def _included_tax(r: dict, items: list) -> list:
    def included(taxes):
        return sum((_d(t.get('money_amount')) for t in taxes or [] if t.get('type') == 'INCLUDED'), Decimal('0'))
    total = abs(included(r.get('total_taxes')))
    per_line = [abs(included(li.get('line_taxes'))) for li in items]
    if abs(sum(per_line, Decimal('0')) - total) <= TOLERANCE:
        return per_line
    worth = [abs(_d(li.get('gross_total_money')) - _d(li.get('total_discount'))) for li in items]
    whole = sum(worth, Decimal('0'))
    if not whole:
        return [Decimal('0') for _ in items]
    out = [model.q3(total * w / whole) for w in worth]
    out[-1] += total - sum(out, Decimal('0'))
    return out


def map_receipt(r: dict, stores: dict, allowed: set | None = None,
                employees: dict | None = None) -> 'model.Event | None':
    if not isinstance(r, dict):
        raise model.InvalidEvent('receipt is not an object')
    number = r.get('receipt_number')
    if not isinstance(number, str) or not number:
        raise model.InvalidEvent('receipt has no receipt_number')
    store = r.get('store_id')
    if allowed is not None and store not in allowed:
        return None
    rtype = r.get('receipt_type')
    if rtype not in ('SALE', 'REFUND'):
        raise model.InvalidEvent(f'unknown receipt_type: {rtype!r}')
    when = _iso(r.get('receipt_date') or r.get('created_at'))
    version = r.get('updated_at') or r.get('created_at') or ''
    lines = []
    items = [li for li in r.get('line_items') or [] if _d(li.get('quantity')) != 0]
    inside = _included_tax(r, items)
    for li, tax_inside in zip(items, inside):
        qty = _d(li.get('quantity'))
        gross, discount = _d(li.get('gross_total_money')), _d(li.get('total_discount'))
        if tax_inside and gross != discount:
            net = gross - discount - tax_inside
            gross = gross * net / (gross - discount)
            discount = gross - net
        name = ' '.join(x for x in (li.get('item_name'), li.get('variant_name')) if x) or li.get('sku') or 'Item'
        lines.append(model.SaleLine(
            product=model.ProductRef(name=name, sku=li.get('sku') or None, barcode=li.get('barcode') or None,
                                     external_id=li.get('variant_id') or li.get('item_id') or None),
            quantity=abs(qty), unit_price=(gross / abs(qty)),
            unit_cost=_d(li.get('cost')), discount=discount))
    added_tax = sum((_d(t.get('money_amount')) for t in (r.get('total_taxes') or []) if t.get('type') == 'ADDED'), Decimal('0'))
    status = 'returned' if rtype == 'REFUND' else 'completed'
    sale = model.Sale(external_id=number, invoice_number=number, occurred_at=when, lines=lines,
                      branch=(stores.get(store) or {}).get('name') if store else None, store_id=store,
                      customer_external_id=r.get('customer_id') or None, cashier=_cashier(r.get('employee_id'), employees),
                      payment_method=_payment(r.get('payments')), discount=Decimal('0'),
                      tax=added_tax + sum(inside, Decimal('0')), fees=_d(r.get('surcharge')),
                      status=status, payments=payment_breakdown(r.get('payments')))
    if r.get('cancelled_at'):
        void = model.Sale(external_id=number, invoice_number=number, occurred_at=when, lines=lines or [
            model.SaleLine(product=model.ProductRef(name='Cancelled receipt'), quantity=Decimal('1'), unit_price=Decimal('0'))],
            branch=sale.branch, store_id=store, payment_method=sale.payment_method, status='void')
        return model.Event(type=model.EVENT_SALE_VOID, external_id=number, occurred_at=when, payload=void, version=version)
    expected = _d(r.get('total_money')) - _d(r.get('tip')) - _d(r.get('surcharge'))
    if abs(sale.total() - model.q3(expected)) > TOLERANCE:
        raise ReconciliationError(f'receipt {number}: lines {sale.total()} do not reconcile with Loyverse total {model.q3(expected)}')
    return model.Event(type=model.EVENT_REFUND if rtype == 'REFUND' else model.EVENT_SALE,
                       external_id=number, occurred_at=when, payload=sale, version=version)


def variant_name(item: dict, variant: dict) -> str:
    options = [str(variant.get(f'option{i}_value')).strip() for i in (1, 2, 3)
               if variant.get(f'option{i}_value')]
    base = str(item.get('item_name') or '').strip()
    return (base + (' / ' + ' / '.join(options) if options else '')).strip() or base or 'Item'


def variant_price(variant: dict, allowed: set | None) -> Decimal | None:
    for store in sorted(variant.get('stores') or [], key=lambda s: str(s.get('store_id') or '')):
        if allowed is not None and store.get('store_id') not in allowed:
            continue
        if store.get('pricing_type') in (None, 'FIXED') and store.get('price') is not None:
            return _d(store.get('price'))
    if variant.get('default_pricing_type') in (None, 'FIXED') and variant.get('default_price') is not None:
        return _d(variant.get('default_price'))
    return None


def map_variant(item: dict, variant: dict, categories: dict | None = None,
                allowed: set | None = None) -> 'model.Event | None':
    if not isinstance(item, dict) or not isinstance(variant, dict):
        raise model.InvalidEvent('item or variant is not an object')
    vid = variant.get('variant_id') or variant.get('id')
    if not isinstance(vid, str) or not vid:
        raise model.InvalidEvent('variant has no variant_id')
    if variant.get('deleted_at') or item.get('deleted_at'):
        return None
    category = (categories or {}).get(item.get('category_id')) if item.get('category_id') else None
    product = model.ProductRef(name=variant_name(item, variant), sku=variant.get('sku') or None,
                               barcode=variant.get('barcode') or None, category=category or None,
                               external_id=vid)
    cost = variant.get('cost')
    update = model.ProductUpdate(external_id=vid, product=product,
                                 cost=None if cost is None else _d(cost),
                                 price=variant_price(variant, allowed))
    version = variant.get('updated_at') or item.get('updated_at') or ''
    return model.Event(type=model.EVENT_PRODUCT, external_id=vid,
                       occurred_at=_iso(version or _fmt(dt.datetime.now(dt.timezone.utc))),
                       payload=update, version=version)


def map_inventory_level(level: dict, stores: dict, allowed: set | None = None) -> 'model.Event | None':
    if not isinstance(level, dict):
        raise model.InvalidEvent('inventory level is not an object')
    vid, store = level.get('variant_id'), level.get('store_id')
    if not isinstance(vid, str) or not vid:
        raise model.InvalidEvent('inventory level has no variant_id')
    if allowed is not None and store not in allowed:
        return None
    if level.get('in_stock') is None:
        raise model.InvalidEvent(f'inventory level for {vid} has no in_stock')
    when = _iso(level.get('updated_at') or _fmt(dt.datetime.now(dt.timezone.utc)))
    movement = model.InventoryMovement(
        external_id=f'{vid}:{store}', product=model.ProductRef(name='', external_id=vid),
        branch=(stores.get(store) or {}).get('name') if store else None, delta=_d(level.get('in_stock')),
        occurred_at=when, reason='loyverse_balance', absolute=True, store_id=store)
    return model.Event(type=model.EVENT_INVENTORY, external_id=f'{vid}:{store}',
                       occurred_at=when, payload=movement, version=str(level.get('updated_at') or ''))


class UnimportableReceipt(model.Event):
    reason: Exception = None

    @classmethod
    def of(cls, r: dict, exc: Exception):
        number = str((r or {}).get('receipt_number') or 'unknown')[:64]
        sale = model.Sale(external_id=number, invoice_number=number, occurred_at=dt.datetime.now(dt.timezone.utc), lines=[])
        ev = cls(type=model.EVENT_SALE, external_id=number, occurred_at=sale.occurred_at, payload=sale)
        ev.reason = exc
        return ev

    def validate(self) -> None:
        raise model.InvalidEvent(str(self.reason)[:300])


class Client:
    def __init__(self, access_token: str, transport=None, base: str = API_BASE, before_request=None):
        self.before_request = before_request
        self._http = httpx.Client(base_url=base, timeout=20, follow_redirects=False, trust_env=False, transport=transport,
                                  headers={'Authorization': 'Bearer ' + access_token, 'Accept': 'application/json'})

    def get(self, path: str, params: dict | None = None) -> dict:
        if self.before_request:
            self.before_request()
        try:
            r = self._http.get(path, params=params)
        except httpx.HTTPError:
            raise SourceTemporaryError('Loyverse is unreachable') from None
        if r.status_code == 401:
            raise SourceAuthError('Loyverse access was revoked or has expired')
        if r.status_code == 402:
            raise SourceHistoryLimit('The Loyverse subscription of this account does not cover this')
        if r.status_code == 403:
            raise SourceAuthError('Loyverse denied access (missing permission)')
        if r.status_code == 429 or r.status_code >= 500:
            raise SourceTemporaryError(f'Loyverse temporarily unavailable ({r.status_code})')
        if r.status_code != 200:
            raise SourceTemporaryError(f'Loyverse request failed ({r.status_code})')
        if len(r.content) > 20_000_000:
            raise SourceTemporaryError('Loyverse response too large')
        return r.json()

    def merchant(self) -> dict:
        return self.get('/merchant/')

    def stores(self) -> list[dict]:
        out, cursor = [], None
        for _ in range(20):
            data = self.get('/stores', {'limit': PAGE_LIMIT, **({'cursor': cursor} if cursor else {})})
            out += data.get('stores') or []
            cursor = data.get('cursor')
            if not cursor:
                return out
        raise SourceTemporaryError('too many store pages')

    def receipts(self, updated_min: str, updated_max: str) -> list[dict]:
        out, cursor = [], None
        for _ in range(MAX_PAGES_PER_WINDOW):
            params = {'updated_at_min': updated_min, 'updated_at_max': updated_max, 'limit': PAGE_LIMIT}
            if cursor:
                params['cursor'] = cursor
            data = self.get('/receipts', params)
            out += data.get('receipts') or []
            cursor = data.get('cursor')
            if not cursor:
                return out
        raise _WindowTooLarge()


    def receipt(self, number: str) -> dict | None:
        try:
            data = self.get('/receipts/' + quote(str(number), safe=''))
        except SourceTemporaryError:
            return None
        return data if isinstance(data, dict) and data.get('receipt_number') else None

    def _paged(self, path: str, key: str, params: dict, max_pages: int = 60) -> list[dict]:
        out, cursor = [], None
        for _ in range(max_pages):
            page = {**params, 'limit': PAGE_LIMIT}
            if cursor:
                page['cursor'] = cursor
            data = self.get(path, page)
            out += data.get(key) or []
            cursor = data.get('cursor')
            if not cursor:
                return out
        raise SourceTemporaryError(f'too many {key} pages')

    def items(self, updated_min: str | None = None) -> list[dict]:
        return self._paged('/items', 'items', {'updated_at_min': updated_min} if updated_min else {})

    def categories(self) -> list[dict]:
        return self._paged('/categories', 'categories', {})

    def inventory(self, store_ids: list | None = None, updated_min: str | None = None) -> list[dict]:
        params = {}
        if store_ids:
            params['store_ids'] = ','.join(store_ids)
        if updated_min:
            params['updated_at_min'] = updated_min
        return self._paged('/inventory', 'inventory_levels', params)

    def employees(self) -> list[dict]:
        return self._paged('/employees', 'employees', {})


class _WindowTooLarge(Exception):
    pass


def _fmt(d: dt.datetime) -> str:
    return d.astimezone(dt.timezone.utc).strftime('%Y-%m-%dT%H:%M:%S.') + f'{d.microsecond // 1000:03d}Z'


class LoyverseAdapter(adapter.POSAdapter):
    provider_code = 'loyverse'
    display_name = 'Loyverse POS'
    implemented = True
    capabilities = adapter.Capabilities(initial_import=True, incremental=True, refunds=True,
                                        webhook=True, inventory=True)

    def __init__(self, access_token: str, config: dict, transport=None, now=None, *,
                 before_request=None, single_window=False, budget_seconds=None):
        self.client = Client(access_token, transport=transport, before_request=before_request)
        self.single_window = single_window
        self.budget_seconds = budget_seconds
        self.has_more = False
        self.config = config or {}
        self.stores = {s: {'name': n} for s, n in (self.config.get('store_names') or {}).items()}
        allowed = self.config.get('allowed_store_ids')
        self.allowed = set(allowed) if isinstance(allowed, list) else None
        employees = self.config.get('employee_names')
        self.employees = {str(k): str(v) for k, v in employees.items()} if isinstance(employees, dict) else {}
        self._now = now or (lambda: dt.datetime.now(dt.timezone.utc))

    def fetch_catalog(self, ctx):
        cur = ctx.cursor or {}
        since = cur.get('catalog_updated_at_min')
        started = self._now()
        categories = {c.get('id'): c.get('name') for c in self.client.categories()
                      if isinstance(c, dict) and c.get('id')}
        events = []
        for item in sorted(self.client.items(since), key=lambda i: str(i.get('updated_at') or '')):
            for variant in (item.get('variants') or []):
                ev = map_variant(item, variant, categories, self.allowed)
                if ev is not None:
                    events.append(ev)
        return events, {'catalog_updated_at_min': _fmt(started), 'catalog_checked_at': _fmt(self._now())}

    def fetch_inventory(self, ctx):
        cur = ctx.cursor or {}
        since = cur.get('inventory_updated_at_min')
        started = self._now()
        stores = sorted(self.allowed) if self.allowed else None
        events = []
        for level in sorted(self.client.inventory(stores, since), key=lambda l: str(l.get('updated_at') or '')):
            try:
                ev = map_inventory_level(level, self.stores, self.allowed)
            except model.InvalidEvent as exc:
                ev = UnimportableReceipt.of({'receipt_number': str(level.get('variant_id') or '')}, exc)
            if ev is not None:
                events.append(ev)
        return events, {'inventory_updated_at_min': _fmt(started), 'inventory_checked_at': _fmt(self._now())}

    def fetch_stores(self) -> dict:
        out = {}
        for st in self.client.stores():
            if isinstance(st, dict) and st.get('id') and not st.get('deleted_at'):
                out[str(st['id'])] = str(st.get('name') or '').strip() or str(st['id'])
        return out

    def fetch_employees(self) -> dict:
        return {str(e['id']): str(e.get('name') or '').strip() for e in self.client.employees()
                if isinstance(e, dict) and e.get('id') and str(e.get('name') or '').strip()}

    def probe(self) -> list:
        self.client.merchant()
        data = self.client.get('/receipts', {'limit': 5})
        out = []
        for r in data.get('receipts') or []:
            try:
                ev = map_receipt(r, self.stores, self.allowed)
            except model.InvalidEvent as exc:
                ev = UnimportableReceipt.of(r, exc)
            if ev is not None:
                out.append(ev)
        return out

    def initial_events(self):
        return []

    def _map(self, r):
        try:
            return map_receipt(r, self.stores, self.allowed, self.employees)
        except model.InvalidEvent as exc:
            return UnimportableReceipt.of(r, exc)

    def fetch_changes(self, ctx):
        cur = ctx.cursor or {}
        origin = _iso(cur.get('updated_at_min') or self.config.get('import_since') or _fmt(self._now()))
        floor = _iso(self.config['import_since']) if self.config.get('import_since') else origin
        start = origin
        now = self._now()
        events = []
        window = dt.timedelta(seconds=int(cur.get('window_seconds') or INITIAL_WINDOW.total_seconds()))
        began = time.monotonic()
        for number in [str(n) for n in ctx.retry or []][:MAX_RETRIES]:
            r = self.client.receipt(number)
            if r:
                events.append(self._map(r))
        events = [e for e in events if e is not None]
        shared_from = None
        for _ in range(30):
            if start == origin and cur.get('updated_at_min'):
                start = max(floor, origin - min(OVERLAP, window / 2))
            if start >= now:
                break
            end = min(now, start + window)
            try:
                receipts = self.client.receipts(_fmt(start), _fmt(end))
            except _WindowTooLarge:
                if window <= dt.timedelta(minutes=5):
                    raise SourceTemporaryError('too many receipts in a 5-minute window')
                window = window / 4
                if start < origin:
                    start = origin
                continue
            except SourceHistoryLimit:
                step = next((now - s for s in HISTORY_STEPS if now - s > start), None)
                if step is None:
                    raise
                start = shared_from = step
                continue
            except SourceTemporaryError:
                if start <= origin:
                    raise
                break
            for r in sorted(receipts, key=lambda x: (x.get('updated_at') or '', x.get('receipt_number') or '')):
                ev = self._map(r)
                if ev is not None:
                    events.append(ev)
            start = end
            if len(receipts) <= PAGE_LIMIT:
                window = min(MAX_WINDOW, window * 2)
            if self.single_window or len(events) >= MAX_EVENTS:
                break
            if self.budget_seconds is not None and time.monotonic() - began >= self.budget_seconds:
                break
        self.has_more = start < now
        reached = {'updated_at_min': _fmt(start), 'window_seconds': int(window.total_seconds())}
        if shared_from:
            reached['history_from'] = _fmt(shared_from)
        return events, reached
