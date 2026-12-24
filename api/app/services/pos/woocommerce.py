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
- **Tax.** Lines are kept before tax and the sale's tax is the sum of the line
  taxes, for every store. `prices_include_tax` only says how the shop displays
  its prices; WooCommerce states the amounts apart either way, so the same order
  is booked the same way whichever setting the merchant chose, and sales tax is
  never counted as the shop's own revenue.
- **Discounts.** A line's discount is `subtotal - total`, before tax, which is
  where WooCommerce puts a coupon. The order's
  `discount_total` is the sum of exactly those line discounts, so the sale-level
  discount stays 0 and no discount is deducted twice.
- **Shipping and fees** are not products. They stay out of `sale_items`, so
  product revenue and product margin are never inflated by postage, and they are
  kept on the sale as `shipping`, `fees` and `charges_tax`, so what the customer
  paid can always be shown in full.
- **Reconciliation gate.** Lines + shipping + fees, each with its own tax, must
  equal `order.total` within a rounding tolerance. An order that does not add up
  is **not imported**: it is raised as ReconciliationError and reported for
  review, because a sale whose parts disagree with its own total is not a record
  worth keeping.
- **Cost.** WooCommerce can keep a cost of goods, but the setting is off until
  the merchant turns it on (Settings > Advanced > Features). With it on, an order
  line and a refund line carry `cost_of_goods_sold.value`, the cost of the whole
  line, and a product carries `cost_of_goods_sold.total_value`. That is what is
  booked. A shop that states none, or a product left without one (reported as 0),
  has an unknown cost (`cost_known=False`), never a zero, which would report the
  whole sale as margin.
- Identity: `external_id` = order id, `invoice_number` = order `number`,
  `account_ref` = the normalised store origin, so two stores never collide.
