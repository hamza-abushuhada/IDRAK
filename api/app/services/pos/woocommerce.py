"""WooCommerce connector (orders -> IDRAK sales). Mapping is pure; HTTP is guarded.

Built from the official WooCommerce REST API v3 reference
(developer.woocommerce.com/docs/apis/rest-api/v3/orders, /order-refunds,
/refunds and the Authentication page):

- base `https://{store}/wp-json/wc/v3`, HTTP Basic with the consumer key as the
  user and the consumer secret as the password, over HTTPS only;
- GET /orders: `after`, `before`, `modified_after`, `modified_before`,
  `dates_are_gmt`, `status`, `page`, `per_page`, `order`, `orderby`
  (date | modified | id | include | title | slug) — page/per_page pagination,
  not a cursor, with the count in the `X-WP-Total` header;
- order statuses: pending, processing, on-hold, completed, cancelled, refunded,
  failed, trash;
- money on an order: `total` (grand total, tax included), `total_tax`,
  `discount_total`, `shipping_total`, `shipping_tax`, `cart_tax`, and the flag
  `prices_include_tax`; every amount is a decimal **string**;
- `line_items[]`: `subtotal` and `subtotal_tax` before discount, `total` and
  `total_tax` after discount, both excluding each other, plus `product_id`,
  `variation_id`, `sku`, `global_unique_id` (GTIN/UPC/EAN), `quantity`, `name`;
- `shipping_lines[]`, `fee_lines[]`, `coupon_lines[]`, `refunds[]` (id, reason,
  total only) and `tax_lines[]`;
- GET /orders/{id}/refunds: `amount`, `reason`, `date_created_gmt` and the
  refunded `line_items`, where quantities and totals are negative;
- times come in both site-local and GMT forms; only the `_gmt` fields are used.

Accounting decisions, each tested both ways:

- **Realised sales.** An order counts as a sale only when `date_paid_gmt` is set
  *and* its status is one of (processing, completed): money has actually been
  taken and the order is live. `pending`, `on-hold`, `failed`, `trash` and
  `checkout-draft` are not realised and are not imported — they are reported as
  such, never as errors and never as revenue. `cancelled` becomes `void`,
  `refunded` becomes `returned`. Which statuses count is a business decision the
  owner still has to confirm against a real store (T0.2); widening the set later
  is additive, because nothing ineligible was written in the meantime.
- **Tax.** `prices_include_tax` is honoured. When it is true the shopper's price
  is gross, so the line price carries the tax and the sale's tax field stays 0.
  When it is false the line price is net and the sale's tax is the sum of the
  line taxes. Either way the money the customer owed is identical; only where
  the tax sits differs, which is the WooCommerce analogue of Loyverse's
  INCLUDED / ADDED.
- **Discounts.** A line's discount is `subtotal - total` (in the same gross or
  net terms as the price), which is where WooCommerce puts a coupon. The order's
  `discount_total` is the sum of exactly those line discounts, so the sale-level
  discount stays 0 and no discount is deducted twice.
- **Shipping and fees** are not products. They stay out of `sale_items`, so
  product revenue and product margin are never inflated by postage, and they are
  still accounted for in the reconciliation below, so nothing is discarded
  unnoticed.
- **Reconciliation gate.** Lines + shipping + fees, each with its own tax, must
  equal `order.total` within a rounding tolerance. An order that does not add up
  is **not imported**: it is raised as ReconciliationError and reported for
  review, because a sale whose parts disagree with its own total is not a record
  worth keeping.
- **Cost.** WooCommerce core has no cost of goods. The mapping therefore states
  that the cost is unknown (`cost_known=False`) instead of writing a zero, which
  would report the whole sale as margin. What IDRAK should write in
  `sale_items.unit_cost` for such a sale is an open decision — see HANDOFF — and
  until it is taken these events are deliberately not wired into the writing
  pipeline.
- Identity: `external_id` = order id, `invoice_number` = order `number`,
  `account_ref` = the normalised store origin, so two stores never collide.
"""
from __future__ import annotations

