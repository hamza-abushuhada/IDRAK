from __future__ import annotations

import hashlib
import re

from . import model

TOLERANCE_MINUTES = 30

POLICY_KEY = 'shares_orders'
CROSS_REF_KEY = 'order_ref_field'

STRONG_CROSS_REF = 'cross_reference'
STRONG_EXACT = 'exact_match'
def enabled(config: dict | None) -> bool:
    return bool((config or {}).get(POLICY_KEY) is True)


def _digits(value) -> str:
    out = re.sub(r'\D', '', str(value or ''))
    return out[-9:] if len(out) > 9 else out


def _contact(sale: 'model.Sale') -> str:
    email = str(getattr(sale, 'customer_email', '') or '').strip().lower()
    if email:
        return 'e:' + email
    phone = _digits(getattr(sale, 'customer_phone', ''))
    return 'p:' + phone if phone else ''


def _items(sale: 'model.Sale') -> str:
    parts = []
    for line in sale.lines:
        key = (getattr(line.product, 'sku', None) or getattr(line.product, 'barcode', None) or '')
        key = str(key).strip().lower()
        if not key:
            return ''
        parts.append(f'{key}x{model.q3(line.quantity)}')
    return '|'.join(sorted(parts)) if parts else ''


def _bucket(sale: 'model.Sale', offset: int = 0) -> str:
    when = model._to_utc(sale.occurred_at)
    stamp = int(when.timestamp()) // (TOLERANCE_MINUTES * 60)
    return str(stamp + offset)


CROSS_REF_FIELDS = ('invoice_number', 'customer_external_id')


def cross_reference(sale: 'model.Sale', config: dict | None) -> str:
    field = str((config or {}).get(CROSS_REF_KEY) or '').strip()
    if field not in CROSS_REF_FIELDS:
        return ''
    text = str(getattr(sale, field, '') or '').strip().lower()
    return text if len(text) >= 2 else ''


def _hash(kind: str, *parts: str) -> str:
    body = '\x1f'.join(parts)
    return f'{kind}:' + hashlib.sha256(body.encode('utf-8')).hexdigest()[:40]


def fingerprints(sale: 'model.Sale', config: dict | None = None) -> list[tuple[str, str, dict]]:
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
