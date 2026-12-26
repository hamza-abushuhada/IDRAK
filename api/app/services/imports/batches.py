from collections import defaultdict

from fastapi import HTTPException

from ... import db
from ...auth import Ctx
from ...cleaning.arabic import match_key
from ...cleaning.parsers import parse_phone
from .uploads import create_upload
from .values import digits, valid_barcode


def _column_values(upload: dict, field: str) -> list[str]:
    for index, header in enumerate(upload["columns"]):
        if (upload["mapping"].get(header) or {}).get("field") == field:
            return [str(row[index]).strip() for row in upload["raw_rows"] if index < len(row) and row[index] not in (None, "")]
    return []


def _column_index(upload: dict, field: str) -> int | None:
    return next((index for index, header in enumerate(upload["columns"])
                 if (upload["mapping"].get(header) or {}).get("field") == field), None)


async def build_report(batch_id: str, org_id: str) -> dict:
    uploads = await db.fetch("""select u.id,u.file_name,u.entity,u.row_count,u.columns,u.mapping,d.raw_rows
                                from uploads u join upload_data d on d.upload_id=u.id
                                where u.batch_id=$1 and u.org_id=$2 order by u.created_at""", batch_id, org_id)
    catalog_names: set[str] = set()
    sales_names: set[str] = set()
    catalog_barcodes: dict[str, set[str]] = defaultdict(set)
    customer_phones: set[str] = set()
    sales_phones: set[str] = set()
    files = []

    for upload in uploads:
        files.append({k: upload[k] for k in ("id", "file_name", "entity", "row_count")})
        names = _column_values(upload, "product")
        if upload["entity"] in ("products", "supplier_prices", "purchases"):
            catalog_names.update(match_key(v) for v in names if match_key(v))
            name_index = _column_index(upload, "product")
            barcode_index = _column_index(upload, "barcode")
            if name_index is not None and barcode_index is not None:
                for row in upload["raw_rows"]:
                    if name_index >= len(row) or barcode_index >= len(row):
                        continue
                    name, barcode = str(row[name_index] or "").strip(), str(row[barcode_index] or "").strip()
                    if name and valid_barcode(barcode):
                        catalog_barcodes[digits(barcode)].add(match_key(name))
        elif upload["entity"] == "sales":
            sales_names.update(match_key(v) for v in names if match_key(v))
            for value in _column_values(upload, "phone"):
                phone, _ = parse_phone(value)
                if phone:
                    sales_phones.add(phone)
        elif upload["entity"] == "customers":
            for value in _column_values(upload, "phone"):
                phone, _ = parse_phone(value)
                if phone:
                    customer_phones.add(phone)

    exact_products = sales_names & catalog_names
    unmatched_products = sales_names - catalog_names
    barcode_conflicts = sum(1 for names in catalog_barcodes.values() if len(names) > 1)
    warnings = []
    if sales_names and not catalog_names:
        warnings.append({"code": "missing_product_catalog", "count": len(sales_names)})
    if unmatched_products:
        warnings.append({"code": "unmatched_products", "count": len(unmatched_products)})
    if barcode_conflicts:
        warnings.append({"code": "barcode_conflicts", "count": barcode_conflicts})
    customer_matches = len(sales_phones & customer_phones)
    if sales_phones and customer_phones and customer_matches < len(sales_phones) * 0.5:
        warnings.append({"code": "low_customer_matches", "count": len(sales_phones) - customer_matches})
    unknown_files = sum(1 for upload in uploads if upload["entity"] == "unknown")
    if unknown_files:
        warnings.append({"code": "unknown_files", "count": unknown_files})

    rank = {"products": 1, "supplier_prices": 2, "purchases": 2, "customers": 3, "sales": 4, "unknown": 5}
    return {
        "files": files,
        "rows": sum(upload["row_count"] for upload in uploads),
        "recommended_order": [f["id"] for f in sorted(files, key=lambda f: rank.get(f["entity"], 5))],
        "relationships": {
            "sales_products": len(sales_names),
            "catalog_products": len(catalog_names),
            "exact_product_matches": len(exact_products),
            "unmatched_products": len(unmatched_products),
            "sales_customer_phones": len(sales_phones),
            "customer_phone_matches": customer_matches,
        },
        "review_samples": {"unmatched_products": sorted(unmatched_products)[:20]},
        "warnings": warnings,
    }


async def add_file(ctx: Ctx, batch_id: str, name: str, data: bytes):
    batch = await db.fetchrow("select status from import_batches where id=$1 and org_id=$2", batch_id, ctx.org_id)
    if not batch:
        raise HTTPException(404, "Import batch not found")
    count = await db.fetchval("select count(*) from uploads where batch_id=$1 and org_id=$2", batch_id, ctx.org_id)
    if count >= 8:
        raise HTTPException(422, "A batch supports up to 8 files")
    uploaded = await create_upload(ctx, name, data, source="batch", batch_id=batch_id)
    report = await build_report(batch_id, ctx.org_id)
    await db.execute("update import_batches set link_report=$2,updated_at=now() where id=$1", batch_id, report)
    return uploaded