"""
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

try:
    from . import adapter, identity, model, net_guard
except ImportError:  # pragma: no cover
    import adapter, identity, model, net_guard  # type: ignore

API_PATH = '/wp-json/wc/v3'
PROBE_PATH = '/wp-json/wc/v3'
PER_PAGE = 100                      # documented maximum for the orders collection
MAX_PAGES = 60
TOLERANCE = Decimal('0.011')        # rounding tolerance, as for Loyverse

# Incremental reading (T3.3). WooCommerce documents no rate limit, so a run is
# bounded by the window count and the page ceiling rather than by a budget; a
# store on shared hosting is better served by whole days than by many small calls.
OVERLAP = dt.timedelta(minutes=5)
INITIAL_WINDOW = dt.timedelta(days=7)
MAX_WINDOWS = 30
MAX_EVENTS = 1000                   # what one transaction should carry at most
FULL_READ_EVERY = dt.timedelta(hours=24)
# What a store is asked to notify IDRAK about. There is no refund topic: a refund
# is announced as order.updated. A variation is announced as a product.
WEBHOOK_TOPICS = ('order.created', 'order.updated', 'order.deleted', 'order.restored',
                  'product.created', 'product.updated', 'product.deleted', 'product.restored')
# A variation may say its stock is the parent's; then the parent's number is the
# authoritative one. Anything else unmanaged has no quantity at all (rule 14).
STOCK_PARENT = 'parent'

# The documented order statuses. Nothing outside this set is accepted: an unknown
# status is a store we do not understand, not a sale to guess at.
STATUSES = ('pending', 'processing', 'on-hold', 'completed', 'cancelled',
            'refunded', 'failed', 'trash', 'checkout-draft')
# Realised: money taken and the order live. Confirmed against a real store in T0.2.
REALISED_STATUSES = ('processing', 'completed')
VOID_STATUSES = ('cancelled',)
RETURNED_STATUSES = ('refunded',)
NOT_REALISED_STATUSES = ('pending', 'on-hold', 'failed', 'trash', 'checkout-draft')
# What an incremental pass asks for: a sale, and the two ways a sale stops being
# one. An order that was completed and is later cancelled or refunded shows that
# only as a status change, so leaving those out would freeze it as a live sale.
ELIGIBLE_STATUSES = REALISED_STATUSES + VOID_STATUSES + RETURNED_STATUSES
# And the ways an order stops being a sale without being cancelled: the shopkeeper
# puts it back on hold, or moves it to the trash. The store no longer counts it, so
# a pass asks for these too, and an order already in the books is taken out of the
# totals. One that was never a sale is still never imported.
WATCHED_STATUSES = ELIGIBLE_STATUSES + ('pending', 'on-hold', 'failed', 'trash')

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


def _fmt(when: dt.datetime) -> str:
    """ISO 8601 as WooCommerce wants it alongside dates_are_gmt: UTC, no offset."""
    return model._to_utc(when).replace(tzinfo=None).isoformat(timespec='seconds')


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
        # Money was taken and then given back. WooCommerce records the giving
        # back as refund objects of its own, which this adapter already reads,
        # so the order itself is the sale it always was: 'refunded' is a
        # statement about its refunds, not a different kind of order. Reading it
        # as a return document instead left a refund with no sale to return
        # against, and the platform's net-of-returns rule then subtracted an
        # amount it had never added. A partial refund already works this way —
        # such an order stays 'completed' with refunds attached — so this makes
        # a full refund the same shape as a partial one.
        return 'returned'
    if status in REALISED_STATUSES:
        return 'realised' if order.get('date_paid_gmt') else 'not_realised'
    return 'not_realised'


def _stated_cost(doc: dict, field: str) -> "Decimal | None":
    """The cost the shop keeps, or None. A product nobody costed is reported as 0."""
    cogs = doc.get('cost_of_goods_sold')
    value = cogs.get(field) if isinstance(cogs, dict) else None
    try:
        cost = abs(_d(value)) if value not in (None, '') else Decimal('0')
    except Exception:
        return None                        # an extension's own shape is not a cost
    return cost if cost > 0 else None


def _line(li: dict, *, as_return: bool = False) -> "model.SaleLine | None":
    """One order line, before tax, whichever way the store displays its prices.

    WooCommerce states every line amount without tax and the tax beside it, for
    tax-inclusive and tax-exclusive stores alike. Both are kept apart here too.
    Folding the tax back into the price of a tax-inclusive store made its VAT
    look like the shop's own revenue: order 44 in production, JD 21.552 of goods
    and JD 3.448 of tax, was booked as JD 25.000 of sales and no tax at all.

    `as_return` is for a refund's lines, which WooCommerce states as negatives.
    A return document in this platform carries POSITIVE amounts and is subtracted
    once, by status, wherever money is totalled — exactly as Loyverse's REFUND
    receipts are normalised with abs(). Storing the store's negatives verbatim
    was negated a second time by that rule, so a refund ADDED its own value to
    revenue: production held a JD 12.500 refund counting as +12.500.
    """
    qty = _d(li.get('quantity'))
    if qty == 0:
        return None
    subtotal, total = _d(li.get('subtotal')), _d(li.get('total'))
    if as_return:
        subtotal, total = abs(subtotal), abs(total)
    name = str(li.get('name') or '').strip() or li.get('sku') or 'Item'
    # A variation is its own sellable thing, exactly as a Loyverse variant is.
    external = li.get('variation_id') or li.get('product_id')
    gtin = li.get('global_unique_id')
    cost = _stated_cost(li, 'value')
    return model.SaleLine(
        product=model.ProductRef(name=name, sku=str(li.get('sku') or '').strip() or None,
                                 barcode=str(gtin).strip() if isinstance(gtin, str) and gtin.strip() else None,
                                 # A product deleted from the store leaves its sales behind
                                 # with no id. Its name is all that is left to know it by, so
                                 # an owner can say once what it was.
                                 external_id=(str(external) if external else
                                              'name:' + ' '.join(name.lower().split())[:100])),
        quantity=abs(qty), unit_price=(subtotal / abs(qty)),
        # Stated by the shop, or unknown: never invented.
        unit_cost=cost / abs(qty) if cost else Decimal('0'), cost_known=cost is not None,
        discount=model.q3(subtotal - total))


def _charges(doc: dict, *, as_return: bool = False) -> dict:
    """Delivery and fees, and the tax on them: not products, still money taken.

    A refund states them as negatives, like its lines, and is normalised the same
    way. The sign is flipped rather than dropped, because a fee may itself be
    negative (a store-side discount) and must stay on its own side.
    """
    sign = Decimal('-1') if as_return else Decimal('1')
    out = {'shipping': Decimal('0'), 'fees': Decimal('0'), 'charges_tax': Decimal('0')}
    for key, field in (('shipping_lines', 'shipping'), ('fee_lines', 'fees')):
        for row in doc.get(key) or []:
            if isinstance(row, dict):
                out[field] += sign * _d(row.get('total'))
                out['charges_tax'] += sign * _d(row.get('total_tax'))
    return {k: model.q3(v) for k, v in out.items()}


def _line_tax(doc: dict) -> Decimal:
    """The tax the store states on the document's product lines, as a positive."""
    return model.q3(sum((abs(_d(li.get('total_tax'))) for li in doc.get('line_items') or []
                         if isinstance(li, dict)), Decimal('0')))


