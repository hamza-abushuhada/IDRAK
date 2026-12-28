import re

from rapidfuzz import fuzz, process

from .arabic import match_key

FIELDS: dict[str, tuple[str, list[str]]] = {
    "invoice_number": ("id", ["invoice", "invoice no", "invoice number", "inv", "inv no", "receipt", "receipt no", "bill no", "رقم الفاتورة", "فاتورة", "الفاتورة", "رقم الايصال", "transaction id",
                                 "رقم الطلب", "رقم الطلبية", "رقم الاوردر", "order no", "order number", "order id"]),
    "date": ("date", ["date", "day", "sold at", "datetime", "sale date", "transaction date", "invoice date", "order date", "bill date",
                      "receipt date", "تاريخ", "التاريخ", "تاريخ البيع", "تاريخ الفاتورة", "تاريخ الطلب", "time", "الوقت"]),
    "sale_time": ("time", ["time of sale", "sale time", "time of day", "hour", "shift", "وقت البيع", "وقت العمليه", "الساعة",
                         "وقت الطلب", "order time"]),    "branch": ("branch", ["branch", "store", "shop", "location", "outlet", "store name", "shop name", "mall", "shopping mall",
                          "فرع", "الفرع", "المحل", "الموقع", "المتجر", "المعرض", "مول", "المول"]),
    "cashier": ("person", ["cashier", "employee", "staff", "user", "sales person", "received by", "served by", "كاشير", "الكاشير", "الموظف", "موظف", "البائع",
                          "الصيدلي", "صيدلي", "pharmacist", "waiter", "النادل", "الويتر"]),
    "product": ("product", ["product", "item", "item name", "product name", "description", "sku name", "اسم الصنف", "الصنف", "صنف", "المنتج", "اسم المنتج", "البند", "المادة",
                          "الوجبة", "اسم الوجبة", "meal", "meal name", "اسم الدواء", "الدواء", "دواء", "medicine", "drug", "drug name",
                          "الموديل", "اسم الموديل", "model", "model name", "article"]),
    "barcode": ("barcode", ["barcode", "ean", "upc", "باركود", "الباركود"]),
    "sku": ("id", ["sku", "item code", "code", "product code", "product id", "item id", "رمز الصنف", "كود الصنف", "رقم الصنف", "كود"]),
    "category": ("category", ["category", "department", "group", "item type", "product type", "item category", "الفئة", "التصنيف", "القسم"]),
    "quantity": ("quantity", ["qty", "quantity", "units", "count", "pcs", "الكمية", "كمية", "العدد", "عدد",
                              "العدد المصروف", "الكمية المصروفة", "الكمية المباعة", "dispensed"]),
    "unit_price": ("money", ["price", "unit price", "selling price", "sale price", "item price", "unit amount", "سعر الوحدة", "السعر", "سعر", "سعر البيع", "سعر الحبة",
                           "سعر الوجبة", "سعر القطعة", "سعر الجمهور", "retail price", "public price", "price per unit"]),
    "cost": ("money", ["cost", "unit cost", "purchase price", "التكلفة", "سعر الشراء", "الكلفة"]),
    "total": ("money", ["total", "amount", "line total", "net", "net amount", "value", "transaction amount", "grand total", "الإجمالي", "الاجمالي", "المجموع", "المبلغ", "القيمة"]),
    "discount": ("money", ["discount", "disc", "خصم", "الخصم"]),
    "profit": ("money", ["profit", "total profit", "gross profit", "net profit", "line profit", "margin", "profit margin",
                         "الربح", "ربح", "صافي الربح", "اجمالي الربح", "إجمالي الربح", "هامش الربح", "الهامش"]),
    "payment_method": ("payment", ["payment", "payment method", "pay method", "tender", "method", "transaction type", "payment type", "طريقة الدفع", "الدفع", "وسيلة الدفع"]),
    "customer_name": ("person", ["customer", "customer name", "client", "name", "full name", "الزبون", "اسم الزبون", "العميل", "اسم العميل", "الاسم",
                                 "المريض", "اسم المريض", "patient", "patient name"]),
    "phone": ("phone", ["phone", "mobile", "tel", "telephone", "whatsapp", "customer phone", "phone number", "موبايل", "رقم الموبايل", "هاتف", "الهاتف", "رقم الهاتف", "جوال", "واتس",
                        "هاتف الزبون", "رقم هاتف الزبون", "جوال الزبون", "موبايل الزبون", "هاتف العميل", "رقم هاتف العميل"]),
    "email": ("email", ["email", "e-mail", "mail", "البريد", "البريد الالكتروني", "ايميل", "الايميل", "الإيميل"]),
    "city": ("city", ["city", "town", "state", "province", "governorate", "المدينة", "مدينة", "المحافظة", "محافظة"]),
    "area": ("area", ["area", "district", "neighborhood", "neighbourhood", "region", "المنطقة", "منطقة", "الحي"]),
    "supplier": ("company", ["supplier", "vendor", "distributor", "المورد", "مورد", "الموزع", "اسم المورد", "supplier name", "vendor name"]),
    "carton_price": ("money", ["carton price", "case price", "سعر الكرتونة", "سعر الكرتونه"]),
    "pack_size": ("quantity", ["pack size", "units per case", "case qty", "عدد الحبات بالكرتونة", "عدد الحبات بالكرتونه", "عدد بالكرتونة"]),
    "stock": ("quantity", ["stock", "on hand", "inventory", "balance", "stock quantity", "quantity in stock", "quantity on hand",
                           "available quantity", "quantity available", "inventory quantity", "balance quantity", "كمية المخزون", "الكمية الموجودة", "الكمية الحالية", "المخزون", "الرصيد", "الكمية المتوفرة", "الكمية بالمخزون", "الكمية في المخزون"]),
    "minimum_stock": ("quantity", ["minimum stock", "min stock", "reorder level", "الحد الأدنى", "الحد الادنى", "حد الطلب"]),
    "expiry_date": ("date", ["expiry", "expiry date", "exp", "best before", "تاريخ الانتهاء", "الانتهاء", "تاريخ الصلاحية", "تاريخ انتهاء الصلاحية", "انتهاء الصلاحية"]),
    "updated_at": ("date", ["last updated", "updated", "update date", "تاريخ آخر تحديث", "تاريخ التحديث", "اخر تحديث"]),
    "notes": ("text", ["notes", "note", "comment", "comments", "remarks", "ملاحظات", "ملاحظة"]),
    "gender": ("gender", ["gender", "sex", "الجنس"]),
    "size": ("attr", ["size", "sizes", "المقاس", "مقاس", "القياس", "قياس", "الحجم", "حجم", "حجم الوجبة", "portion", "portion size"]),
    "color": ("attr", ["color", "colour", "لون", "اللون"]),
    "season": ("attr", ["season", "الموسم", "موسم"]),
    "batch_number": ("attr", ["batch", "batch no", "batch number", "lot", "lot no", "lot number", "رقم التشغيلة", "رقم التشغيله",
                              "التشغيلة", "التشغيله", "تشغيلة"]),
    "strength": ("attr", ["strength", "concentration", "dosage", "dose", "التركيز", "تركيز", "العيار", "الجرعة", "الجرعه"]),
    "order_type": ("attr", ["order type", "service type", "order channel", "sales channel", "نوع الطلب", "نوع الخدمة", "نوع الخدمه",
                            "قناة الطلب", "نوع البيع", "delivery type", "نوع التوصيل"]),
    "table_number": ("attr", ["table", "table no", "table number", "رقم الطاولة", "رقم الطاوله", "الطاولة", "الطاوله", "طاولة"]),
    "insurance": ("attr", ["insurance", "insurer", "insurance company", "شركة التأمين", "شركه التامين", "التأمين", "التامين", "جهة التأمين"]),
}
LINE_ATTRS = ("size", "color", "season", "batch_number", "strength", "expiry_date")
SALE_ATTRS = ("order_type", "table_number", "insurance")
LABELS = {
    "invoice_number": ("Invoice number", "رقم الفاتورة"), "date": ("Date", "التاريخ"), "sale_time": ("Time of sale", "وقت البيع"), "branch": ("Branch", "الفرع"),
    "cashier": ("Cashier", "الكاشير"), "product": ("Product", "الصنف"), "barcode": ("Barcode", "الباركود"), "sku": ("SKU", "رمز الصنف"),
    "category": ("Category", "الفئة"), "quantity": ("Quantity", "الكمية"), "unit_price": ("Unit price", "سعر الوحدة"),
    "cost": ("Cost", "التكلفة"), "total": ("Total", "الإجمالي"), "discount": ("Discount", "الخصم"), "profit": ("Profit", "الربح"),
    "payment_method": ("Payment method", "طريقة الدفع"), "customer_name": ("Customer name", "اسم الزبون"), "phone": ("Phone", "الهاتف"),
    "email": ("Email", "الإيميل"), "city": ("City", "المدينة"), "area": ("Area", "المنطقة"), "supplier": ("Supplier", "المورد"),
    "carton_price": ("Carton price", "سعر الكرتونة"), "pack_size": ("Pack size", "عدد الحبات"), "stock": ("Stock", "المخزون"), "minimum_stock": ("Minimum stock", "الحد الأدنى"),
    "expiry_date": ("Expiry date", "تاريخ الانتهاء"), "updated_at": ("Last updated", "آخر تحديث"), "notes": ("Notes", "ملاحظات"),
    "gender": ("Gender", "الجنس"),
    "size": ("Size", "المقاس"), "color": ("Colour", "اللون"), "season": ("Season", "الموسم"), "batch_number": ("Batch number", "رقم التشغيلة"),
    "strength": ("Strength / dose", "التركيز"), "order_type": ("Order type", "نوع الطلب"), "table_number": ("Table number", "رقم الطاولة"),
    "insurance": ("Insurance company", "شركة التأمين"),
}

