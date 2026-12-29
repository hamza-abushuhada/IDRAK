import datetime as dt
import uuid
from collections import defaultdict
from dataclasses import dataclass
from decimal import Decimal

from ... import heavy
from ...cleaning.arabic import match_key, place_key
from .job import AMMAN, Job
from .values import SkippedRow, to_mils, whole

SAME_AMOUNT = Decimal("0.02")
NOT_THERE_YET = object()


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


@dataclass
class Line:
    index: int
    row: list
    quantity: Decimal
    piece: Decimal | None
    total: Decimal


def _read(job: Job, rows: list) -> tuple[list[Line], list[tuple]]:
    sheet, lines, left_out = job.sheet, [], []
    for index, row in rows:
        amount = sheet.number(row, "quantity")
        if amount is None or amount <= 0:
            left_out.append((index, row, "Purchase line has no quantity", "سطر شراء بدون كمية"))
            continue
        quantity, piece = Decimal(str(amount)), sheet.money(row, "unit_price")
        total = _line_total(sheet, row, quantity, piece)
        if total is None:
            left_out.append((index, row, "Purchase line has no price or total", "سطر شراء بدون سعر أو إجمالي"))
            continue
        lines.append(Line(index, row, quantity, piece, total))
    return lines, left_out


async def _items(job: Job, lines: list[Line], old_costs: list) -> list[tuple]:
    items = []
    for line in lines:
        try:
            pid = await _product(job, line.row, line.piece, old_costs)
        except SkippedRow as exc:
            job.sheet.skip(job.sheet.source_row(line.index), line.row, exc.reason, exc.reason_ar)
            continue
        items.append((pid, line.quantity, to_mils(line.total / line.quantity), line.total))
    return items


async def _known(job: Job, days: set[dt.date]) -> dict[tuple, list[dict]]:
    known: dict[tuple, list[dict]] = defaultdict(list)
    for r in await job.c.fetch(
            "select po_number, (ordered_at at time zone interval '3 hours')::date d, supplier_id, branch_id, total from purchases"
            " where org_id=$1 and (ordered_at at time zone interval '3 hours')::date = any($2::date[])", job.org_id, sorted(days)):
        known[(r["po_number"] or "", r["d"], r["supplier_id"])].append(dict(r))
    return known


def _stored(known: dict, invoice: str, day: dt.date, supplier, branch, total: Decimal) -> dict | None:
    """The purchase already saved for this one. Without a number, the amount has to be the same too."""
    there = [p for p in known.get((invoice, day, supplier), ()) if p["branch_id"] == branch or None in (p["branch_id"], branch)]
    same = next((p for p in there if abs(p["total"] - total) <= SAME_AMOUNT), None)
    return same or (there[0] if invoice and there else None)


async def write(job: Job) -> None:
    sheet, get, records, org = job.sheet, job.sheet.get, job.records, uuid.UUID(str(job.org_id))
    purchases, purchase_items, old_costs = [], [], []
    turns, receipts = heavy.Turns(), await heavy.run(len(sheet.rows) > heavy.LARGE_ROWS, _receipts, job)
    known = await _known(job, {at.date() for _, day, *_ in receipts if (at := _ordered(day))})
    for (invoice, day, _supplier, _branch), rows in receipts.items():
        await turns.rest()
        ordered = _ordered(day)
        if ordered is None:
            for index, row in rows:
                sheet.skip(sheet.source_row(index), row, "Purchase has no valid date", "الشراء بدون تاريخ صالح")
            continue
        first = rows[0][1]
        lines, left_out = _read(job, rows)
        total = sum((line.total for line in lines), Decimal("0"))
        supplier_name, branch_name = get(first, "supplier"), get(first, "branch")
        supplier = records.suppliers.get(match_key(supplier_name), NOT_THERE_YET) if supplier_name else None
        branch = records.branches.get(place_key(branch_name), NOT_THERE_YET) if branch_name else None
        stored = _stored(known, invoice, ordered.date(), supplier, branch, total) if lines else None
        if stored:
            if abs(stored["total"] - total) > SAME_AMOUNT:
                job.count("changed_invoices")
                there, here = f"{stored['total']:.3f}", f"{total:.3f}"
                sheet.skip(sheet.source_row(rows[0][0]), first,
                           f"Purchase {invoice} of {day} is already in your data for JD {there}, and this file says JD {here}. It was left as it was.",
                           f"فاتورة الشراء {whole(invoice)} بتاريخ {whole(day)} موجودة عندك بمبلغ {whole(there)} د.أ، وبهالملف {whole(here)} د.أ. ضلّت زي ما هي.")
            else:
                job.count("already_imported")
            continue
        for index, row, reason, reason_ar in left_out:
            sheet.skip(sheet.source_row(index), row, reason, reason_ar)
        supplier = await records.supplier_id(supplier_name) if supplier_name else None
        branch = await records.branch_id(branch_name) if branch_name else None
        items = await _items(job, lines, old_costs)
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