def _tolerance(doc: dict) -> Decimal:
    """Rounding allowance. The store rounds each line and each tax on its own and
    the total once, so the gap that rounding alone can open grows with the lines."""
    return max(TOLERANCE, Decimal('0.005') * len(doc.get('line_items') or []))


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
    # 'returned' here means fully refunded. The sale is the sale; the refunds
    # are read separately and subtract themselves.
    booked = 'completed'
    sale = model.Sale(external_id=str(oid), invoice_number=number, occurred_at=when, lines=lines,
                      branch=branch, store_id=store_id,
                      customer_external_id=(str(order['customer_id']) if order.get('customer_id') else None),
                      customer_email=str(((order.get('billing') or {}).get('email') or '')).strip() or None,
                      customer_phone=str(((order.get('billing') or {}).get('phone') or '')).strip() or None,
                      payment_method=payment_method_for(order.get('payment_method')),
                      discount=Decimal('0'), tax=_line_tax(order), status=booked,
                      payments=payment_breakdown(order), **_charges(order))
    # The gate: what the store says the order came to, against what the parts add
    # up to. Shipping and fees are outside the sale but inside this sum, so an
    # order is never accepted by quietly dropping a charge.
    mapped = model.q3(sale.total() + sale.charges())
    stated = _d(order.get('total'))
    if abs(mapped - stated) > _tolerance(order):
        raise ReconciliationError(
            f'order {number}: parts come to {mapped} but the store states {stated}')
    return model.Event(type=model.EVENT_SALE, external_id=str(oid),
                       occurred_at=when, payload=sale, version=version)


def map_refund(refund: dict, order: dict, *, branch: str | None = None,
               store_id: str | None = None) -> "model.Event":
    """One refund against an order -> a `returned` document of its own.

    WooCommerce reports refunded quantities and totals as negatives. They are
    normalised to positives here, because a return document in this platform
    carries what came back as a positive amount and is subtracted once, by
    status, wherever money is totalled.

    A refund that names no line item is still money the merchant gave back. It
    is recorded as an order-level adjustment: the amount the store states, at
    the store's own timestamp, against the order it belongs to, carrying no
    product, no quantity, no stock movement and no cost — because the store
    reported none of those and inventing them would put quantities and profit
    into the books that the merchant never saw. Such a refund used to be refused
    and sent to review, which left its value out of every total until a person
    resolved it by hand; production held two of them, JD 4.500 and JD 5.220.
    """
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
    # The store's own words for how much came back. `amount` is the documented
    # figure and wins; `total` is the same sum signed negative.
    stated = refund.get('amount')
    returned = abs(_d(stated)) if stated not in (None, '') else abs(_d(refund.get('total')))
    # A refund's tax is whatever tax the store itself put on the refund. An
    # amount-only refund carries none, and WooCommerce's own reports show that
    # same asymmetry against the order's tax: mirroring the store is the point.
    tax = _line_tax(refund)
    # A line refunded by amount but not by quantity: the money came back, the
    # goods did not, so it is an adjustment and moves no stock.
    by_amount = model.q3(sum((abs(_d(li.get('total'))) for li in rows if _d(li.get('quantity')) == 0),
                             Decimal('0')))
    if not lines and not by_amount:
        by_amount = max(Decimal('0'), model.q3(returned - tax - sum(charges.values())))
    if not lines and returned <= 0:
        # Neither products nor an amount: nothing here can be put in the books.
        raise NoRefundLines(
            f'refund {rid} on order {number}: no line items and no amount')
    sale = model.Sale(external_id=f'{oid}-r{rid}', invoice_number=f'{number}-R{rid}',
                      occurred_at=when, lines=lines, branch=branch, store_id=store_id,
                      payment_method=payment_method_for(order.get('payment_method')),
                      discount=Decimal('0'), tax=tax, adjustment=by_amount,
                      status='returned', **charges)
    if stated not in (None, ''):
        # The reference says `amount` wins over the line totals even when they
        # disagree, so a disagreement is exactly what must not be imported quietly.
        mapped = model.q3(sale.total() + sale.charges())
        if abs(mapped - returned) > _tolerance(refund):
            raise ReconciliationError(
                f'refund {rid} on order {number}: parts come to {mapped} '
                f'but the store states {returned}')
    return model.Event(type=model.EVENT_REFUND, external_id=f'{oid}-r{rid}', occurred_at=when,
                       payload=sale, version=str(refund.get('date_created_gmt') or ''))


