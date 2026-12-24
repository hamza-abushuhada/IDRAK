"""Connection-scoped identity resolution inside the event's transaction."""

from __future__ import annotations

import re
from uuid import UUID

from ...cleaning.arabic import match_key
from . import model


class Conflict(Exception):
    """Safe reason code plus the source entity that needs review."""

    def __init__(self, kind: str, reason: str, reference_id: str | None = None):
        super().__init__(reason)
        self.kind = kind
        self.reference_id = reference_id


def barcode(value: str | None) -> str | None:
    digits = re.sub(r"[\s-]", "", value or "")
    if re.fullmatch("[0-9]{8,14}", digits) and len(set(digits)) > 1:
        return digits
    return None


class Resolver:
    def __init__(self, org_id, connection: dict, *, catalogue: bool = False):
        self.org = org_id
        # A catalogue pass reads the merchant's own item list, which is the
        # authority on what exists; a receipt or a stock level is not, and may
        # only link to a product that is already known (T1.3).
        self.catalogue = catalogue
        self.connection_id = connection["id"]
        self.provider = connection["provider_code"]
        self.account = connection.get("account_ref") or "default"
        self.branch_map = (connection.get("config") or {}).get("branch_map") or {}
        self.synthetic = self.provider in ("demo", "lab_pos", "lab_web")
        self.cache = {}

    async def _mapped(self, c, kind, external_id):
        if not external_id:
            return None
        table = {"product": "products", "customer": "customers", "branch": "branches"}[kind]
        row = await c.fetchrow(
            f"""select target.id from pos_entity_map m
                left join {table} target on target.id=m.internal_id and target.org_id=m.org_id
                where m.org_id=$1 and m.connection_id=$2 and m.kind=$3 and m.external_id=$4""",
            self.org, self.connection_id, kind, external_id)
        if row is None:
            return None
        if row["id"] is None:
            raise Conflict(kind, "invalid_target", external_id)
        return row["id"]

    async def _bind(self, c, kind, external_id, internal_id):
        if external_id:
            inserted = await c.fetchval(
                """insert into pos_entity_map(org_id,connection_id,kind,external_id,internal_id)
                   values($1,$2,$3,$4,$5) on conflict do nothing returning internal_id""",
                self.org, self.connection_id, kind, external_id, internal_id)
            if not inserted:
                raise Conflict(kind, "mapping_changed", external_id)

    async def product(self, c, ref: model.ProductRef, *, product_id=None, cost=None, price=None):
        external_id = (ref.external_id or product_id or "").strip()
        code = barcode(ref.barcode)
        sku = (ref.sku or "").strip()
        key = ("product", external_id) if external_id else ("codes", code, sku)
        if key in self.cache:
            return self.cache[key]
        pid = await self._mapped(c, "product", external_id)
        if pid is None:
            pid = await self._match_product(c, code, sku, external_id)
            # The internal fixture providers bootstrap their own catalogues, and
            # so does an explicit catalogue pass — never a receipt line, which
            # carries no authority to invent a product.
            may_create = (self.synthetic and (code or sku)) or (self.catalogue and external_id and ref.name)
            if pid is None and may_create:
                pid = await c.fetchval(
                    """insert into products(org_id,name,name_ar,sku,barcode,cost,price,pos_connection_id)
                       values($1,$2,$3,$4,$5,$6,$7,$8) returning id""",
                    self.org, ref.name, ref.name_ar, sku or None, code, cost or 0, price or 0, self.connection_id)
            if pid is None:
                raise Conflict("product", "unmatched_product", external_id or None)
            await self._bind(c, "product", external_id, pid)
        self.cache[key] = pid
        return pid

    async def categorize(self, c, product_id, name: str | None) -> None:
        """File a product this connection owns under the category its source gives it.

        Only an empty category is filled: one the merchant chose here is theirs,
        and a product that came from a file belongs to the file. The names are
        compared the way a file import compares them, in either language, so the
        same shelf reached from two sources stays one category.
        """
        wanted = match_key(name or "")
        if not wanted or not await c.fetchval(
                """select 1 from products where id=$1 and org_id=$2 and pos_connection_id=$3
                   and category_id is null""", product_id, self.org, self.connection_id):
            return
        # Two connections of one business may meet the same new category at once.
        await c.execute("select pg_advisory_xact_lock(hashtext($1))", f"pos-category:{self.org}")
        category_id = None
        for row in await c.fetch(
                "select id, name, name_ar from categories where org_id=$1 order by name, id", self.org):
            if wanted in (match_key(row["name"]), match_key(row["name_ar"] or "")):
                category_id = row["id"]
                break
        if category_id is None:
            category_id = await c.fetchval(
                "insert into categories(org_id,name,name_ar) values($1,$2,$2) returning id",
                self.org, name.strip()[:200])
        await c.execute(
            "update products set category_id=$3 where id=$1 and org_id=$2 and category_id is null",
            product_id, self.org, category_id)

    async def _match_product(self, c, code, sku, external_id):
        if code:
            rows = await c.fetch("select id from products where org_id=$1 and barcode=$2 limit 2", self.org, code)
            if len(rows) > 1:
                raise Conflict("product", "ambiguous_barcode", external_id)
            if rows:
                return rows[0]["id"]
        if sku:
            rows = await c.fetch(
                "select id,barcode from products where org_id=$1 and lower(sku)=lower($2) limit 2",
                self.org, sku)
            if len(rows) > 1:
                raise Conflict("product", "ambiguous_sku", external_id)
            if rows:
                known = barcode(rows[0]["barcode"])
                if code and known and code != known:
                    raise Conflict("product", "barcode_mismatch", external_id)
                return rows[0]["id"]
        return None

    async def customer(self, c, sale: model.Sale):
        external_id = sale.customer_external_id
        mapped = await self._mapped(c, "customer", external_id)
        if mapped:
            return mapped
        # A receipt may expose only an opaque customer id. Keep the customer
        # optional, without inventing a profile or importing contact data.
        phone = (sale.customer_phone or "").strip() or None
        email = (sale.customer_email or "").strip() or None
        if not phone and not email:
            return None
        rows = await c.fetch(
            """select id from customers where org_id=$1
               and (phone=$2 or lower(email)=lower($3)) limit 2""", self.org, phone, email)
        if len(rows) > 1:
            raise Conflict("customer", "ambiguous_customer", external_id)
        if not rows:
            return None
        await self._bind(c, "customer", external_id, rows[0]["id"])
        return rows[0]["id"]

    async def branch(self, c, payload: model.Sale | model.InventoryMovement):
        store = payload.store_id
        key = ("store", store)
        if key in self.cache:
            return self.cache[key]
        if self.synthetic and not store:
            bid = await self._synthetic_branch(c, payload.branch)
        elif self.provider == "file_export" and not store:
            return await self._file_branch(c, payload.branch)
        else:
            try:
                target = UUID(str(self.branch_map[store]))
            except (KeyError, ValueError, TypeError):
                raise Conflict("branch", "unmapped_store", store) from None
            bid = await c.fetchval("select id from branches where org_id=$1 and id=$2", self.org, target)
            if not bid:
                raise Conflict("branch", "invalid_branch", store)
        self.cache[key] = bid
        return bid

    async def _synthetic_branch(self, c, name):
        # Lab channels share a single shop. Its account, never its display
        # name, identifies the branch. Include pre-mapping sales on upgrade.
        providers = ["demo"] if self.provider == "demo" else ["lab_pos", "lab_web"]
        rows = await c.fetch(
            """with sources as (
                   select id from pos_connections where org_id=$1 and account_ref=$2
                     and provider_code=any($3::text[])
               )
               select distinct b.id from branches b join (
                   select internal_id from pos_entity_map where kind='branch' and org_id=$1
                     and connection_id in (select id from sources)
                   union
                   select branch_id from sales where org_id=$1 and pos_connection_id in (select id from sources)
               ) ids on ids.internal_id=b.id where b.org_id=$1 limit 2""", self.org, self.account, providers)
        if len(rows) > 1:
            raise Conflict("branch", "ambiguous_branch", self.account)
        if rows:
            return rows[0]["id"]
        if not name:
            return None
        bid = await c.fetchval(
            "insert into branches(org_id,name,name_ar) values($1,$2,$2) returning id", self.org, name)
        await self._bind(c, "branch", self.account, bid)
        return bid

    async def _file_branch(self, c, name):
        if not name:
            return None
        rows = await c.fetch(
            "select id from branches where org_id=$1 and lower(name)=lower($2) limit 2", self.org, name)
        if len(rows) > 1:
            raise Conflict("branch", "ambiguous_branch")
        if rows:
            return rows[0]["id"]
        return await c.fetchval(
            "insert into branches(org_id,name,name_ar) values($1,$2,$2) returning id", self.org, name)
