from .. import db
from .arabic import match_key
from .engine import Context


KIND_ALIAS = {"payment_method": "payment", "product": "product", "branch": "branch", "city": "city", "cashier": "person", "area": "area"}


async def load_context(org_id: str, arrived=None) -> Context:
    prods = await db.fetch("""select p.name, p.name_ar, p.price, coalesce(array_agg(a.alias) filter (where a.alias is not null), '{}') aliases
                              from products p left join product_aliases a on a.product_id=p.id
                              where p.org_id=$1 group by p.id""", org_id)
    branches = await db.fetch("select name, name_ar, area from branches where org_id=$1", org_id)
    emps = await db.fetch("select full_name, full_name_ar from employees where org_id=$1", org_id)
    rules = await db.fetch("select column_kind, match_value, replace_value, created_at from cleaning_rules where org_id=$1", org_id)

    def key(r):
        return KIND_ALIAS.get(r["column_kind"], r["column_kind"]), match_key(r["match_value"])

    return Context(
        products=[{"name": p["name"], "price": p["price"], "keys": [p["name"], p["name_ar"] or "", *p["aliases"]]} for p in prods],
        branches=[{"name": b["name"], "keys": [b["name"], b["name_ar"] or "", f"فرع {b['name_ar']}", f"{b['name']} branch"]} for b in branches],
        employees=[{"name": e["full_name"], "keys": [e["full_name"], e["full_name_ar"] or ""]} for e in emps],
        rules={key(r): r["replace_value"] for r in rules},
        just_taught={key(r) for r in rules if arrived and r["created_at"] >= arrived},
    )