# --------------------------------------------------------------------------
# Catalogue and stock (T3.4).
# --------------------------------------------------------------------------
def _variation_name(parent: dict, variation: dict) -> str:
    """"Shirt — Blue, Large". The attributes are what distinguishes a variation;
    WooCommerce gives a variation no name of its own."""
    base = str(parent.get('name') or '').strip()
    bits = [str(a.get('option') or '').strip() for a in (variation.get('attributes') or [])
            if isinstance(a, dict) and str(a.get('option') or '').strip()]
    return f"{base} — {', '.join(bits)}" if base and bits else (base or f"#{variation.get('id')}")


def product_event(row: dict, *, parent: dict | None = None) -> 'model.Event | None':
    """One product, or one variation of one, -> EVENT_PRODUCT.

    A variation is a sellable thing in its own right, and an order line names it
    by `variation_id`, so the catalogue is keyed the same way T3.2 keys a line:
    the variation's id where there is one, the product's id otherwise. A variable
    parent is not itself sellable and is skipped; its variations carry the SKUs.

    The cost is the one the shop keeps, where it keeps one. Otherwise it is left as
    None, and the pipeline does not touch `products.cost` at all. Either way a
    product matched to an Excel item or to another source keeps the cost its owner
    recorded: only the connection that created a product may edit it.
    """
    if not isinstance(row, dict):
        raise model.InvalidEvent('product is not an object')
    pid = row.get('id')
    if not isinstance(pid, int) or pid <= 0:
        raise model.InvalidEvent('product has no id')
    if parent is None and str(row.get('type') or '') == 'variable':
        return None            # the parent is a container; its variations follow
    if str(row.get('status') or 'publish') not in ('publish', 'private'):
        return None            # a draft or pending product is not in the catalogue yet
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
    """The authoritative quantity, or None when the store does not keep one.

    `manage_stock` is the whole question. False means WooCommerce tracks no
    number for this product: `stock_status` is then a status — in stock, out of
    stock, on backorder — and reading "outofstock" as a balance of zero would
    invent a count the store never kept. A variation may answer `"parent"`, in
    which case the parent's number is the authoritative one, and only if the
    parent manages stock at all.
    """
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
        return None            # managed but no number given: unknown, not zero
    return Decimal(str(qty))


def stock_event(row: dict, *, parent: dict | None = None, branch: str | None = None,
                store_id: str | None = None, checked_at: dt.datetime | None = None) -> 'model.Event | None':
    """One managed product or variation -> one absolute EVENT_INVENTORY.

    WooCommerce exposes a balance, not a movement feed, so this sets the level
    rather than adding to it, and the external id is the (store, product) pair:
    replaying the same balance is a duplicate, a changed balance is an update,
    and neither is ever a second stock adjustment.
    """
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
    """X-WC-Webhook-Signature: a base64 HMAC-SHA256 of the raw body, as delivered.

    The body must be the bytes WooCommerce sent, before any JSON round-trip, or
    the digest will not match. Compared in constant time; an empty secret or a
    malformed header is a failure, never a pass.
    """
    if not secret or not signature:
        return False
    try:
        sent = base64.b64decode(str(signature).strip(), validate=True)
    except (binascii.Error, ValueError):
        return False
    mac = hmac.new(secret.encode('utf-8'), body, hashlib.sha256).digest()
    return hmac.compare_digest(mac, sent)


class NoRefundLines(model.InvalidEvent):
    """A refund the source gave as an amount only. Still an InvalidEvent, so every
    existing caller keeps refusing it; named so the adapter can route it to review."""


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