REQUIRED = {
    "sales": ["date", "product", "quantity", "unit_price"],
    "customers": ["customer_name", "phone"],
    "products": ["product", "unit_price"],
    "supplier_prices": ["supplier", "product", "unit_price"],
    "purchases": ["product", "quantity", "unit_price"],
    "unknown": [],
}

ENTITY_LABELS = {
    "sales": ("Sales transactions", "حركات مبيعات"), "customers": ("Customer list", "قائمة زبائن"),
    "products": ("Product catalog", "قائمة أصناف"), "supplier_prices": ("Supplier price list", "قائمة أسعار مورد"),
    "purchases": ("Supplier purchases", "مشتريات من موردين"),
    "unknown": ("Generic table", "جدول عام"),
}

_SYN = [(match_key(s), f) for f, (_, syns) in FIELDS.items() for s in syns + [f.replace("_", " ")]]
_SYN_KEYS = [k for k, _ in _SYN]
_EXACT: dict[str, str] = {}
for _key, _field in _SYN:
    _EXACT.setdefault(_key, _field)


def header_key(header) -> str:
    return match_key(str(header or "").replace("_", " "))


_CHANGES_MEANING = {match_key(w) for w in (
    "profit", "margin", "ربح", "الربح", "هامش", "الهامش",
    "id", "code", "كود", "الكود", "رمز", "الرمز",
    "percent", "percentage", "pct", "%", "نسبه", "النسبه", "نسبة", "النسبة")}
