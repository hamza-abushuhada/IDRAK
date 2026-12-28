import uuid
from collections import defaultdict
from decimal import Decimal

from ...cleaning.arabic import match_key, place_key
from .values import SkippedRow, digits, money, same_person, sku_key, valid_barcode, whole

SAMPLE = 200
_ADD_ALIAS = """insert into product_aliases(org_id,product_id,alias,source)
                select $1,$2,$3,'import' where not exists
                (select 1 from product_aliases where org_id=$1 and product_id=$2 and alias=$3)"""
_SET_CATEGORY = "update products set category_id=$2 where id=$1 and org_id=$3 and category_id is null"


class Records:
    def __init__(self, c, org_id: str, upload_id, stats: dict, usual_costs: dict, deferred: bool):
        self.c = c
        self.org_id = org_id
        self.upload_id = upload_id
        self.stats = stats
        self.usual_costs = usual_costs
        self.deferred = deferred

        self.branches: dict[str, str] = {}
        self.employees: dict[str, str] = {}
        self.categories: dict[str, str] = {}
        self.suppliers: dict[str, str] = {}
        self.customers: dict[str, tuple] = {}
        self.people: dict[str, list[tuple]] = defaultdict(list)
        self.names: dict[str, list[dict]] = defaultdict(list)
        self.barcodes: dict[str, list[dict]] = defaultdict(list)
        self.skus: dict[str, list[dict]] = defaultdict(list)

        self.identity_conflicts: list[dict] = []
        self.customer_conflicts: list[dict] = []
        self.aliases_added: list[tuple] = []
        self.branches_created: list[str] = []
        self.branch_ids: list[str] = []
        self.employees_created: list[str] = []
        self.employee_ids: list[str] = []
        self.categories_created: list[str] = []
        self.category_ids: list[str] = []

        self._placed_employees: set[str] = set()
        self._aliases_done: set[tuple[str, str]] = set()
        self._new_products: list[tuple] = []
        self._new_aliases: list[tuple] = []
        self._new_categories: list[tuple] = []

    async def load(self) -> None:
        c, org = self.c, self.org_id
        for b in await c.fetch("select id,name,name_ar from branches where org_id=$1 order by created_at", org):
            for name in (b["name"], b["name_ar"]):
                if name:
                    self.branches.setdefault(place_key(name), b["id"])
        for e in await c.fetch("select id, full_name from employees where org_id=$1", org):
            self.employees[match_key(e["full_name"])] = e["id"]
        for p in await c.fetch("select id,name,cost,price,barcode,sku,category_id from products where org_id=$1", org):
            self._remember_product(dict(p))
        for cu in await c.fetch("select id, phone, full_name from customers where org_id=$1 and phone is not null order by created_at, id", org):
            self.remember_customer(cu["phone"], cu["id"], cu["full_name"])
        for r in await c.fetch("select id,name from categories where org_id=$1", org):
            self.categories[match_key(r["name"])] = r["id"]
        for s in await c.fetch("select id, name, name_ar from suppliers where org_id=$1 order by created_at", org):
            for name in (s["name"], s["name_ar"]):
                if name:
                    self.suppliers.setdefault(match_key(name), s["id"])

    def remember_customer(self, phone: str, cid, name: str) -> None:
        self.customers.setdefault(phone, (cid, name))
        self.people[phone].append((cid, name))

    def customer(self, phone: str, name: str | None):
        return next((cid for cid, known in self.people.get(phone, ()) if same_person(known, name, phone)), None)

    def _remember_product(self, product: dict) -> None:
        self.names[match_key(product["name"])].append(product)
        if product["barcode"] and valid_barcode(product["barcode"]):
            self.barcodes[digits(product["barcode"])].append(product)
        if sku_key(product["sku"]):
            self.skus[sku_key(product["sku"])].append(product)

    async def employee_id(self, name: str, branch: str | None = None):
        if not name:
            return None
        k = match_key(name)
        if k in self.employees:
            eid = self.employees[k]
            if branch and eid not in self._placed_employees:
                self._placed_employees.add(eid)
                await self.c.execute("update employees set branch_id=$2 where id=$1 and branch_id is null", eid, branch)
            return eid
        eid = await self.c.fetchval(
            "insert into employees(org_id,branch_id,full_name,full_name_ar,job_title)"
            " values($1,$2,$3,$3,'cashier') returning id", self.org_id, branch, name)
        self.employees[k] = eid
        self._placed_employees.add(eid)
        self.employees_created.append(name)
        self.employee_ids.append(str(eid))
        return eid

    async def category_id(self, name: str):
        if not name:
            return None
        k = match_key(name)
        if k not in self.categories:
            cid = await self.c.fetchval(
                "insert into categories(org_id,name,name_ar) values($1,$2,$2) returning id", self.org_id, name)
            self.categories[k] = cid
            self.categories_created.append(name)
            self.category_ids.append(str(cid))
        return self.categories[k]

    async def branch_id(self, name: str):
        k = place_key(name)
        if k not in self.branches:
            bid = await self.c.fetchval("insert into branches(org_id,name) values($1,$2) returning id", self.org_id, name)
            self.branches[k] = bid
            self.branches_created.append(name)
            self.branch_ids.append(str(bid))
        return self.branches[k]

    async def supplier_id(self, name: str):
        k = match_key(name)
        if not k:
            return None
        if k not in self.suppliers:
            self.suppliers[k] = await self.c.fetchval(
                "insert into suppliers(org_id,name) values($1,$2) returning id", self.org_id, name)
            self.stats.setdefault("suppliers_created", []).append(name)
        return self.suppliers[k]

    def customer_conflict(self, phone: str, given: str | None) -> None:
        if len(self.customer_conflicts) < SAMPLE:
            self.customer_conflicts.append({"phone": phone, "existing": self.customers[phone][1], "file": given})
        self.stats["customer_conflicts"] = self.stats.get("customer_conflicts", 0) + 1

    def _identity_conflict(self, name, reason: str, **detail) -> None:
        if len(self.identity_conflicts) < SAMPLE:
            self.identity_conflicts.append({"product": str(name)[:120], "reason": reason, **detail})
        self.stats["identity_conflicts"] = self.stats.get("identity_conflicts", 0) + 1

    def find_product(self, name, barcode=None, sku=None) -> dict | None:
        bkey = digits(barcode) if barcode and valid_barcode(barcode) else ""
        skey = sku_key(sku)
        by_bar = self.barcodes.get(bkey, []) if bkey else []
        by_sku = self.skus.get(skey, []) if skey else []
        hit_bar = by_bar[0] if len(by_bar) == 1 else None
        hit_sku = by_sku[0] if len(by_sku) == 1 else None
        if hit_bar and hit_sku and hit_bar["id"] != hit_sku["id"]:
            self._identity_conflict(name, "barcode_and_sku_disagree", barcode=bkey, sku=skey)
            return None
        found = hit_bar or hit_sku
        if found is None and (by_bar or by_sku):
            self._identity_conflict(name, "ambiguous_identity", barcode=bkey, sku=skey)
            return None
        if found is None:
            matches = self.names.get(match_key(name), [])
            same = [p for p in matches
                    if (not bkey or not p["barcode"] or digits(p["barcode"]) == bkey)
                    and (not skey or not sku_key(p["sku"]) or sku_key(p["sku"]) == skey)]
            if len(matches) == 1 and not same:
                self._identity_conflict(name, "name_matches_another_identity", barcode=bkey, sku=skey)
                return None
            found = same[0] if len(same) == 1 else None
        if found is None:
            return None
        if bkey and found["barcode"] and digits(found["barcode"]) != bkey:
            self._identity_conflict(name, "barcode_differs", barcode=bkey, existing=digits(found["barcode"]))
            return None
        if skey and sku_key(found["sku"]) and sku_key(found["sku"]) != skey:
            self._identity_conflict(name, "sku_differs", sku=skey, existing=sku_key(found["sku"]))
            return None
        return found

    async def _learn_alias(self, existing: dict, name: str) -> None:
        pid = existing["id"]
        if match_key(name) == match_key(existing["name"]) or (pid, name) in self._aliases_done:
            return
        self._aliases_done.add((pid, name))
        if self.deferred:
            self._new_aliases.append((self.org_id, pid, name))
        else:
            await self.c.execute(_ADD_ALIAS, self.org_id, pid, name)
        self.aliases_added.append((str(pid), name))

    async def _fill_category(self, existing: dict, category: str | None) -> None:
        if not category or existing.get("category_id"):
            return
        cid = await self.category_id(category)
        if not cid:
            return
        if self.deferred:
            self._new_categories.append((existing["id"], cid, self.org_id))
        else:
            await self.c.execute(_SET_CATEGORY, existing["id"], cid, self.org_id)
        existing["category_id"] = cid

    def _count(self, key: str) -> None:
        self.stats[key] = self.stats.get(key, 0) + 1

    async def product_id(self, name, price, cost=None, barcode=None, sku=None, category=None):
        existing = self.find_product(name, barcode, sku)
        if existing:
            await self._learn_alias(existing, name)
            await self._fill_category(existing, category)
            own = money(cost) if cost is not None else None
            if own is None or own < 0:
                if cost is not None:
                    self._count("cost_unreadable")
                self._count("cost_estimated")
                return existing["id"], existing["cost"]
            return existing["id"], own
        if cost is None:
            cost = self.usual_costs.get(match_key(name))
            if cost is not None:
                self._count("cost_estimated")
        known = 0 if cost is None else money(cost)
        if known is None or known < 0:
            raise SkippedRow(f"Invalid cost for new product: {name}", f"تكلفة غير صالحة لصنف جديد: {whole(name)}")
        stored_barcode = digits(barcode) if barcode and valid_barcode(barcode) else None
        cid = await self.category_id(category) if category else None
        pid = await self._insert_product(name, sku, stored_barcode, price or 0, known, cid)
        self._remember_product({"id": pid, "name": name, "cost": known, "price": price,
                                "barcode": stored_barcode, "sku": sku, "category_id": cid})
        self.stats["products_created"] += 1
        if cost is None:
            self.stats["products_no_cost"] += 1
        return pid, known

    async def _insert_product(self, name, sku, barcode, price, cost, cid):
        if not self.deferred:
            return await self.c.fetchval(
                "insert into products(org_id,name,sku,barcode,price,cost,upload_id,category_id)"
                " values($1,$2,$3,$4,$5,$6,$7,$8) returning id",
                self.org_id, name, sku, barcode, price, cost, self.upload_id, cid)
        pid = uuid.uuid4()
        self._new_products.append((pid, uuid.UUID(str(self.org_id)), name, sku, barcode, Decimal(str(price)),
                                   Decimal(str(cost)), uuid.UUID(str(self.upload_id)), cid))
        return pid

    async def flush(self) -> None:
        if self._new_products:
            await self.c.copy_records_to_table("products", records=self._new_products, columns=[
                "id", "org_id", "name", "sku", "barcode", "price", "cost", "upload_id", "category_id"])
            self._new_products.clear()
        if self._new_categories:
            await self.c.executemany(_SET_CATEGORY, self._new_categories)
            self._new_categories.clear()
        if self._new_aliases:
            await self.c.executemany(_ADD_ALIAS, self._new_aliases)
            self._new_aliases.clear()
