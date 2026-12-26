import datetime as dt
import uuid
from collections import defaultdict
from decimal import Decimal

from ...cleaning.arabic import match_key, place_key
from .job import AMMAN, Job
from .values import SkippedRow, to_mils


def _receipts(job: Job) -> dict[tuple, list]:
    get = job.sheet.get
    groups: dict[tuple, list] = defaultdict(list)
    for index, row in enumerate(job.sheet.rows):
        if get(row, "product"):
            branch = get(row, "branch")
            groups[(get(row, "invoice_number") or "", (get(row, "date") or "")[:10],
                    match_key(get(row, "supplier") or ""), place_key(branch) if branch else "")].append((index, row))
    return groups


def _ordered(day: str) -> dt.datetime | None:
    try:
        return dt.datetime.fromisoformat(day).replace(tzinfo=AMMAN) if day else None
    except ValueError:
        return None


def _line_total(sheet, row, quantity: Decimal, piece: Decimal | None) -> Decimal | None:
    total = sheet.money(row, "total")
    if total is not None and total > 0:
        return total
    each = sheet.money(row, "carton_price") or piece or sheet.money(row, "cost")
    total = to_mils(quantity * each) if each else None
    return total if total is not None and total > 0 else None


async def _product(job: Job, row, piece: Decimal | None, old_costs: list):
    get, records = job.sheet.get, job.records
    name, barcode, sku = get(row, "product"), get(row, "barcode"), get(row, "sku")
    existing = records.find_product(name, barcode, sku)
    if not existing:
        pid, _ = await records.product_id(name, 0, piece, barcode, sku, get(row, "category"))
        return pid
    if piece and piece > 0 and abs(piece - Decimal(str(existing["cost"] or 0))) > Decimal("0.0005"):
        old_costs.append((str(existing["id"]), float(existing["cost"] or 0), float(piece)))
        await job.c.execute("update products set cost=$2 where id=$1", existing["id"], piece)
        existing["cost"] = piece
        job.stats["products_updated"] += 1
    return existing["id"]


async def _lines(job: Job, rows: list, old_costs: list) -> list[tuple]:
    sheet, items = job.sheet, []
    for index, row in rows:
        source = sheet.source_row(index)
        amount = sheet.number(row, "quantity")
        if amount is None or amount <= 0:
            sheet.skip(source, row, "Purchase line has no quantity", "سطر شراء بدون كمية")
            continue
        quantity, piece = Decimal(str(amount)), sheet.money(row, "unit_price")
        total = _line_total(sheet, row, quantity, piece)
        if total is None:
            sheet.skip(source, row, "Purchase line has no price or total", "سطر شراء بدون سعر أو إجمالي")
            continue
        try:
            pid = await _product(job, row, piece, old_costs)
        except SkippedRow as exc:
            sheet.skip(source, row, exc.reason, exc.reason_ar)
            continue
        items.append((pid, quantity, to_mils(total / quantity), total))
    return items


async def write(job: Job) -> None:
    sheet, get, records, org = job.sheet, job.sheet.get, job.records, uuid.UUID(str(job.org_id))
    purchases, purchase_items, old_costs = [], [], []
    for (invoice, day, _supplier, _branch), rows in _receipts(job).items():
        ordered = _ordered(day)
        if ordered is None:
            for index, row in rows:
                sheet.skip(sheet.source_row(index), row, "Purchase has no valid date", "الشراء بدون تاريخ صالح")
            continue
        first = rows[0][1]
        supplier = await records.supplier_id(get(first, "supplier")) if get(first, "supplier") else None
        branch = await records.branch_id(get(first, "branch")) if get(first, "branch") else None
        items = await _lines(job, rows, old_costs)
        if not items:
            continue
        pid = uuid.uuid4()
        purchases.append((pid, org, branch, supplier, invoice or None, ordered, ordered,
                          sum((total for *_, total in items), Decimal("0")), "received", get(first, "notes")))
        purchase_items.extend((uuid.uuid4(), org, pid, *item) for item in items)
    await records.flush()
    if purchases:
        await job.c.copy_records_to_table("purchases", records=purchases, columns=[
            "id", "org_id", "branch_id", "supplier_id", "po_number", "ordered_at", "received_at", "total", "status", "notes"])
        await job.c.copy_records_to_table("purchase_items", records=purchase_items, columns=[
            "id", "org_id", "purchase_id", "product_id", "quantity", "unit_cost", "line_total"])
    job.stats.update(purchases=len(purchases), purchase_lines=len(purchase_items),
                     purchase_ids=[str(p[0]) for p in purchases], old_costs=old_costs)
