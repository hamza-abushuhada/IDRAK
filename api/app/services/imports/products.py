import datetime as dt
from collections import defaultdict

from ... import heavy
from ...cleaning.arabic import place_key
from .. import branches as branch_upkeep
from .job import Job
from .values import SkippedRow

MOST_STOCK = 1_000_000
HISTORY = ("old_costs", "old_prices", "old_stock", "old_reorder", "old_batches", "batches_written")


class ProductsImport:
    def __init__(self, job: Job):
        self.job = job
        self.c = job.c
        self.get = job.sheet.get
        self.history: dict[str, list] = {k: [] for k in HISTORY}
        self.minimums: dict = defaultdict(dict)
        self.supplier_links: list[tuple] = []
        self._homes: dict | None = None
        self._main_branch = None

    async def run(self) -> None:
        turns = heavy.Turns()
        for index, row in enumerate(self.job.sheet.rows):
            await turns.rest()
            if self.get(row, "product"):
                await self._row(index, row)
        await self._save_minimums()
        if self.supplier_links:
            await self.c.executemany("update products set supplier_id=$2 where id=$1 and org_id=$3 and supplier_id is null",
                                     self.supplier_links)
        self.job.stats.update(self.history)

    async def _row(self, index: int, row) -> None:
        job, get, records = self.job, self.get, self.job.records
        name, barcode, sku = get(row, "product"), get(row, "barcode"), get(row, "sku")
        price, cost = job.sheet.number(row, "unit_price"), job.sheet.number(row, "cost")
        if job.entity == "supplier_prices":
            cost, price = (cost if cost is not None else price), None
        existing = records.find_product(name, barcode, sku)
        if existing:
            pid = existing["id"]
            await self._reprice(existing, price, cost)
        else:
            try:
                pid, _ = await records.product_id(name, price or 0, cost, barcode, sku, get(row, "category"))
            except SkippedRow as exc:
                job.sheet.skip(index, row, exc.reason, exc.reason_ar)
                return
        if existing and not existing.get("category_id") and (cid := await records.category_id(get(row, "category"))):
            await self.c.execute("update products set category_id=$2 where id=$1 and org_id=$3 and category_id is null",
                                 pid, cid, job.org_id)
            existing["category_id"] = cid
        if job.entity == "products":
            await self._save_stock(row, pid)
        if (supplier := get(row, "supplier")) and (sid := await records.supplier_id(supplier)):
            self.supplier_links.append((pid, sid, job.org_id))

    async def _reprice(self, existing: dict, price: float | None, cost: float | None) -> None:
        pid = existing["id"]
        if cost:
            self.history["old_costs"].append((str(pid), float(existing["cost"]), float(cost)))
            await self.c.execute("update products set cost=$2 where id=$1", pid, cost)
            self.job.stats["products_updated"] += 1
        was = float(existing["price"] or 0)
        if self.job.entity == "products" and price and abs(price - was) > 0.0005:
            self.history["old_prices"].append((str(pid), was, float(price)))
            await self.c.execute("update products set price=$2 where id=$1", pid, price)
            existing["price"] = price

    async def _stock_branch(self, name: str | None, pid):
        if name:
            return await self.job.records.branch_id(name)
        if self._homes is None:
            self._homes = await branch_upkeep.stock_homes(self.c, self.job.org_id)
        home = self._homes.get(str(pid))
        if home:
            return home
        if self._main_branch is None:
            self._main_branch = (await branch_upkeep.stock_branch(self.c, self.job.org_id),)
        return self._main_branch[0]

    async def _save_stock(self, row, pid) -> None:
        job, get, number = self.job, self.get, self.job.sheet.number
        minimum = number(row, "minimum_stock")
        if minimum is not None and 0 <= minimum < MOST_STOCK:
            self.minimums[pid][place_key(get(row, "branch") or "")] = int(round(minimum))
        quantity = number(row, "stock")
        if quantity is None and number(row, "quantity"):
            job.count("quantity_not_stock")
        if quantity is None or quantity < 0:
            return
        branch = await self._stock_branch(get(row, "branch"), pid)
        if not branch:
            return
        was = await self.c.fetchval("select quantity from inventory_levels where branch_id=$1 and product_id=$2", branch, pid)
        await self.c.execute("""insert into inventory_levels(org_id,branch_id,product_id,quantity) values($1,$2,$3,$4)
                                on conflict (branch_id,product_id) do update set quantity=excluded.quantity, updated_at=now()""",
                             job.org_id, branch, pid, quantity)
        self.history["old_stock"].append((str(branch), str(pid), None if was is None else float(was), float(quantity)))
        job.count("stock_levels")
        await self._save_batch(get(row, "expiry_date"), branch, pid, quantity)

    async def _save_batch(self, expiry: str | None, branch, pid, quantity: float) -> None:
        try:
            day = dt.date.fromisoformat(expiry[:10]) if expiry else None
        except ValueError:
            return
        written = self.history["batches_written"]
        if day or quantity == 0:
            gone = await self.c.fetch("delete from inventory_batches where org_id=$1 and branch_id=$2 and product_id=$3"
                                      " and ($4::date is null or expiry_date=$4) returning quantity, expiry_date, received_at",
                                      self.job.org_id, branch, pid, day)
            ours = {w[:3] for w in written}
            for batch in gone:
                if not batch["expiry_date"]:
                    continue
                key = (str(branch), str(pid), dt.date.fromisoformat(str(batch["expiry_date"])).isoformat())
                if key not in ours:
                    self.history["old_batches"].append(
                        (*key, float(batch["quantity"]), str(batch["received_at"]) if batch["received_at"] else None))
        if day and quantity > 0:
            await self.c.execute("""insert into inventory_batches(org_id,branch_id,product_id,quantity,expiry_date,received_at)
                                    values($1,$2,$3,$4,$5,current_date)""", self.job.org_id, branch, pid, quantity, day)
            written.append((str(branch), str(pid), day.isoformat(), float(quantity)))

    async def _save_minimums(self) -> None:
        for pid, shares in self.minimums.items():
            level = min(sum(shares.values()), MOST_STOCK - 1)
            was = await self.c.fetchval("select reorder_level from products where id=$1 and org_id=$2", pid, self.job.org_id)
            await self.c.execute("update products set reorder_level=$2 where id=$1 and org_id=$3", pid, level, self.job.org_id)
            if was is not None:
                self.history["old_reorder"].append((str(pid), int(was), level))


async def write(job: Job) -> None:
    await ProductsImport(job).run()