import datetime as dt
from decimal import Decimal

import httpx

try:
    from . import adapter, model, net_guard
except ImportError:  # pragma: no cover
    import adapter, model, net_guard  # type: ignore

API_PATH = '/wp-json/wc/v3'
PROBE_PATH = '/wp-json/wc/v3'
PER_PAGE = 100                      # documented maximum for the orders collection
MAX_PAGES = 60
TOLERANCE = Decimal('0.011')        # rounding tolerance, as for Loyverse

# The documented order statuses. Nothing outside this set is accepted: an unknown
# status is a store we do not understand, not a sale to guess at.
STATUSES = ('pending', 'processing', 'on-hold', 'completed', 'cancelled',
            'refunded', 'failed', 'trash', 'checkout-draft')
# Realised: money taken and the order live. Confirmed against a real store in T0.2.
REALISED_STATUSES = ('processing', 'completed')
VOID_STATUSES = ('cancelled',)
RETURNED_STATUSES = ('refunded',)
NOT_REALISED_STATUSES = ('pending', 'on-hold', 'failed', 'trash', 'checkout-draft')

# Gateway ids WooCommerce itself ships, and only those. Everything else — every
# third-party gateway — is `other`: we cannot know from an id whether a card was
# used, and claiming one would be a guess. The gateway's own id and title are
# always kept in the payment breakdown, so nothing the store said is discarded.
CORE_GATEWAYS = {'cod': 'cash', 'cheque': 'check', 'bacs': 'other', 'paypal': 'online'}


class SourceAuthError(adapter.SourceAuthError):
    pass


class SourceTemporaryError(adapter.SourceTemporaryError):
    pass


class ReconciliationError(model.InvalidEvent):
    """The mapped total disagrees with the store's own total; not imported."""


class NotRealised(Exception):
    """The order is not a realised sale. Reported, never written, never an error."""

    def __init__(self, status: str, reason: str):
        super().__init__(reason)
        self.status, self.reason = status, reason


def _d(value) -> Decimal:
    """WooCommerce sends money as strings; an absent amount is zero, a malformed
    one is a bad event rather than a silent zero."""
    if value is None or value == '':
        return Decimal('0')
    return model.q3(value)


def _gmt(value) -> dt.datetime:
    """A documented `*_gmt` timestamp. WooCommerce writes them without a zone
    marker, so they are read as UTC, which is what the field name states."""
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


def payment_method_for(gateway_id) -> str:
    """A method only for a gateway WooCommerce itself ships; otherwise `other`."""
    if not isinstance(gateway_id, str) or not gateway_id.strip():
        return 'unspecified'
    return CORE_GATEWAYS.get(gateway_id.strip().lower(), 'other')


def payment_breakdown(order: dict) -> list[dict]:
    """The one tender an order records, kept whole (T2.3's table).

    WooCommerce states a single gateway per order — there is no split-payment
    structure in the REST order — so this is one row carrying the gateway's own
    id and title beside the method it maps to, and the moment payment was taken.
    """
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
    """What this order is to IDRAK: realised | void | returned | not_realised."""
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


def _line(li: dict, inclusive: bool) -> "model.SaleLine | None":
    """One order line. `inclusive` says whether the shopper's price carried tax."""
    qty = _d(li.get('quantity'))
    if qty == 0:
        return None
    subtotal = _d(li.get('subtotal')) + (_d(li.get('subtotal_tax')) if inclusive else Decimal('0'))
    total = _d(li.get('total')) + (_d(li.get('total_tax')) if inclusive else Decimal('0'))
    name = str(li.get('name') or '').strip() or li.get('sku') or 'Item'
    # A variation is its own sellable thing, exactly as a Loyverse variant is.
    external = li.get('variation_id') or li.get('product_id')
    gtin = li.get('global_unique_id')
    return model.SaleLine(
        product=model.ProductRef(name=name, sku=str(li.get('sku') or '').strip() or None,
                                 barcode=str(gtin).strip() if isinstance(gtin, str) and gtin.strip() else None,
                                 external_id=str(external) if external else None),
        quantity=abs(qty), unit_price=(subtotal / abs(qty)),
        # No cost of goods exists in WooCommerce core: stated, not invented.
        unit_cost=Decimal('0'), cost_known=False,
        discount=model.q3(subtotal - total))


