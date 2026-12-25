"""What a cashier may read: sales, stock and customers, and no money but sales.

Each answer below is built from the fields a cashier is meant to have, never by
taking the others out. A field somebody adds later stays hidden until it is
listed here, instead of leaking until somebody notices.

The figures behind them are kept in one cache for the whole business, whoever
asked first (db.cached). So nothing here changes what it is given: every
function returns new objects and leaves the shared answer as it was.
"""

from __future__ import annotations

from ..auth import PERMISSIONS, ROLE_RANK

KPIS = ("revenue", "net_sales", "gross_sales", "returns_value", "tax", "shipping", "fees", "collected",
        "discounts", "tx", "voids", "returns", "customers", "units", "basket", "units_per_tx")
SALE = ("id", "invoice_number", "sold_at", "status", "payment_method", "branch", "cashier", "customer",
        "customer_phone", "buyer_tax_number", "subtotal", "discount", "discounts", "net", "tax", "charges_tax",
        "shipping", "fees", "total", "collected", "channel", "source", "source_name")
SALE_LINE = ("id", "product_id", "name", "name_ar", "quantity", "unit_price", "discount", "line_total")
PRODUCT_ROW = ("id", "sku", "barcode", "name", "name_ar", "brand", "size", "price", "tax_rate", "reorder_level",
               "is_perishable", "is_active", "category_id", "category", "category_ar", "stock", "stock_known",
               "sold30", "revenue30", "next_expiry", "dead")
PRODUCT = ("id", "sku", "barcode", "name", "name_ar", "brand", "unit", "size", "price", "tax_rate",
           "reorder_level", "is_perishable", "shelf_life_days", "is_active", "category", "category_ar",
           "window", "sold30", "revenue30")
CUSTOMER = ("id", "full_name", "full_name_ar", "phone", "email", "gender", "city", "area", "loyalty_card",
            "loyalty_points", "first_seen", "first_visit")
ORG = ("id", "name", "name_ar", "industry", "city", "country", "currency", "locale", "is_demo",
       "onboarding_completed", "branches", "data_range", "role")


def pick(row: dict, keys) -> dict:
    return {k: row[k] for k in keys if k in row}


def pick_all(rows, keys) -> list[dict]:
    return [pick(r, keys) for r in rows]


def dashboard(d: dict) -> dict:
    return {
        "range": dict(d["range"]),
        "kpis": pick(d["kpis"], KPIS),
        "deltas": pick(d["deltas"], KPIS),
        "series": pick_all(d["series"], ("d", "revenue", "tx")),
        "top_products": pick_all(d["top_products"], ("id", "name", "name_ar", "qty", "revenue")),
        "categories": pick_all(d["categories"], ("name", "name_ar", "revenue")),
        "heatmap": pick_all(d["heatmap"], ("dow", "h", "n")),
        "payments": pick_all(d["payments"], ("m", "n", "revenue")),
        "branches": pick_all(d["branches"], ("id", "name", "name_ar", "revenue", "gross_sales", "tx",
                                             "prev_revenue", "basket", "growth")),
        "goals": pick_all(d["goals"], ("branch_id", "name", "name_ar", "target", "actual", "pace")),
        "channels": pick_all(d["channels"], ("channel", "tx", "revenue")),
    }


def sale(s: dict) -> dict:
    return {**pick(s, SALE), "lines": pick_all(s["lines"], SALE_LINE),
            "payments": pick_all(s["payments"], ("method", "amount"))}


def product(p: dict) -> dict:
    return {**pick(p, PRODUCT),
            "stock": pick_all(p["stock"], ("branch", "branch_ar", "quantity")),
            "batches": pick_all(p["batches"], ("branch", "branch_ar", "quantity", "expiry_date")),
            "weekly": pick_all(p["weekly"], ("w", "q", "rev", "price"))}


def customer(c: dict) -> dict:
    return {**pick(c, CUSTOMER),
            "sales": pick_all(c["sales"], ("id", "invoice_number", "sold_at", "total", "branch", "branch_ar")),
            "favorites": pick_all(c["favorites"], ("name", "name_ar", "q", "rev")),
            "monthly": pick_all(c["monthly"], ("m", "rev", "n"))}


def org(o: dict) -> dict:
    """The rent, the opening cash and the plan belong to the owner's side of the business."""
    return pick(o, ORG)


# ── IDRAK AI ────────────────────────────────────────────────────────────────

# query_business_data is not here: it runs SQL written by the model, and the role
# that SQL runs under may read every cost there is.
AI_TOOLS = frozenset({"get_kpis", "find_records", "navigate_to", "highlight", "render_chart"})
AI_RECORDS = frozenset({"product", "customer", "branch"})
AI_CLOSED_COMMANDS = frozenset({"report", "leaks", "reorder", "forecast", "clean"})
SCREENS = frozenset({"/app", "/app/assistant", "/app/sales", "/app/products", "/app/products?tab=inventory",
                     "/app/customers", "/app/customers?tab=customers", "/app/customers?tab=insights"})
PRODUCT_FILTERS = frozenset({"filter=low_stock", "filter=dead", "filter=expiring"})

NOT_YOURS = {
    "en": "Your role is Cashier, so I can help with the dashboard, sales, products & stock, and customers. "
          "For anything else, ask the owner or a manager.",
    "ar": "دورك كاشير، فبقدر أساعدك بلوحة التحكم والمبيعات والأصناف والمخزون والزبائن. "
          "لأي إشي تاني اسأل المالك أو المدير.",
}
OFF_TOPIC = {
    "en": "I'm Idrak — I can only help with your business and the Idrak app. Try asking: *What sold the most this week?*",
    "ar": "أنا إدراك، مساعدك لشغل المحل والتطبيق بس 🙂 ما بقدر أساعد بهاد الموضوع. جرّب تسألني مثلاً: *شو أكثر صنف انباع هالأسبوع؟*",
}
HELP = {
    "en": "**Quick commands**\n\n| Command | What it does |\n|---|---|\n"
          "| `/goto screen` | Open a screen: dashboard, sales, products, stock, customers |\n| `/help` | This list |\n\n"
          "Or just ask: *What sold the most this week?*",
    "ar": "**أوامر سريعة**\n\n| الأمر | شو بيعمل |\n|---|---|\n"
          "| `/goto شاشة` | افتح شاشة: الرئيسية، المبيعات، الأصناف، المخزون، الزبائن |\n| `/help` | هالقائمة |\n\n"
          "وبتقدر تسألني بأي لهجة: *شو أكثر صنف انباع هالأسبوع؟*",
}

# Written into every answer IDRAK AI gives a cashier. Somebody who was a manager
# last month keeps their old chats, and those may hold any figure at all: as a
# cashier they get back only the chats whose every answer carries this.
MARK = {"type": "role", "role": "cashier"}
OWN_CHATS = """not exists (select 1 from chat_messages old where old.session_id=s.id and old.role='assistant'
               and not coalesce(old.events, '[]'::jsonb) @> '[{"type":"role","role":"cashier"}]'::jsonb)"""


def is_limited(role: str) -> bool:
    """A role nobody has heard of is limited too."""
    return ROLE_RANK.get(role, 0) < ROLE_RANK[PERMISSIONS["view_finance"]]


def may_open(path: str) -> bool:
    return path in SCREENS or path.startswith(("/app/products/", "/app/customers/"))