class UnattributableRefund(model.Event):
    """A refund the source recorded as a sum, with no lines behind it.

    WooCommerce lets a shopkeeper refund an amount without saying which items it
    covers, and that is the ordinary gesture in wp-admin. Such a refund cannot be
    attributed to products, and inventing an allocation is exactly what must not
    happen — so it is still refused. What changes here is that it is refused
    *visibly*: a conflict the owner can read and act on in the review screen,
    carried under the refund's own id, instead of a line in a log nobody sees.
    """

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
    """An order that is not, or is no longer, a sale. It only means something for
    an order IDRAK already holds; the pipeline drops the rest."""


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

    def identity(self) -> dict:
        """Who this store is, whatever address it is reached at today.

        WooCommerce gives each installation an id of its own and keeps it when the
        site moves to another domain; `home_url` is the address the store believes
        it has. Read through the documented system status report, asking for these
        two fields alone. A store too old to have one, or a key not allowed to read
        it, answers with nothing, and the caller falls back to the address.
        """
        data, _ = self.get(f'{API_PATH}/system_status',
                           {'_fields': 'environment.store_id,environment.home_url'})
        env = (data or {}).get('environment') if isinstance(data, dict) else None
        env = env if isinstance(env, dict) else {}
        uid = str(env.get('store_id') or '').strip().lower()
        return {'store_uuid': uid if 8 <= len(uid) <= 64 else None,
                'home_url': str(env.get('home_url') or '').strip().rstrip('/').lower() or None}

    def site_title(self) -> str:
        """The name the merchant gave the site, from WordPress's open index."""
        data, _ = self.get('/wp-json/', {'_fields': 'name'})
        name = (data or {}).get('name') if isinstance(data, dict) else None
        return ' '.join(html.unescape(str(name or '')).split())[:60]

    def orders_by_id(self, ids) -> list[dict]:
        # Every status by name: 'any' quietly leaves out the trash.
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
        """Orders modified inside a window, oldest change first, pages complete.

        `modified_after`/`modified_before` with `dates_are_gmt` is what the
        reference documents, and ordering by `modified` ascending is what makes a
        checkpoint meaningful: the last change read is the next window's floor.
        Void and returned statuses are asked for too, because an order that was
        completed and is then cancelled or refunded changes nothing in the store's
        order list except its status, and IDRAK has to see that change.
        """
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
        """A variable product's variations. They are not returned with the parent:
        the parent carries only their ids, so each variable product costs one more
        page — which is why the catalogue pass has its own job kind."""
        return self._paged(f'{API_PATH}/products/{int(product_id)}/variations',
                           {'orderby': 'id', 'order': 'asc'})