def _extras(order: dict) -> Decimal:
    """Shipping and fees with their own tax: not products, still accounted for."""
    out = Decimal('0')
    for key in ('shipping_lines', 'fee_lines'):
        for row in order.get(key) or []:
            if isinstance(row, dict):
                out += _d(row.get('total')) + _d(row.get('total_tax'))
    return model.q3(out)


def map_order(order: dict, *, branch: str | None = None, store_id: str | None = None) -> "model.Event | None":
    """One WooCommerce order -> one model.Event, or None when it is not realised.

    Raises model.InvalidEvent (including ReconciliationError) for an order that
    cannot be trusted; those are reported for review rather than imported.
    """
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
    inclusive = bool(order.get('prices_include_tax'))
    when = _gmt(order.get('date_paid_gmt') or order.get('date_created_gmt'))
    version = str(order.get('date_modified_gmt') or order.get('date_created_gmt') or '')
    lines = [l for l in (_line(li, inclusive) for li in order.get('line_items') or []) if l is not None]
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
    tax = Decimal('0') if inclusive else model.q3(
        sum((_d(li.get('total_tax')) for li in order.get('line_items') or []), Decimal('0')))
    sale = model.Sale(external_id=str(oid), invoice_number=number, occurred_at=when, lines=lines,
                      branch=branch, store_id=store_id,
                      customer_external_id=(str(order['customer_id']) if order.get('customer_id') else None),
                      customer_email=str(((order.get('billing') or {}).get('email') or '')).strip() or None,
                      customer_phone=str(((order.get('billing') or {}).get('phone') or '')).strip() or None,
                      payment_method=payment_method_for(order.get('payment_method')),
                      discount=Decimal('0'), tax=tax,
                      status='returned' if state == 'returned' else 'completed',
                      payments=payment_breakdown(order))
    # The gate: what the store says the order came to, against what the parts add
    # up to. Shipping and fees are outside the sale but inside this sum, so an
    # order is never accepted by quietly dropping a charge.
    mapped = model.q3(sale.total() + _extras(order))
    stated = _d(order.get('total'))
    if abs(mapped - stated) > TOLERANCE:
        raise ReconciliationError(
            f'order {number}: parts come to {mapped} but the store states {stated}')
    return model.Event(type=model.EVENT_REFUND if state == 'returned' else model.EVENT_SALE,
                       external_id=str(oid), occurred_at=when, payload=sale, version=version)


def map_refund(refund: dict, order: dict, *, branch: str | None = None,
               store_id: str | None = None) -> "model.Event":
    """One refund against an order -> a `returned` sale of its own.

    WooCommerce reports refunded quantities and totals as negatives; they are
    taken at face value and the sale records what came back. A refund that names
    no line item cannot be attributed to products, so it is reported for review
    instead of being spread across the order's lines by guesswork.
    """
    if not isinstance(refund, dict) or not isinstance(order, dict):
        raise model.InvalidEvent('refund is not an object')
    rid, oid = refund.get('id'), order.get('id')
    if not isinstance(rid, int) or not isinstance(oid, int):
        raise model.InvalidEvent('refund has no id')
    inclusive = bool(order.get('prices_include_tax'))
    number = str(order.get('number') or oid).strip()
    lines = [l for l in (_line(li, inclusive) for li in refund.get('line_items') or []) if l is not None]
    if not lines:
        raise model.InvalidEvent(
            f'refund {rid} on order {number}: no line items, so it cannot be attributed to products')
    when = _gmt(refund.get('date_created_gmt'))
    tax = Decimal('0') if inclusive else model.q3(
        sum((_d(li.get('total_tax')) for li in refund.get('line_items') or []), Decimal('0')))
    sale = model.Sale(external_id=f'{oid}-r{rid}', invoice_number=f'{number}-R{rid}',
                      occurred_at=when, lines=lines, branch=branch, store_id=store_id,
                      payment_method=payment_method_for(order.get('payment_method')),
                      discount=Decimal('0'), tax=tax, status='returned')
    stated = refund.get('amount')
    if stated not in (None, ''):
        # The reference says `amount` wins over the line totals even when they
        # disagree, so a disagreement is exactly what must not be imported quietly.
        if abs(abs(sale.total()) - abs(_d(stated))) > TOLERANCE:
            raise ReconciliationError(
                f'refund {rid} on order {number}: lines come to {abs(sale.total())} '
                f'but the store states {abs(_d(stated))}')
    return model.Event(type=model.EVENT_REFUND, external_id=f'{oid}-r{rid}', occurred_at=when,
                       payload=sale, version=str(refund.get('date_created_gmt') or ''))


