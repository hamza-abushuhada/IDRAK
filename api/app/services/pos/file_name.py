"""What a file's own name says it holds."""
from ...cleaning.arabic import match_key

WORDS = {
    "purchases": ("purchas", "مشتريات", "شراء"),
    "supplier_prices": ("supplier", "vendor", "مورد"),
    "customers": ("customer", "client", "زبائن", "زباين", "عملاء"),
    "products": ("product", "stock", "inventory", "item", "اصناف", "منتجات", "مخزون"),
    "sales": ("sale", "مبيعات"),
}


def says(name: str) -> str | None:
    said = match_key(name.replace("_", " ").replace("-", " "))
    kinds = [kind for kind, words in WORDS.items() if any(match_key(w) in said for w in words)]
    return kinds[0] if len(kinds) == 1 else None