class WooCommerceAdapter(adapter.POSAdapter):
    """The WooCommerce connector: binding, import, incremental sync, webhooks.

    This docstring described a half-built class long after the class was
    finished — `fetch_changes` and `verify_webhook` are both implemented below,
    and WooCommerce connections do enqueue sync jobs. A stale description of
    what a connector cannot do is not harmless: it is read as the answer by
    anyone deciding whether the platform is ready, and it was.

    Cost and stock are partial, and coverage._woocommerce() tells the merchant so.
    WooCommerce keeps a cost only once the merchant turns that on; a line without
    one records its cost as unknown and never as zero. It reports a quantity only for
    products whose stock it manages, and a status for the rest.
    """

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
        # The identity the connection was made under, which outlives the address:
        # a store that moved to a new domain keeps its orders, balances and branch.
        self.store_id = store_id or net_guard.normalise_origin(origin)['account_ref']
        # How long one pass may spend reading before it hands its checkpoint back.
        # A year of a busy shop's orders does not fit one worker lease; without a
        # stop the pass timed out, kept nothing, and started again from the top.
        self.budget_seconds = budget_seconds
        # One window per claim when the worker holds a lease, so a long history
        # cannot outlive its fence: the checkpoint is committed and requeued.
        self.single_window = single_window
        self.has_more = False
        self._now = now or (lambda: dt.datetime.now(dt.timezone.utc))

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
        return []  # history is read through fetch_changes from the cursor set at connect time

    # ------------------------------------------------------------------
    # Incremental reading (T3.3).
    # ------------------------------------------------------------------
    def fetch_changes(self, ctx):
        """Orders changed since the checkpoint, in bounded windows, pages complete.

        The axis is the store's own `date_modified_gmt`, so an order edited long
        after it was placed is seen; the window is re-entered `OVERLAP` before the
        checkpoint, so a change written while the previous window was being read
        is not stepped over. A boundary order is therefore read twice and settled
        by content hash — a duplicate, never a second sale.

        `has_more` tells the worker to come straight back rather than wait for the
        schedule, which is how a first import of a long history walks forward
        without one enormous run.
        """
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
        # Orders that could not be filed earlier — usually because they named a
        # product IDRAK had not read yet — are asked for by number, since the
        # window has moved on and would never offer them again.
        # The orders a notification was about are asked for the same way.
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
                break          # keep what was read; the next pass resumes here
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
            # The sale and the stock it left behind arrive together, so a shop
            # never sees an order in IDRAK beside the balance from before it.
            events.extend(self._balances_of(sold))
        return events, {'updated_at_min': _fmt(start), 'window_seconds': int(window.total_seconds())}

    @staticmethod
    def _note_sold(order: dict, sold: dict) -> None:
        for li in order.get('line_items') or []:
            if isinstance(li, dict) and li.get('product_id'):
                sold[li['product_id']] = sold.get(li['product_id'], False) or bool(li.get('variation_id'))

    def _balances_of(self, sold: dict) -> list:
        """Current balances of the products just sold. A convenience on top of the
        stock pass, so a store that will not answer it does not lose the sales."""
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
        """One order -> its sale (or void/return) plus any refunds recorded against it.

        A refund is a separate record at the source and a separate sale here. The
        order carries only `{id, reason, total}` for each, so the refund itself is
        read from `/orders/{id}/refunds`, where the refunded lines are; without
        those lines a refund cannot be attributed to products, and guessing is
        exactly what must not happen.
        """
        out = []
        try:
            ev = map_order(order, branch=self.branch, store_id=self.store_id)
        except model.InvalidEvent as exc:
            # A reviewable sync error (pos_sync_errors), never a silent drop.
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
        """The order, and any refunds taken against it, as no longer counting."""
        gone = map_order({**order, 'status': 'cancelled'}, branch=self.branch, store_id=self.store_id)
        keys = [gone.external_id] + [f"{gone.external_id}-r{r['id']}" for r in order.get('refunds') or []
                                     if isinstance(r, dict) and r.get('id')]
        return [Withdrawn(type=gone.type, external_id=key, occurred_at=gone.occurred_at, version=gone.version,
                          payload=dataclasses.replace(gone.payload, external_id=key)) for key in keys]

    # ------------------------------------------------------------------
    # Catalogue and stock (T3.4). Separate cursor keys, so neither pass can
    # disturb the order checkpoint, and each pages completely.
    # ------------------------------------------------------------------
    def _catalogue_rows(self, since: str | None, named=()):
        """(row, parent) for everything sellable: simple products, and the
        variations of variable ones. The parent of a variable product is not
        sellable and is yielded only as a parent.

        `named` are the products a notification was about, read whatever their
        date says: editing a variation does not move the date of the product it
        belongs to, so asking only for what changed since then never saw it.
        """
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
        """Products and variations changed since this stream's cursor."""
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
        """(changed since, cursor patch): the whole shop once a day, changes between.

        Reading every product of a large shop on every cycle would cost its server
        hundreds of requests an hour. A change moves `date_modified_gmt` in all but
        a few cases, and the daily full read settles those.
        """
        since, full_at = cur.get(f'{stream}_updated_at_min'), cur.get(f'{stream}_full_at')
        now = self._now()
        if since and full_at and now - _gmt(full_at) < FULL_READ_EVERY:
            return _fmt(_gmt(since) - OVERLAP), {}
        return None, {f'{stream}_full_at': _fmt(now)}

    def fetch_inventory(self, ctx):
        """Balances for everything whose stock the store actually manages.

        A product with `manage_stock` false yields nothing at all: the store keeps
        no number for it, and writing one — zero least of all — would invent
        stock IDRAK was never told. A shop small enough to read in one page is
        read whole every time; a larger one is read whole once a day and by what
        changed in between, on top of the balances that travel with each order.
        """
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
        """Is this delivery from the store, about something IDRAK asked for?

        Refuses everything when no secret is held, so an open receiver cannot
        exist. Registering and receiving live in woocommerce_webhooks.
        """
        lower = {str(k).lower(): v for k, v in (headers or {}).items()}
        topic = str(lower.get('x-wc-webhook-topic') or '')
        if topic and topic not in WEBHOOK_TOPICS:
            return False
        return verify_signature(body or b'', secret or '', lower.get('x-wc-webhook-signature') or '')