_PERCENT = {match_key(w) for w in ("percent", "percentage", "pct", "%", "نسبه", "النسبه", "نسبة", "النسبة")}
_ID_WORDS = {match_key(w) for w in ("id", "code", "كود", "الكود", "رمز", "الرمز")}
_OTHER_THINGS = {match_key(w) for w in (
    "customer", "client", "member", "زبون", "الزبون", "عميل", "العميل", "supplier", "vendor", "مورد", "المورد",
    "branch", "store", "فرع", "الفرع", "employee", "cashier", "staff", "موظف", "الموظف", "كاشير",
    "postal", "zip", "بريدي", "البريدي", "invoice", "order", "فاتوره", "الفاتوره", "طلب", "الطلب")}


_LEFT_OUT = {match_key(w) for w in ("tax", "vat", "gst", "ضريبة", "الضريبة", "ضريبي", "الضريبي", "ضرائب", "الضرائب")}
_LEFT_OUT_WITH = {match_key(w) for w in (
    "sales", "sale", "amount", "value", "rate", "total", "sum", "number", "no", "id", "code", "jod", "jd", "of", "the",
    "مبيعات", "المبيعات", "قيمة", "القيمة", "مبلغ", "المبلغ", "نسبة", "النسبة", "إجمالي", "الإجمالي", "مجموع", "المجموع",
    "رقم", "الرقم", "مضافة", "المضافة", "دينار", "على", *_PERCENT)}


def left_out(header) -> bool:
    """A column Idrak doesn't use (sales tax). "Total including tax" is still the total."""
    words = {w for w in re.split(r"[\W\d]+", header_key(header)) if w}
    return bool(words & _LEFT_OUT) and words <= _LEFT_OUT | _LEFT_OUT_WITH


def _fits(words: set[str], syn_key: str, field: str) -> bool:
    syn = set(syn_key.split())
    extra = (words & _CHANGES_MEANING) - syn
    if field == "discount":
        extra -= _PERCENT
    if FIELDS[field][0] == "id":
        extra -= _ID_WORDS
    if extra:
        return False
    return not (syn <= _CHANGES_MEANING and (words & _OTHER_THINGS) - syn)


