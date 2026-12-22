"""Cross-source sale identity (T4.1) — pure logic, no database, no network.

The problem this solves, and nothing wider: a web order fulfilled through the
shop's till reaches IDRAK twice, once as a WooCommerce order and once as a
Loyverse receipt. `pos_source_records` is unique per connection, so both are
imported, and the owner's revenue is double what they sold.

The rule that shapes every decision here is that **a wrong link hides a real
sale**, which is worse than two honest sales the owner can see and merge. So:

- Deduplication is **off** unless the owner has declared that the two systems
  share orders (`config.shares_orders`). Silence means "these are separate
  businesses to me", and nothing is matched.
- A fingerprint is built from **strong evidence only**. Either the owner has
  configured an explicit cross-reference — the web order number that the till
  receipt carries — or every one of: the same moment within a tolerance, the same
  total to the fils, the same customer contact, and the same multiset of SKUs and
  quantities. Anything less is not a fingerprint.
- A **near** match — the same total and moment but different items, or the same
  items at a different total — is never merged. It becomes a conflict for a human
  and both sales stand until they say otherwise.
- Names are never a matching key (rule 2). Two customers called Dana are two
  customers.
"""

from __future__ import annotations

import hashlib
import re

from . import model

# How far apart the same sale may be stamped by two systems. A till rings up the
# order some minutes after the website took it; beyond this they are not the
# same event, and widening it would start matching a morning's repeat orders.
TOLERANCE_MINUTES = 30

# What the owner must say before any of this runs.
POLICY_KEY = 'shares_orders'
# Where the till receipt carries the web order number, when the owner says it does.
CROSS_REF_KEY = 'order_ref_field'

STRONG_CROSS_REF = 'cross_reference'
STRONG_EXACT = 'exact_match'
NEAR_MATCH = 'near_match'


def enabled(config: dict | None) -> bool:
    """Is the owner telling us these systems share orders? Nothing else enables it."""
    return bool((config or {}).get(POLICY_KEY) is True)


def _digits(value) -> str:
    """A phone as digits only, so 07 9000 0000 and +9627 9000 0000 compare."""
    out = re.sub(r'\D', '', str(value or ''))
    return out[-9:] if len(out) > 9 else out


def _contact(sale: 'model.Sale') -> str:
    """The customer as the source identifies them — email, else phone, never name."""
    email = str(getattr(sale, 'customer_email', '') or '').strip().lower()
    if email:
        return 'e:' + email
    phone = _digits(getattr(sale, 'customer_phone', ''))
    return 'p:' + phone if phone else ''


def _items(sale: 'model.Sale') -> str:
    """The multiset of what was sold, by SKU or barcode — never by name.

    A line without either cannot take part: it would collapse two different
    products into one key and could hide a sale. One such line disqualifies the
    whole fingerprint, which is the safe direction to fail in.
    """
    parts = []
    for line in sale.lines:
        key = (getattr(line.product, 'sku', None) or getattr(line.product, 'barcode', None) or '')
        key = str(key).strip().lower()
        if not key:
            return ''
        parts.append(f'{key}x{model.q3(line.quantity)}')
    return '|'.join(sorted(parts)) if parts else ''


def _bucket(sale: 'model.Sale', offset: int = 0) -> str:
    """The sale's moment, rounded to the tolerance window.

    Two systems minutes apart must land in the same bucket, so each sale claims
    its own bucket and the one before: the pair meets in at least one of them
    whenever they are genuinely within the tolerance.
    """
    when = model._to_utc(sale.occurred_at)
    stamp = int(when.timestamp()) // (TOLERANCE_MINUTES * 60)
    return str(stamp + offset)


# Which field of the canonical sale carries the shared order number, when the
# owner says one does. Only fields that exist on every sale, so this can never
# read something a particular adapter happened to leave behind.
CROSS_REF_FIELDS = ('invoice_number', 'customer_external_id')


def cross_reference(sale: 'model.Sale', config: dict | None) -> str:
    """The order number both systems use, if the owner has configured where it is.

    Never guessed. The owner names the field — a till whose receipt number is the
    web order number, say — and only then is it an identity. Without that, the
    exact-match conjunction is the only path left.

    A shop whose receipts carry the web order in a free-text note is not covered:
    the canonical sale has no note, and plumbing one through every adapter is a
    change of its own, not something to improvise here.
    """
    field = str((config or {}).get(CROSS_REF_KEY) or '').strip()
    if field not in CROSS_REF_FIELDS:
        return ''
    text = str(getattr(sale, field, '') or '').strip().lower()
    return text if len(text) >= 2 else ''


def _hash(kind: str, *parts: str) -> str:
    body = '\x1f'.join(parts)
    return f'{kind}:' + hashlib.sha256(body.encode('utf-8')).hexdigest()[:40]


def fingerprints(sale: 'model.Sale', config: dict | None = None) -> list[tuple[str, str, dict]]:
    """(fingerprint, strength, evidence) for this sale, strongest first.

    An explicit cross-reference stands alone: the owner has told us the two
    systems name the same order, so that name is the identity. Otherwise the
    identity is the conjunction of time, money, contact and items — and if any
    one of them is missing there is no fingerprint at all, because three out of
    four is a guess.
    """
    out: list[tuple[str, str, dict]] = []
    ref = cross_reference(sale, config)
    if ref:
        out.append((_hash(STRONG_CROSS_REF, ref), STRONG_CROSS_REF, {'order_ref': ref}))
    total = str(model.q3(sale.total()))
    contact = _contact(sale)
    items = _items(sale)
    if contact and items:
        evidence = {'total': total, 'contact': contact[:2] + '…', 'lines': len(sale.lines),
                    'tolerance_minutes': TOLERANCE_MINUTES}
        for offset in (0, -1):
            out.append((_hash(STRONG_EXACT, total, contact, items, _bucket(sale, offset)),
                        STRONG_EXACT, evidence))
    return out


def near_fingerprint(sale: 'model.Sale') -> str:
    """A deliberately weaker key: the same money at the same moment.

    This is **never** used to merge anything. It is how a pair that looks related
    but is not provably the same sale is brought to a human's attention, which is
    the whole of what a near match may do.
    """
    return _hash(NEAR_MATCH, str(model.q3(sale.total())), _bucket(sale))


def near_fingerprints(sale: 'model.Sale') -> list[str]:
    total = str(model.q3(sale.total()))
    return [_hash(NEAR_MATCH, total, _bucket(sale, offset)) for offset in (0, -1)]
