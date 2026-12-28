import datetime as dt
import json
import re
import uuid
from collections import defaultdict
from dataclasses import dataclass, field
from decimal import Decimal, InvalidOperation

from ...cleaning import receipt_tax
from ...cleaning.arabic import PAYMENT_LOOKUP, match_key
from ...cleaning.fields import LINE_ATTRS, SALE_ATTRS
from ...cleaning.parsers import E164
from .job import AMMAN, Job
from .values import SkippedRow, money, same_person, to_mils, whole

PAYMENTS = ("cash", "card", "cliq", "wallet", "online")
MOST_PER_LINE = 200
SAMPLE = 20
ZERO = Decimal("0")
TAX, TOTAL, STATUS, INVOICE = 9, 10, 12, 5
SALE_COLUMNS = ["id", "org_id", "branch_id", "employee_id", "customer_id", "invoice_number", "sold_at",
                "subtotal", "discount", "tax", "total", "payment_method", "status", "upload_id"]
ITEM_COLUMNS = ["id", "org_id", "sale_id", "product_id", "quantity", "unit_price", "unit_cost", "discount", "line_total"]


@dataclass
class Lines:
    items: list[tuple] = field(default_factory=list)
    taxes: list[receipt_tax.Line] = field(default_factory=list)
    total: Decimal = ZERO
    discount: Decimal = ZERO
    percent: bool = False


@dataclass
class Head:
    invoice: str
    sold: dt.datetime
    branch: str | None
    employee: str | None = None
    customer: object = None
    payment: str = "other"
    attributes: dict = field(default_factory=dict)