def guess_field(header: str) -> tuple[str | None, float]:
    k = header_key(header)
    if not k:
        return None, 0.0
    if k in _EXACT:
        return _EXACT[k], 1.0
    hits = process.extract(k, _SYN_KEYS, scorer=fuzz.token_set_ratio, limit=None, score_cutoff=86)
    words = set(k.split())
    hits = [h for h in hits if _fits(words, h[0], _SYN[h[2]][1])]
    if not hits:
        return None, 0.0
    top = max(score for _, score, _ in hits)
    _, score, idx = max((h for h in hits if h[1] == top), key=lambda h: (len(h[0]), -h[2]))
    return _SYN[idx][1], min(score, 99) / 100


_TIME_WORDS = {match_key(w) for w in ("time", "الوقت", "الساعة", "hour")}


def _is_time_header(header: str) -> bool:
    return bool(set(match_key(str(header or "").replace("_", " ")).split()) & _TIME_WORDS)


SHARED_CONF = 0.95


def auto_map(headers: list[str], rows: list[list] | None = None,
             shared: dict[str, str] | None = None) -> dict[str, dict]:
    names = _map_by_name(headers, shared)
    if rows is None:
        return names
    from .profile import refine_with_values
    return refine_with_values(headers, rows, names)


def _guess(header: str, shared: dict[str, str] | None) -> tuple[str | None, float, str | None, int]:
    if left_out(header):
        return None, 1.0, "left_out", 3
    f, conf = guess_field(header)
    if f and conf >= 1.0:
        return f, conf, "rules", 0
    if shared and (s := shared.get(header_key(header))) in FIELDS:
        return s, SHARED_CONF, "shared", 1
    return (f, conf, "rules", 2) if f else (None, 0.0, None, 3)


def _map_by_name(headers: list[str], shared: dict[str, str] | None = None) -> dict[str, dict]:
    guesses = {h: _guess(h, shared) for h in headers}
    order = sorted(range(len(headers)),
                   key=lambda i: (guesses[headers[i]][3], -guesses[headers[i]][1], _is_time_header(headers[i]), i))
    used: set[str] = set()
    chosen: dict[str, tuple[str | None, float, str | None]] = {}
    for i in order:
        h = headers[i]
        f, conf, source, _ = guesses[h]
        if f == "date" and "date" in used and "sale_time" not in used and _is_time_header(h):
            f = "sale_time"
        if f and f in used:
            f, conf = None, 0.0
        if f:
            used.add(f)
        chosen[h] = (f, conf, source if f or source == "left_out" else None)
    return {h: {"field": chosen[h][0], "confidence": round(chosen[h][1], 2), "source": chosen[h][2]} for h in headers}


_WASTE_PREFIXES = tuple(match_key(w) for w in ("هدر", "تالف", "waste", "spoil"))
_PURCHASE_PREFIXES = tuple(match_key(w) for w in ("مورد", "مشتريات", "supplier", "vendor", "purchas"))
_PURCHASE_WORDS = {match_key(w) for w in ("شراء", "الشراء", "purchase", "purchases")}


def _header_tokens(headers: list[str] | None) -> set[str]:
    return {t for h in headers or () for t in match_key(str(h or "").replace("_", " ")).split()}


def _starts_with_any(tokens: set[str], prefixes: tuple[str, ...]) -> bool:
    return any(t.startswith(p) for t in tokens for p in prefixes)


def _is_invoice_log(fields: set[str]) -> bool:
    return ({"product", "quantity"} <= fields and bool({"date", "invoice_number"} & fields)
            and bool({"unit_price", "carton_price", "cost", "total"} & fields))


def _looks_purchase(fields: set[str], tokens: set[str]) -> bool:
    return "supplier" in fields or _starts_with_any(tokens, _PURCHASE_PREFIXES) or bool(tokens & _PURCHASE_WORDS)


def detect_entity(fields: set[str], headers: list[str] | None = None) -> str:
    return _detect(fields, _header_tokens(headers))[0]


def _detect(fields: set[str], tokens: set[str], guards: bool = True) -> tuple[str, str | None]:
    if guards:
        if _starts_with_any(tokens, _WASTE_PREFIXES) and not ({"cashier", "customer_name", "payment_method"} & fields):
            return "unknown", "waste"
        if _looks_purchase(fields, tokens) and not ({"cashier", "customer_name", "stock", "minimum_stock"} & fields):
            if _is_invoice_log(fields):
                return "purchases", "purchase"
            if "product" in fields and ({"unit_price", "cost", "carton_price"} & fields):
                return "supplier_prices", "purchase"
            return "unknown", "purchase"
    return _detect_by_fields(fields), None


