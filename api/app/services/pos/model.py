from __future__ import annotations

import datetime as dt
import hashlib
import json
from dataclasses import dataclass, field
from decimal import Decimal, ROUND_HALF_UP, InvalidOperation

AMMAN = dt.timezone(dt.timedelta(hours=3))

EVENT_SALE = "sale"
EVENT_SALE_VOID = "sale_void"
EVENT_REFUND = "refund"
EVENT_PRODUCT = "product"
EVENT_INVENTORY = "inventory"

EVENT_TYPES = frozenset({EVENT_SALE, EVENT_SALE_VOID, EVENT_REFUND, EVENT_PRODUCT, EVENT_INVENTORY})

VALID_PAYMENTS = frozenset({"cash", "card", "cliq", "wallet", "online",
                            "check", "other", "mixed", "unspecified"})


class InvalidEvent(ValueError):
    pass

def q3(value) -> Decimal:
    try:
        return Decimal(str(value)).quantize(Decimal("0.001"), rounding=ROUND_HALF_UP)
    except (InvalidOperation, TypeError, ValueError) as exc:
        raise InvalidEvent(f"bad monetary value: {value!r}") from exc


def _to_utc(value) -> dt.datetime:
    if isinstance(value, dt.datetime):
        d = value
    elif isinstance(value, str):
        try:
            d = dt.datetime.fromisoformat(value)
        except ValueError as exc:
            raise InvalidEvent(f"bad timestamp: {value!r}") from exc
    else:
        raise InvalidEvent(f"bad timestamp type: {type(value).__name__}")
    if d.tzinfo is None:
        d = d.replace(tzinfo=AMMAN)
    return d.astimezone(dt.timezone.utc)


@dataclass(frozen=True)
class ProductRef:
    name: str
    sku: str | None = None
    barcode: str | None = None
    name_ar: str | None = None
    category: str | None = None
    external_id: str | None = None
    also_in: tuple[str, ...] = ()

    def canonical(self) -> dict:
        return {"name": (self.name or "").strip(), "sku": (self.sku or "").strip() or None,
                **({"external_id": self.external_id} if self.external_id else {}),
                "barcode": (self.barcode or "").strip() or None,
                "name_ar": (self.name_ar or "").strip() or None,
                "category": (self.category or "").strip() or None,
                **({"also_in": list(self.also_in)} if self.also_in else {})}


@dataclass
class SaleLine:
    product: ProductRef
    quantity: Decimal
    unit_price: Decimal
    unit_cost: Decimal = Decimal("0")
    discount: Decimal = Decimal("0")
    cost_known: bool = True

    def line_total(self) -> Decimal:
        return q3(self.quantity * self.unit_price - self.discount)

    def canonical(self) -> dict:
        return {"product": self.product.canonical(), "quantity": str(q3(self.quantity)),
                "unit_price": str(q3(self.unit_price)), "unit_cost": str(q3(self.unit_cost)),
                "discount": str(q3(self.discount)), "line_total": str(self.line_total())}


def _payment_canonical(p: dict) -> dict:
    paid_at = p.get("paid_at")
    return {"source_type": p.get("source_type"), "source_type_id": p.get("source_type_id"),
            "source_name": p.get("source_name"), "method": p.get("method"),
            "amount": str(q3(p.get("amount") or 0)),
            "paid_at": _to_utc(paid_at).isoformat() if paid_at else None}


