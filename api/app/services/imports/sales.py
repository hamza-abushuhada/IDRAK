import datetime as dt
import hashlib
import re
import uuid
from collections import Counter, defaultdict
from dataclasses import dataclass, field
from decimal import Decimal, InvalidOperation

from ... import heavy
from ...cleaning import paid
from ...cleaning.arabic import PAYMENT_LOOKUP, match_key, place_key
from ...cleaning.fields import LINE_ATTRS, SALE_ATTRS
from ...cleaning.parsers import E164
from .job import AMMAN, Job
from .values import SkippedRow, money, to_mils, whole

PAYMENTS = ("cash", "card", "cliq", "wallet", "online")
MOST_PER_LINE = 200
MOST_EVER = 1_000_000
NO_NUMBER = "NO-"
SAME_AMOUNT = Decimal("0.02")
NOT_THERE_YET = object()
ZERO = Decimal("0")
TOTAL, STATUS = 9, 11
SALE_COLUMNS = ["id", "org_id", "branch_id", "employee_id", "customer_id", "invoice_number", "sold_at",
                "subtotal", "discount", "total", "payment_method", "status", "upload_id", "attributes"]
ITEM_COLUMNS = ["id", "org_id", "sale_id", "product_id", "quantity", "unit_price", "unit_cost", "discount", "line_total",
                "attributes"]


@dataclass
class Line:
    row: list
    name: str
    quantity: float
    price: Decimal
    cost: float | None
    value: Decimal
    discount: Decimal = ZERO


@dataclass
class Lines:
    lines: list[Line] = field(default_factory=list)
    total: Decimal = ZERO
    discount: Decimal = ZERO
    percent: bool = False
    own: bool = False    # each line's discount is its own, and comes off that line
    shown: bool = False  # the totals the file writes are already without it

    def add(self, line: Line) -> None:
        self.lines.append(line)
        self.total += line.value
        self.discount += line.discount

    @property
    def goods(self) -> Decimal:
        return self.total - self.discount

    def left(self, line: Line) -> Decimal:
        return line.value - line.discount if self.own and self.goods > 0 else line.value

    def each_its_own(self, shown: bool) -> None:
        self.own, self.shown = True, shown
        for line in self.lines:
            line.discount = abs(line.discount)
        self.discount = sum((line.discount for line in self.lines), ZERO)


