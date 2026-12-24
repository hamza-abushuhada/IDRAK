"""النموذج الداخلي الموحّد لأحداث نقاط البيع + أدوات التطبيع.

منطق نقيّ بالكامل: المكتبة القياسية فقط (dataclasses / decimal / datetime /
hashlib / json). لا يستورد أيّ وحدة من التطبيق ولا asyncpg، فيبقى قابلاً
للاستيراد والاختبار بـ `python -I` وحده.

الأرقام المالية تُمثَّل بـ Decimal وتُقرّب إلى 3 منازل (فلس JOD). الأوقات
تُطبَّع إلى UTC داخليّاً؛ عرض التاريخ المحلّي (توقيت عمّان) يتمّ عبر
amman_date في قاعدة البيانات تماماً كبقية النظام.
"""

from __future__ import annotations

import datetime as dt
import hashlib
import json
from dataclasses import dataclass, field
from decimal import Decimal, ROUND_HALF_UP, InvalidOperation

AMMAN = dt.timezone(dt.timedelta(hours=3))

# أنواع الأحداث التي يفهمها خطّ المزامنة.
EVENT_SALE = "sale"            # فاتورة جديدة أو محدَّثة (مكتملة)
EVENT_SALE_VOID = "sale_void"  # إلغاء فاتورة سابقة
EVENT_REFUND = "refund"        # مرتجع (كلّي/جزئي) يُسجَّل كفاتورة بحالة returned
EVENT_PRODUCT = "product"      # تحديث صنف (سعر/تكلفة/اسم)
EVENT_INVENTORY = "inventory"  # حركة مخزون

EVENT_TYPES = frozenset({EVENT_SALE, EVENT_SALE_VOID, EVENT_REFUND, EVENT_PRODUCT, EVENT_INVENTORY})

# Additive only. "check" and "other" exist because Loyverse states CHECK and
# merchant-defined OTHER payment types, which are neither cash nor card; "mixed"
# is a receipt settled by two different methods, and "unspecified" a receipt that
# states no payment at all. None of these is guessed: each is what the source said.
VALID_PAYMENTS = frozenset({"cash", "card", "cliq", "wallet", "online",
                            "check", "other", "mixed", "unspecified"})


class InvalidEvent(ValueError):
    """حدث مصدر غير صالح. يُلتقط في خطّ المزامنة ويُسجَّل كخطأ قابل لإعادة
    المحاولة بدل أن يُسقِط الدفعة كاملةً."""


def q3(value) -> Decimal:
    """تقريب إلى 3 منازل (دقّة الدينار/الفلس)."""
    try:
        return Decimal(str(value)).quantize(Decimal("0.001"), rounding=ROUND_HALF_UP)
    except (InvalidOperation, TypeError, ValueError) as exc:
        raise InvalidEvent(f"bad monetary value: {value!r}") from exc


def _to_utc(value) -> dt.datetime:
    """يقبل datetime أو ISO string، ويُرجِع datetime واعياً بالمنطقة بتوقيت UTC.
    القيمة بلا منطقة تُفترَض بتوقيت عمّان (مصدر محلّي)."""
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
    """إشارة إلى صنف كما يعرفه المصدر، دون افتراض معرّف إدراك.
    المعرّف الخارجي للصنف مستقلّ عن معرّف الفاتورة أو حركة المخزون."""
    name: str
    sku: str | None = None
    barcode: str | None = None
    name_ar: str | None = None
    category: str | None = None
    external_id: str | None = None
    # The other categories a source files it under.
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
    # False when the source does not state a cost at all (a WooCommerce
    # shop whose cost setting is off). It is not a cost of zero: a zero cost would report the whole sale
    # as margin. Default True, so every source that does state one — Loyverse,
    # the Lab, the file import — behaves exactly as before, and it is deliberately
    # left out of canonical() so no content fingerprint changes.
    cost_known: bool = True

    def line_total(self) -> Decimal:
        return q3(self.quantity * self.unit_price - self.discount)

    def canonical(self) -> dict:
        return {"product": self.product.canonical(), "quantity": str(q3(self.quantity)),
                "unit_price": str(q3(self.unit_price)), "unit_cost": str(q3(self.unit_cost)),
                "discount": str(q3(self.discount)), "line_total": str(self.line_total())}


def _payment_canonical(p: dict) -> dict:
    """One tender, stable for hashing: amounts as fixed strings, times as ISO UTC."""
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
    status: str = "completed"  # completed | returned | void
    store_id: str | None = None
    customer_external_id: str | None = None
    customer_email: str | None = None
    # Every tender the source reported, in order, rounding included. The sale keeps
    # one payment_method; this keeps the parts, so a split payment loses nothing.
    payments: list = field(default_factory=list)
    # Money the document moves outside its lines. A refund a source states as an
    # amount only lands here: it is real money and belongs in revenue, but it
    # names no product, so it must allocate nothing, move no stock and claim no
    # cost. Spreading it over the order's lines by guesswork would invent
    # quantities and profit the merchant never reported. Left out of canonical()
    # while it is zero, so every fingerprint written before this field existed
    # hashes exactly as it did.
    adjustment: Decimal = Decimal("0")
    # What the shopper also paid that is not the goods: delivery, and any fee the
    # source lists on its own (gift wrap, a service charge), each before tax, with
    # the tax on them beside it. They are money the shop took, so they are kept
    # and shown, but they are not sales of products, so total() — the figure every
    # product, margin and net-sales report is built on — leaves them out.
    shipping: Decimal = Decimal("0")
    fees: Decimal = Decimal("0")
    charges_tax: Decimal = Decimal("0")

    def charges(self) -> Decimal:
        return q3(self.shipping + self.fees + self.charges_tax)

    def subtotal(self) -> Decimal:
        return q3(sum((l.line_total() for l in self.lines), Decimal("0")) + self.adjustment)

    def total(self) -> Decimal:
        return q3(self.subtotal() - self.discount + self.tax)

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
                # Only when the source reports tenders, so a source that reports
                # none hashes exactly as it did before this field existed.
                **({"payments": [_payment_canonical(p) for p in self.payments]} if self.payments else {}),
                **({"adjustment": str(q3(self.adjustment))} if self.adjustment else {}),
                # Likewise only when there are any, so an order without delivery or
                # fees keeps the fingerprint it already has.
                **({"charges": [str(q3(self.shipping)), str(q3(self.fees)), str(q3(self.charges_tax))]}
                   if self.shipping or self.fees or self.charges_tax else {}),
                "discount": str(q3(self.discount)), "tax": str(q3(self.tax)),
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
            # A document with neither lines nor an amount moves nothing and
            # says nothing; an amount on its own is a lawful order-level entry.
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
    absolute: bool = False  # True: delta هو الرصيد المطلق (set)، لا دلتا (add).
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
    """مظروف موحّد لحدث واحد من المصدر.

    version: طابع إصدار/تحديث من المصدر لمعالجة الأحداث خارج الترتيب — الحدث
    الأحدث يفوز. يُفضَّل ISO timestamp أو عدّاد تصاعدي كنص.
    """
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
        """بصمة مستقرّة لمحتوى الحدث. إعادة التسليم بنفس البصمة = تكرار
        يُتخطّى؛ بصمة مختلفة = تحديث فعلي."""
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
        """مفتاح الترتيب الزمني للأحداث خارج الترتيب."""
        if self.version:
            return self.version
        try:
            return _to_utc(self.occurred_at).isoformat()
        except InvalidEvent:
            return ""