class UnimportableOrder(model.Event):
    """An order that could not be mapped. Carries the reason to pos_sync_errors
    instead of disappearing, exactly as UnimportableReceipt does for Loyverse."""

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


class Client:
    """WooCommerce REST client. Every connection goes through the SSRF guard.

    The key is sent as HTTP Basic over HTTPS, which is what the reference
    prescribes for HTTPS stores; it is never put in a query string, where it
    would end up in the store's access log. Redirects are never followed, so a
    store cannot bounce the credential to another origin, and the request origin
    is checked against the bound store on every call.
    """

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
            # Belt and braces: the credential leaves only for the bound store.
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
        """page/per_page pagination, as documented: stop on a short page, on the
        page count the store reports, or at the hard page ceiling."""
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
        """GET /wp-json/wc/v3 — confirms a WooCommerce store and reports its version."""
        data, _ = self.get(API_PATH)
        return data if isinstance(data, dict) else {}

    def settings_currency(self) -> str:
        """The store's currency, as the store itself reports it."""
        data, _ = self.get(f'{API_PATH}/settings/general/woocommerce_currency')
        value = (data or {}).get('value') if isinstance(data, dict) else None
        return str(value or '').strip().upper()

    def orders(self, *, modified_after: str | None = None, statuses=REALISED_STATUSES) -> list[dict]:
        params = {'orderby': 'modified', 'order': 'asc', 'dates_are_gmt': 'true',
                  'status': ','.join(statuses)}
        if modified_after:
            params['modified_after'] = modified_after
        return self._paged(f'{API_PATH}/orders', params)

    def order_refunds(self, order_id: int) -> list[dict]:
        return self._paged(f'{API_PATH}/orders/{int(order_id)}/refunds', {})


class WooCommerceAdapter(adapter.POSAdapter):
    """Store binding and mapping (T3.1, T3.2).

    Reading orders on a schedule, webhooks and the writing path are T3.3: this
    class deliberately stops at what has been decided. `fetch_changes` is not
    implemented here, and no sync job is enqueued for a WooCommerce connection,
    so nothing half-decided can reach `sales` — in particular the open question
    of what `sale_items.unit_cost` should hold for a source that keeps no cost.
    """

    provider_code = 'woocommerce'
    display_name = 'WooCommerce'
    implemented = True
    capabilities = adapter.Capabilities(initial_import=True, incremental=True, refunds=True,
                                        webhook=False, inventory=False)

    def __init__(self, origin: str, consumer_key: str, consumer_secret: str, config: dict | None = None,
                 transport=None, *, before_request=None):
        self.client = Client(origin, consumer_key, consumer_secret, transport=transport,
                             before_request=before_request)
        self.config = config or {}
        self.branch = self.config.get('branch_name')
        self.store_id = net_guard.normalise_origin(origin)['account_ref']
        self.has_more = False

    def probe(self) -> list:
        """Light test: the API index plus the most recent realised orders, mapped
        but not stored, so a merchant can see their own data before importing."""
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
        raise NotImplementedError('WooCommerce incremental sync is T3.3')