@dataclass
class Receipt:
    sold: Lines = field(default_factory=Lines)
    returned: Lines = field(default_factory=Lines)
    too_many: list[tuple[int, list, float]] = field(default_factory=list)

    def parts(self) -> list[tuple[str, Lines]]:
        return [(status, lines) for status, lines in (("returned", self.returned), ("completed", self.sold)) if lines.lines]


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
        self.new_customers: dict[uuid.UUID, list] = {}
        self.receipts: list[paid.Receipt] = []
        self.known: dict[str, list[dict]] = defaultdict(list)

    async def run(self) -> None:
        large, turns = len(self.sheet.rows) > heavy.LARGE_ROWS, heavy.Turns()
        receipts = await heavy.run(large, self._receipts)
        await self._load_known(receipts)
        for (invoice, *_), rows in receipts.items():
            await turns.rest()
            index, first = rows[0]
            try:
                if not self._held_back(invoice, rows):
                    await self._receipt(invoice, rows)
            except SkippedRow as exc:
                self.sheet.skip(exc.row_index if exc.row_index is not None else index, first, exc.reason, exc.reason_ar)
        await heavy.run(large, self._settle_paid)
        await self.records.flush()
        await self._save()

    def _receipts(self) -> dict[tuple, list]:
        receipts: dict[tuple, list] = defaultdict(list)
        unnumbered: dict[tuple, list] = defaultdict(list)
        for index, row in enumerate(self.sheet.rows):
            invoice, day, branch = self.get(row, "invoice_number"), (self.get(row, "date") or "")[:10], match_key(self.get(row, "branch") or "")
            if invoice:
                receipts[(invoice, day, branch)].append((index, row))
                continue
            clock = self.get(row, "sale_time")
            alone = (self.get(row, "phone"), self.get(row, "cashier")) if clock else (index, None)
            unnumbered[(day, branch, clock, *alone)].append((index, row))
        self._number(unnumbered, receipts)
        return receipts

    def _number(self, unnumbered: dict[tuple, list], receipts: dict[tuple, list]) -> None:
        """A receipt with no number is named after what it holds, so the same one is known again in a later file."""
        seen: Counter = Counter()
        for (day, branch, *_), rows in unnumbered.items():
            held = "\n".join("|".join(self.get(row, f) or "" for f in (
                "date", "sale_time", "branch", "phone", "product", "category", "sku", "barcode", "quantity", "unit_price", "total")) for _, row in rows)
            seen[held] += 1
            digest = hashlib.sha256(f"{held}#{seen[held]}".encode()).hexdigest()[:10].upper()
            receipts[(NO_NUMBER + digest, day, branch)] = rows
            self.job.count("unnumbered")

    async def _load_known(self, receipts: dict[tuple, list]) -> None:
        if not receipts:
            return
        for r in await self.job.c.fetch(
                "select invoice_number, (sold_at at time zone interval '3 hours')::date d, branch_id, status, subtotal, total,"
                # A cashier folder's subtotal is already without what came off each item; the file's is not.
                " case when pos_connection_id in (select id from pos_connections where org_id=$1 and provider_code='file_export')"
                " then (select coalesce(sum(i.discount),0) from sale_items i where i.sale_id=sales.id) else 0 end off_items,"
                " pos_connection_id is not null connected, sold_at from sales where org_id=$1 and invoice_number = any($2::text[])",
                self.job.org_id, sorted({k[0] for k in receipts})):
            self.known[r["invoice_number"]].append({**r, "status": "returned" if r["status"] == "returned" else "completed"})

    def _held_back(self, invoice: str, rows: list) -> bool:
        blocked = self.sheet.blocked
        held = [(self.sheet.source_row(index), row) for index, row in rows]
        wrong = [index for index, _ in held if index in blocked]
        if not wrong:
            return False
        if self._came_in_corrected(invoice, rows):
            self.job.count("already_imported")
            return True
        waits = (f"Nothing wrong here: it waits with row {wrong[0] + 1} of the same receipt",
                 f"ما فيه غلط، بس ناطر مع الصف {wrong[0] + 1} من نفس الفاتورة")
        for index, row in sorted(held, key=lambda x: x[0] not in blocked):
            self.sheet.skip(index, row, *blocked.get(index, waits))
        return True

    def _came_in_corrected(self, invoice: str, rows: list) -> bool:
        stored = self.known.get(invoice)
        if not stored:
            return False
        name = self.get(rows[0][1], "branch")
        branch = self.records.branches.get(place_key(name)) if name else self.job.branch
        stored = [s for s in stored if branch is None or s["branch_id"] in (None, branch)]
        day = (self.get(rows[0][1], "date") or "")[:10]
        if any(str(s["d"]) == day for s in stored):
            return True
        try:
            if dt.date.fromisoformat(day) <= dt.datetime.now(AMMAN).date():
                return False
        except ValueError:
            pass
        try:
            parts = self._read(invoice, rows).parts()
        except SkippedRow:
            return False
        return bool(parts) and all(any(s["status"] == status and self._same(s, lines) for s in stored) for status, lines in parts)

    @staticmethod
    def _same(stored: dict, lines: Lines) -> bool:
        off = stored.get("off_items")
        return (abs(Decimal(stored["subtotal"]) - lines.total) <= SAME_AMOUNT
                or abs(Decimal(stored["total"]) - lines.goods) <= SAME_AMOUNT
                or bool(off) and abs(stored["subtotal"] + off - lines.total) <= SAME_AMOUNT
                and abs(off - sum(ln.discount for ln in lines.lines)) <= SAME_AMOUNT)

    def _stored(self, invoice: str, sold: dt.datetime, branch, status: str, lines: Lines) -> dict | None:
        """The sale already saved for this receipt. Without a branch on one side, the amount has to be the same too.
        A connected system may name the branch differently: then the minute and the amount tell."""
        there = [s for s in self.known.get(invoice, ()) if s["d"] == sold.date() and s["status"] == status]
        here = [s for s in there if s["branch_id"] == branch]
        if here:
            return next((s for s in here if s["connected"] or self._same(s, lines)), here[0])
        return next((s for s in there if self._same(s, lines) and (
            None in (s["branch_id"], branch) or s["connected"] and abs(s["sold_at"] - sold) <= dt.timedelta(minutes=1))), None)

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
        customer = self.records.customer(phone, name)
        if customer is None and (phone in self.records.customers or E164.match(phone)):
            if phone in self.records.customers:
                self.records.customer_conflict(phone, name)
            customer = self._new_customer(name, phone, day)
            self.records.remember_customer(phone, customer, name or phone)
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

    async def _receipt(self, invoice: str, rows: list) -> None:
        index, first = rows[0]
        sold = self._sold_at(invoice, first, index)
        branch_name = self.get(first, "branch")
        branch = self.records.branches.get(place_key(branch_name), NOT_THERE_YET) if branch_name else self.job.branch
        receipt = self._read(invoice, rows)
        parts = receipt.parts()
        new, changed = [], False
        for status, lines in parts:
            stored = self._stored(invoice, sold, branch, status, lines)
            if stored is None:
                new.append((status, lines))
            elif not stored["connected"] and not self._same(stored, lines):
                self._changed(invoice, sold.date(), index, first, stored, lines)
                changed = True
        fixed_since = not parts and any(s["d"] == sold.date() and (branch is None or s["branch_id"] in (None, branch))
                                        for s in self.known.get(invoice, ()))
        if fixed_since or (parts and not new):
            if not changed:
                self.job.count("already_imported")
            return
        for position, row, quantity in receipt.too_many:
            self.sheet.skip(self.sheet.source_row(position), row,
                            f"Quantity {quantity:g} is outside what Idrak reads on one row ({MOST_PER_LINE} at most)",
                            f"الكمية {quantity:g} برّا الحد اللي بيقرأه إدراك بالصف الواحد ({MOST_PER_LINE} بالكثير)")
        if not new:
            return
        head = Head(invoice, sold, await self.records.branch_id(branch_name) if branch_name else branch)
        head.employee = await self.records.employee_id(self.get(first, "cashier"), head.branch)
        head.attributes = self.sheet.values(first, SALE_ATTRS)
        head.customer = self._customer(first, sold.date())
        head.payment = self._payment(first)
        for status, lines in new:
            await self._add_sale(head, lines, status, len(parts) > 1)
            if status == "returned":
                self.job.returns["invoices"] += 1
                self.job.returns["lines"] += len(lines.lines)
                self.job.returns["value"] += lines.goods
            else:
                self.job.stats["sales"] += 1
                self.job.stats["lines"] += len(lines.lines)

    def _changed(self, invoice: str, day: dt.date, index: int, row, stored: dict, lines: Lines) -> None:
        self.job.count("changed_invoices")
        there, here = f"{Decimal(stored['total']):.3f}", f"{lines.goods:.3f}"
        self.sheet.skip(self.sheet.source_row(index), row,
                        f"Invoice {invoice} of {day} is already in your data for JD {there}, and this file says JD {here}. It was left as it was.",
                        f"الفاتورة {whole(invoice)} بتاريخ {whole(day)} موجودة عندك بمبلغ {whole(there)} د.أ، وبهالملف {whole(here)} د.أ. ضلّت زي ما هي.")

    def _read(self, invoice: str, rows: list) -> Receipt:
        receipt = Receipt()
        for position, row in rows:
            self._read_line(position, row, invoice, rows[0][0], receipt)
        if "discount" in self.sheet.columns:
            self._take_discounts(rows[0][1], receipt)
        return receipt

    def _take_discounts(self, first, receipt: Receipt) -> None:
        """A discount written beside an item comes off that item, and one on the whole receipt comes off once.
        Where the file doesn't say which it is, the first row's discount is the receipt's."""
        sold, back = receipt.sold, receipt.returned
        for lines in (sold, back):
            if not (lines is sold and sold.percent) and paid.own_discounts(self._written(lines), [abs(ln.discount) for ln in lines.lines]):
                lines.each_its_own(shown=True)
        if not back.own:
            back.discount = ZERO
            for line in back.lines:
                line.discount = ZERO
        if not sold.lines or sold.own or sold.percent:
            return
        of_a_return = back.own and back.lines[0].row is first
        whole = ZERO if of_a_return else money(self.get(first, "discount") or 0) or ZERO
        off = [line.discount for line in sold.lines]
        every, sold.discount = sum(off, ZERO), whole
        if (every == whole or min(off) < 0 or every > sold.total or whole and sold.lines[0].row is not first
                or any(self.sheet.number(line.row, "unit_price") is None for line in sold.lines)):
            return
        written, shared = self._written(sold), bool(back.lines)
        once, each = (taken > 0 and paid.agrees(paid.Receipt(sold.total - taken, written, shared)) for taken in (whole, every))
        if once and not each:
            return
        if (each and not once) or not paid.discounts(written, off)[1]:
            sold.each_its_own(shown=False)
        else:
            sold.discount = whole or max(off)

    def _written(self, lines: Lines) -> list[paid.Line]:
        return [paid.Line(line.value, self.sheet.money(line.row, "total")) for line in lines.lines]

    def _read_line(self, position: int, row, invoice: str, index: int, receipt: Receipt) -> None:
        number = self.sheet.number
        name, quantity = self.sheet.item_name(row), number(row, "quantity")
        price, total, cost = number(row, "unit_price"), number(row, "total"), self.sheet.cost(row)
        if not name or not quantity:
            return
        if not self._believable(quantity, price, total):
            receipt.too_many.append((position, row, quantity))
            return
        amount = Decimal(str(abs(quantity)))
        if quantity < 0:
            written = abs(price) if price is not None else (abs(total / quantity) if total is not None else None)
            each = money(written) if written is not None else None
            if each is not None and each > 0:
                value = to_mils(amount * each)
                receipt.returned.add(Line(row, name, abs(quantity), each, abs(cost) if cost is not None else None, value,
                                          self._line_discount(self.get(row, "discount"), value, receipt.returned)))
            return
        if price is None and total is not None:
            price = total / quantity
        if price is None:
            return
        each = money(price)
        if each is None:
            raise SkippedRow(f"Invoice {invoice}: invalid unit price {price}",
                             f"الفاتورة {invoice}: سعر وحدة غير صالح {price}", index)
        value = to_mils(amount * each)
        receipt.sold.add(Line(row, name, quantity, each, cost, value, self._line_discount(self.get(row, "discount"), value, receipt.sold)))

    @staticmethod
    def _believable(quantity: float, price: float | None, total: float | None) -> bool:
        """A very large quantity is taken when the row's own total agrees with it."""
        if abs(quantity) <= MOST_PER_LINE:
            return True
        if abs(quantity) > MOST_EVER or not price or not total:
            return False
        return abs(abs(quantity * price) - abs(total)) <= 0.02 * abs(total)

    async def _product(self, line: Line):
        def get(name: str):
            return self.get(line.row, name)
        return await self.records.product_id(line.name, line.price, line.cost, get("barcode"), get("sku"), get("category"))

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

    async def _add_sale(self, head: Head, lines: Lines, status: str, shared: bool) -> None:
        sale_id = uuid.uuid4()
        self.receipts.append(paid.Receipt(lines.goods, [
            paid.Line(lines.left(ln) if lines.shown else ln.value, self.sheet.money(ln.row, "total")) for ln in lines.lines], shared))
        self.sales.append((sale_id, self.org, head.branch, head.employee, head.customer, head.invoice, head.sold,
                           lines.total, lines.discount, lines.goods, head.payment, status, self.job.upload_id,
                           head.attributes or None))
        for line in lines.lines:
            pid, cost = await self._product(line)
            self.items.append((uuid.uuid4(), self.org, sale_id, pid, Decimal(str(line.quantity)), line.price, cost, line.discount,
                               lines.left(line), self.sheet.values(line.row, LINE_ATTRS) or None))

    def _settle_paid(self) -> None:
        for at, amount in enumerate(paid.read(self.receipts)):
            sale = self.sales[at]
            more = to_mils(amount) - sale[TOTAL]
            if not more:
                continue
            self.sales[at] = (*sale[:TOTAL], sale[TOTAL] + more, *sale[TOTAL + 1:])
            if sale[STATUS] == "returned":
                self.job.returns["value"] += more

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
        lines = [item[-1] for item in self.items if item[-1]]
        keys = {k for held in (lines, (sale[-1] for sale in self.sales if sale[-1])) for a in held for k in a}
        if keys:
            stats["attributes"] = {"lines": len(lines), "keys": sorted(keys)}


async def write(job: Job) -> None:
    await SalesImport(job).run()