@dataclass
class Sale:
    external_id: str
    invoice_number: str
    occurred_at: dt.datetime
    lines: list[SaleLine]
    branch: str | None = None
    cashier: str | None = None
    customer_phone: str | None = None
    payment_method: str = "cash"
    discount: Decimal = Decimal("0")
    tax: Decimal = Decimal("0")
    status: str = "completed"
    store_id: str | None = None
    customer_external_id: str | None = None
    customer_email: str | None = None
    payments: list = field(default_factory=list)
    adjustment: Decimal = Decimal("0")
    shipping: Decimal = Decimal("0")
    fees: Decimal = Decimal("0")
    charges_tax: Decimal = Decimal("0")
    tax_included: bool = False

    def charges(self) -> Decimal:
        return q3(self.shipping + self.fees + self.charges_tax)

    def subtotal(self) -> Decimal:
        return q3(sum((l.line_total() for l in self.lines), Decimal("0")) + self.adjustment)

    def total(self) -> Decimal:
        return q3(self.subtotal() - self.discount + (0 if self.tax_included else self.tax))

    def canonical(self) -> dict:
        return {"external_id": self.external_id, "invoice_number": self.invoice_number,
                "occurred_at": _to_utc(self.occurred_at).isoformat(),
                "branch": (self.branch or "").strip() or None,
                **({"store_id": self.store_id} if self.store_id else {}),
                **({"customer_external_id": self.customer_external_id} if self.customer_external_id else {}),
                **({"customer_email": self.customer_email} if self.customer_email else {}),
                "cashier": (self.cashier or "").strip() or None,
                "customer_phone": (self.customer_phone or "").strip() or None,
                "payment_method": self.payment_method, "status": self.status,
                **({"payments": [_payment_canonical(p) for p in self.payments]} if self.payments else {}),
                **({"adjustment": str(q3(self.adjustment))} if self.adjustment else {}),
                **({"charges": [str(q3(self.shipping)), str(q3(self.fees)), str(q3(self.charges_tax))]}
                   if self.shipping or self.fees or self.charges_tax else {}),
                "discount": str(q3(self.discount)), "tax": str(q3(self.tax)),
                **({"tax_included": True} if self.tax_included else {}),
                "lines": [l.canonical() for l in self.lines]}

    def validate(self) -> None:
        if not self.external_id:
            raise InvalidEvent("sale has no external_id")
        if not self.invoice_number:
            raise InvalidEvent("sale has no invoice_number")
        if self.payment_method not in VALID_PAYMENTS:
            raise InvalidEvent(f"unknown payment method: {self.payment_method!r}")
        if self.status not in ("completed", "returned", "void"):
            raise InvalidEvent(f"bad sale status: {self.status!r}")
        if not self.lines and not (self.adjustment or self.shipping or self.fees or self.tax):
            raise InvalidEvent("sale has no line items")
        for l in self.lines:
            if l.quantity == 0:
                raise InvalidEvent("sale line has zero quantity")
            if not (l.product.external_id or l.product.name or l.product.barcode or l.product.sku):
                raise InvalidEvent("sale line has no product reference")


@dataclass
class ProductUpdate:
    external_id: str
    product: ProductRef
    cost: Decimal | None = None
    price: Decimal | None = None

    def canonical(self) -> dict:
        return {"external_id": self.external_id, "product": self.product.canonical(),
                "cost": None if self.cost is None else str(q3(self.cost)),
                "price": None if self.price is None else str(q3(self.price))}

    def validate(self) -> None:
        if not self.external_id:
            raise InvalidEvent("product update has no external_id")


@dataclass
class InventoryMovement:
    external_id: str
    product: ProductRef
    branch: str
    delta: Decimal
    occurred_at: dt.datetime
    reason: str = "pos_sync"
    absolute: bool = False
    store_id: str | None = None

    def canonical(self) -> dict:
        return {"external_id": self.external_id, "product": self.product.canonical(),
                "branch": (self.branch or "").strip(), "delta": str(q3(self.delta)),
                **({"store_id": self.store_id} if self.store_id else {}),
                "absolute": bool(self.absolute),
                "occurred_at": _to_utc(self.occurred_at).isoformat(), "reason": self.reason}

    def validate(self) -> None:
        if not self.external_id:
            raise InvalidEvent("inventory movement has no external_id")
        if not (self.store_id or self.branch):
            raise InvalidEvent("inventory movement has no branch")
        if not (self.product.external_id or self.product.name or self.product.barcode or self.product.sku):
            raise InvalidEvent("inventory movement has no product reference")


@dataclass
class Event:
    type: str
    external_id: str
    occurred_at: dt.datetime
    payload: Sale | ProductUpdate | InventoryMovement
    version: str = ""

    def entity(self) -> str:
        return {EVENT_SALE: "sales", EVENT_SALE_VOID: "sales", EVENT_REFUND: "sales",
                EVENT_PRODUCT: "products", EVENT_INVENTORY: "inventory_levels"}[self.type]

    def validate(self) -> None:
        if self.type not in EVENT_TYPES:
            raise InvalidEvent(f"unknown event type: {self.type!r}")
        if not self.external_id:
            raise InvalidEvent("event has no external_id")
        self.payload.validate()

    def content_hash(self, *, legacy_receipt: bool = False) -> str:
        payload = self.payload.canonical()
        if legacy_receipt and isinstance(self.payload, Sale):
            payload.pop("store_id", None)
            payload.pop("customer_external_id", None)
            for line in payload["lines"]:
                line["product"].pop("external_id", None)
                line["product"]["barcode"] = None
        body = {"type": self.type, "external_id": self.external_id, "payload": payload}
        blob = json.dumps(body, sort_keys=True, ensure_ascii=False, separators=(",", ":"))
        return hashlib.sha256(blob.encode("utf-8")).hexdigest()

    def version_key(self) -> str:
        if self.version:
            return self.version
        try:
            return _to_utc(self.occurred_at).isoformat()
        except InvalidEvent:
            return ""