def _detect_by_fields(fields: set[str]) -> str:
    if {"product", "quantity"} <= fields and ({"date", "invoice_number"} & fields):
        return "sales"
    if ("product" not in fields and {"category", "quantity"} <= fields and {"date", "invoice_number"} <= fields
            and ({"unit_price", "total"} & fields)):
        return "sales"
    if "product" in fields and ({"stock", "minimum_stock"} & fields):
        return "products"
    if "supplier" in fields and ({"carton_price", "pack_size"} & fields):
        return "supplier_prices"
    if "supplier" in fields and "cost" in fields and "stock" not in fields:
        return "supplier_prices"
    if "product" in fields and ({"unit_price", "cost", "stock", "barcode"} & fields):
        return "products"
    if {"customer_name", "phone"} & fields:
        return "customers"
    return "unknown"


ENTITIES = tuple(REQUIRED)

STANDS_IN = {("sales", "unit_price"): ["total"], ("sales", "product"): ["category"], ("supplier_prices", "unit_price"): ["cost"],
              ("purchases", "unit_price"): ["carton_price", "cost", "total"]}
NEEDS = {e: [[f, *STANDS_IN.get((e, f), [])] for f in fs] for e, fs in REQUIRED.items()}

ENTITY_KEY = "__idrak_entity__"


def missing_for(entity: str, fields: set[str]) -> list[str]:
    return [item[0] for item in NEEDS.get(entity, []) if not set(item) & fields]


def _mapped(cols: dict[str, dict]) -> set[str]:
    return {m["field"] for m in cols.values() if m.get("field")}


def entity_check(headers: list[str], cols: dict[str, dict]) -> dict:
    fields = _mapped(cols)
    tokens = _header_tokens(headers)
    entity, guard = _detect(fields, tokens)
    reasons: list[dict] = []
    suggested: list[str] = []

    if guard:
        plain = _detect_by_fields(fields)
        if plain != entity:
            reasons.append({"code": f"{guard}_guard", "instead_of": plain})
    elif entity == "sales":
        signal = ("purchase" if _looks_purchase(fields, tokens)
                  else "waste" if _starts_with_any(tokens, _WASTE_PREFIXES) else None)
        if signal:
            reasons.append({"code": "mixed_signals", "signal": signal})
            suggested.append(("purchases" if _is_invoice_log(fields) else "supplier_prices") if signal == "purchase"
                             else "unknown")
    if entity != "unknown" and (missing := missing_for(entity, fields)):
        reasons.append({"code": "missing_required", "fields": missing})
    unsure = [h for h in headers if (m := cols.get(h) or {}).get("field")
              and (m.get("review") or m.get("source") == "ai")]
    if unsure:
        sure = _mapped({h: m for h, m in cols.items() if h not in unsure})
        without = _detect(sure, tokens)[0]
        if without != entity:
            reasons.append({"code": "unconfirmed_fields", "columns": unsure, "instead_of": without})
            suggested.append(without)
    if entity == "unknown" and not guard:
        reasons.append({"code": "unrecognized"})
    return {"detected": entity, "needs_confirmation": bool(reasons), "reasons": reasons,
            "suggested": [e for i, e in enumerate(suggested) if e != entity and e not in suggested[:i]]}


def field_signature(cols: dict[str, dict]) -> list[list[str]]:
    return sorted([h, m["field"]] for h, m in cols.items() if m.get("field"))


def remembered_entity(headers: list[str], mapping: dict, carried: dict) -> dict:
    check = entity_check(headers, {h: mapping.get(h) or {} for h in headers})
    if carried.get("entity") == check["detected"] or check["needs_confirmation"]:
        return carried
    return {"remembered": carried.get("entity"), "via": carried.get("via")}


def entity_state(headers: list[str], mapping: dict | None) -> dict:
    mapping = mapping or {}
    cols = {h: mapping.get(h) or {} for h in headers}
    state = entity_check(headers, cols)
    saved = mapping.get(ENTITY_KEY) or {}
    remembered = saved.get("remembered")
    if remembered in ENTITIES and remembered != state["detected"] and not saved.get("entity"):
        state["reasons"].append({"code": "remembered_differs", "remembered": remembered})
        state["needs_confirmation"] = True
        if remembered not in state["suggested"]:
            state["suggested"].append(remembered)
    ok = saved.get("entity") in ENTITIES and saved.get("fields") == field_signature(cols)
    state["confirmed"] = saved["entity"] if ok else None
    state["confirmed_via"] = saved.get("via") if ok else None
    state["entity"] = state["confirmed"] or state["detected"]
    state["blocked"] = state["needs_confirmation"] and not state["confirmed"]
    return state


def kind_of(field: str | None) -> str | None:
    return FIELDS[field][0] if field in FIELDS else None