class SalesImport:
    def __init__(self, job: Job):
        self.job = job
        self.sheet = job.sheet
        self.get = job.sheet.get
        self.records = job.records
        self.org = uuid.UUID(str(job.org_id))
        self.sales: list[tuple] = []
        self.items: list[tuple] = []
        self.attributes: list[tuple] = []
        self.new_customers: dict[uuid.UUID, list] = {}
        self.tax_docs: list[tuple[int, receipt_tax.Receipt]] = []
        self.tax_gaps: dict[str, list[str]] = {"blank": [], "garbled": []}

    async def run(self) -> None:
        receipts = self._receipts()
        known = await self._known_invoices(receipts)
        for rows in receipts.values():
            if self._held_back(rows):
                continue
            index, first = rows[0]
            try:
                await self._receipt(rows, known)
            except SkippedRow as exc:
                self.sheet.skip(exc.row_index if exc.row_index is not None else index, first, exc.reason, exc.reason_ar)
        self._settle_tax()
        await self.records.flush()
        await self._save()

    def _receipts(self) -> dict[tuple, list]:
        receipts: dict[tuple, list] = defaultdict(list)
        for index, row in enumerate(self.sheet.rows):
            invoice = self.get(row, "invoice_number")
            if not invoice:
                self.sheet.skip(index, row, "Row has no invoice number", "الصفّ بدون رقم فاتورة")
                continue
            receipts[(invoice, (self.get(row, "date") or "")[:10], match_key(self.get(row, "branch") or ""))].append((index, row))
        return receipts

    async def _known_invoices(self, receipts: dict[tuple, list]) -> set[tuple]:
        if not receipts:
            return set()
        return {(r["invoice_number"], r["d"], r["branch_id"]) for r in await self.job.c.fetch(
            "select invoice_number, (sold_at at time zone interval '3 hours')::date d, branch_id"
            " from sales where org_id=$1 and invoice_number = any($2::text[])",
            self.job.org_id, sorted({k[0] for k in receipts}))}

    def _held_back(self, rows: list) -> bool:
        blocked = self.sheet.blocked
        held = [(self.sheet.source_row(index), row) for index, row in rows]
        wrong = [index for index, _ in held if index in blocked]
        if not wrong:
            return False
        waits = (f"Nothing wrong here: it waits with row {wrong[0] + 1} of the same receipt",
                 f"ما فيه غلط، بس ناطر مع الصف {wrong[0] + 1} من نفس الفاتورة")
        for index, row in sorted(held, key=lambda x: x[0] not in blocked):
            self.sheet.skip(index, row, *blocked.get(index, waits))
        return True

    def _sold_at(self, invoice: str, first, index: int) -> dt.datetime:
        day = self.get(first, "date")
        if not day:
            raise SkippedRow(f"Invoice {invoice} has no date", f"الفاتورة {invoice} بدون تاريخ", index)
        try:
            sold = dt.datetime.fromisoformat(day).replace(tzinfo=AMMAN)
        except ValueError as exc:
            raise SkippedRow(f"Invoice {invoice} has an invalid date: {day}",
                             f"الفاتورة {invoice} فيها تاريخ غير صالح: {day}", index) from exc
        clock = self.get(first, "sale_time")
        if clock and ":" in clock:
            try:
                hour, minute = (int(x) for x in clock.split(":")[:2])
                return sold.replace(hour=hour, minute=minute)
            except (ValueError, TypeError):
                pass
        return sold

    def _customer(self, first, day: dt.date):
        phone, name = self.get(first, "phone"), self.get(first, "customer_name")
        if not phone:
            return None
        known, customer = self.records.customers.get(phone), None
        if known is not None and same_person(known[1], name, phone):
            customer = known[0]
        elif known is not None:
            customer = self._new_customer(name, phone, day)
            self.records.customer_conflict(phone, name)
        elif E164.match(phone):
            customer = self._new_customer(name, phone, day)
            self.records.customers[phone] = (customer, name or phone)
        if customer in self.new_customers and day < self.new_customers[customer][2]:
            self.new_customers[customer][2] = day
        return customer

    def _new_customer(self, name: str | None, phone: str, day: dt.date) -> uuid.UUID:
        cid = uuid.uuid4()
        self.new_customers[cid] = [name or phone, phone, day]
        return cid

    def _payment(self, first) -> str:
        method = self.get(first, "payment_method")
        if method and method not in PAYMENTS:
            method = PAYMENT_LOOKUP.get(match_key(method), method)
        if method in PAYMENTS:
            return method
        self.job.count("payment_other")
        return "other"

    async def _receipt(self, rows: list, known: set[tuple]) -> None:
        index, first = rows[0]
        invoice = self.get(first, "invoice_number")
        sold = self._sold_at(invoice, first, index)
        branch_name = self.get(first, "branch")
        branch = await self.records.branch_id(branch_name) if branch_name else self.job.branch
        if (invoice, sold.date(), branch) in known:
            self.job.count("already_imported")
            day = sold.date().isoformat()
            raise SkippedRow(f"Invoice {invoice} of {day} is already in your data",
                             f"الفاتورة {whole(invoice)} بتاريخ {whole(day)} موجودة أصلاً ببياناتك", index)
        head = Head(invoice, sold, branch)
        head.employee = await self.records.employee_id(self.get(first, "cashier"), branch)
        head.attributes = self.sheet.values(first, SALE_ATTRS)
        head.customer = self._customer(first, sold.date())
        sold_lines, returned = Lines(), Lines()
        for position, row in rows:
            await self._line(position, row, invoice, index, sold_lines, returned)
        if not sold_lines.items and not returned.items:
            return
        head.payment = self._payment(first)
        both = bool(sold_lines.items and returned.items)
        if returned.items:
            self._add_sale(head, returned, ZERO, "returned", both)
            self.job.returns["invoices"] += 1
            self.job.returns["lines"] += len(returned.items)
            self.job.returns["value"] += returned.total
        if sold_lines.items:
            discount = sold_lines.discount if sold_lines.percent else (money(self.get(first, "discount") or 0) or ZERO)
            self._add_sale(head, sold_lines, discount, "completed", both)
            self.job.stats["sales"] += 1
            self.job.stats["lines"] += len(sold_lines.items)

    async def _line(self, position: int, row, invoice: str, index: int, sold: Lines, returned: Lines) -> None:
        number = self.sheet.number
        name, quantity = self.sheet.item_name(row), number(row, "quantity")
        price, total, cost = number(row, "unit_price"), number(row, "total"), self.sheet.cost(row)
        if name and quantity is not None and -MOST_PER_LINE <= quantity < 0:
            await self._returned_line(row, name, -quantity, price, total, cost, returned)
            return
        if not name or quantity is None or quantity <= 0 or quantity > MOST_PER_LINE:
            if name and quantity:
                self.sheet.skip(self.sheet.source_row(position), row,
                                f"Quantity {quantity:g} is outside what Idrak reads on one row ({MOST_PER_LINE} at most)",
                                f"الكمية {quantity:g} برّا الحد اللي بيقرأه إدراك بالصف الواحد ({MOST_PER_LINE} بالكثير)")
            return
        if price is None and total is not None:
            price = total / quantity
        if price is None:
            return
        each = money(price)
        if each is None:
            raise SkippedRow(f"Invoice {invoice}: invalid unit price {price}",
                             f"الفاتورة {invoice}: سعر وحدة غير صالح {price}", index)
        pid, cost = await self._product(row, name, each, cost)
        value = to_mils(Decimal(str(quantity)) * each)
        discount = self._line_discount(self.get(row, "discount"), value, sold)
        sold.discount += discount
        self._add_line(sold, row, pid, quantity, each, cost, value, discount)

    async def _returned_line(self, row, name: str, quantity: float, price, total, cost, returned: Lines) -> None:
        paid = abs(price) if price is not None else (abs(total) / quantity if total is not None else None)
        each = money(paid) if paid is not None else None
        if each is None or each <= 0:
            return
        pid, cost = await self._product(row, name, each, abs(cost) if cost is not None else None)
        self._add_line(returned, row, pid, quantity, each, cost, to_mils(Decimal(str(quantity)) * each), ZERO)

    async def _product(self, row, name: str, price: Decimal, cost: float | None):
        get = self.get
        return await self.records.product_id(name, price, cost, get(row, "barcode"), get(row, "sku"), get(row, "category"))

    def _add_line(self, lines: Lines, row, pid, quantity: float, price, cost, value: Decimal, discount: Decimal) -> None:
        lines.total += value
        lines.taxes.append(receipt_tax.Line(value, self.get(row, "tax"), self.sheet.money(row, "total")))
        lines.items.append((pid, Decimal(str(quantity)), price, cost, value, discount, self.sheet.values(row, LINE_ATTRS)))

    @staticmethod
    def _line_discount(written: str | None, value: Decimal, lines: Lines) -> Decimal:
        if not written:
            return ZERO
        if "%" not in written:
            return money(written) or ZERO
        lines.percent = True
        try:
            return to_mils(value * Decimal(re.sub(r"[^0-9.\-]", "", written) or "0") / Decimal("100"))
        except (InvalidOperation, ValueError):
            return ZERO

    def _add_sale(self, head: Head, lines: Lines, discount: Decimal, status: str, both: bool) -> None:
        sale_id, goods = uuid.uuid4(), lines.total - discount
        self._note_tax(goods, lines.taxes, both, head.invoice)
        self.sales.append((sale_id, self.org, head.branch, head.employee, head.customer, head.invoice, head.sold,
                           lines.total, discount, ZERO, goods, head.payment, status, self.job.upload_id))
        for pid, quantity, price, cost, value, off, attributes in lines.items:
            item_id = uuid.uuid4()
            self.items.append((item_id, self.org, sale_id, pid, quantity, price, cost, off, value))
            if attributes:
                self.attributes.append(("item", item_id, json.dumps(attributes, ensure_ascii=False)))
        if head.attributes:
            self.attributes.append(("sale", sale_id, json.dumps(head.attributes, ensure_ascii=False)))

    def _note_tax(self, goods: Decimal, lines: list[receipt_tax.Line], shared: bool, invoice: str) -> None:
        hole = receipt_tax.gap(lines)
        if hole:
            self.tax_gaps[hole].append(invoice)
        elif receipt_tax.has_tax(lines):
            self.tax_docs.append((len(self.sales), receipt_tax.Receipt(goods, lines, shared)))

    def _settle_tax(self) -> None:
        taxed, returns = self.job.taxed, self.job.returns
        for (at, _), found in zip(self.tax_docs, receipt_tax.read([doc for _, doc in self.tax_docs])):
            sale = list(self.sales[at])
            if found is None:
                taxed["unread"] += 1
                if len(taxed["unread_sample"]) < SAMPLE:
                    taxed["unread_sample"].append(sale[INVOICE])
                continue
            tax, how = found
            back = sale[STATUS] == "returned"
            sale[TAX] = tax
            if how == "added":
                sale[TOTAL] += tax
                if back:
                    returns["value"] += tax
            self.sales[at] = tuple(sale)
            taxed["receipts"] += 1
            taxed["value"] += -tax if back else tax
        blank, garbled = self.tax_gaps["blank"], self.tax_gaps["garbled"]
        holes = garbled + (blank if self.tax_docs or garbled else [])
        taxed["missing"], taxed["missing_sample"] = len(holes), holes[:SAMPLE]

    async def _save(self) -> None:
        c, stats = self.job.c, self.job.stats
        if self.new_customers:
            await c.copy_records_to_table(
                "customers", columns=["id", "org_id", "full_name", "phone", "first_seen", "upload_id"],
                records=[(cid, self.org, name, phone, first, self.job.upload_id)
                         for cid, (name, phone, first) in self.new_customers.items()])
            stats["customers"] += len(self.new_customers)
        if not self.sales:
            return
        await c.copy_records_to_table("sales", records=self.sales, columns=SALE_COLUMNS)
        await c.copy_records_to_table("sale_items", records=self.items, columns=ITEM_COLUMNS)
        if self.attributes:
            await c.execute("create temp table _idrak_attrs(kind text, id uuid, attributes text) on commit drop")
            await c.copy_records_to_table("_idrak_attrs", records=self.attributes, columns=["kind", "id", "attributes"])
            await c.execute("update sale_items si set attributes = t.attributes::jsonb from _idrak_attrs t"
                            " where t.kind='item' and si.id=t.id")
            await c.execute("update sales s set attributes = t.attributes::jsonb from _idrak_attrs t"
                            " where t.kind='sale' and s.id=t.id")
            stats["attributes"] = {"lines": sum(1 for a in self.attributes if a[0] == "item"),
                                   "keys": sorted({k for a in self.attributes for k in json.loads(a[2])})}


async def write(job: Job) -> None:
    await SalesImport(job).run()
