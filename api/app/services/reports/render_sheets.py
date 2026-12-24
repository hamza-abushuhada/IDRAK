"""CSV and XLSX for a report document.

Both read the SAME `Document` the screen renders, so a figure cannot differ
between the two: nothing here computes, it only writes down what the builder
already decided, with the same `format` tag choosing the decimals.

A spreadsheet keeps numbers as numbers — a report you cannot sort or sum is not
a report — and CSV defends against formula injection, because product names
come from files a merchant uploaded and a cell starting with `=` is code to
Excel.
"""

from __future__ import annotations

import csv
import io
from datetime import date, datetime

from openpyxl import Workbook
from openpyxl.styles import Alignment, Border, Font, PatternFill, Side
from openpyxl.utils import get_column_letter

from .document import Document, Section, Table, pick, raw_value, xlsx_number_format

# Excel and Sheets treat a leading one of these as the start of a formula.
_RISKY = ("=", "+", "-", "@", "\t", "\r")


def csv_safe(v) -> str:
    """A cell that spreadsheets will read as text, never as a formula.

    The value is not mangled: a leading apostrophe is the documented escape,
    and the number -5 stays -5 because it is written as a number, not text.
    """
    if v is None:
        return ""
    if isinstance(v, (int, float)):
        return str(v)
    s = str(v)
    if s and s[0] in _RISKY:
        return "'" + s
    return s


def _fmt(row: dict, col):
    """The kind of figure in this cell: a row that mixes kinds names its own."""
    return row["format"] if "format" in row and f"{col.key}_value" in row else col.fmt


def _cell(row: dict, col, locale: str):
    if _fmt(row, col) != col.fmt:       # worded for the screen, kept as a number for a spreadsheet
        return raw_value(row[f"{col.key}_value"], row["format"])
    v = row.get(col.key)
    if isinstance(v, dict) and ("en" in v or "ar" in v):
        return pick(v, locale)
    if isinstance(v, (date, datetime)):
        return v.isoformat()
    return raw_value(v, col.fmt)


def _tables(doc: Document) -> list[tuple[Section, Table]]:
    return [(s, s.table) for s in doc.sections if s.table]


# ── CSV ──────────────────────────────────────────────────────────────────────

def to_csv(doc: Document, locale: str = "en") -> bytes:
    """One file holding the report's header, its KPIs and every detail table.

    UTF-8 with a BOM: without it Excel on Windows opens Arabic as mojibake, and
    a report nobody can read is not an export.
    """
    buf = io.StringIO(newline="")
    w = csv.writer(buf, lineterminator="\r\n")
    org = doc.org
    w.writerow([csv_safe(pick(doc.title, locale))])
    w.writerow([csv_safe(pick({"en": org.get("name") or "", "ar": org.get("name_ar") or org.get("name") or ""}, locale))])
    p, c = doc.filters["period"], doc.filters["compare"]
    w.writerow(["Period / الفترة", csv_safe(f"{p['start']} .. {p['end']}"), csv_safe(pick(p["label"], locale))])
    if doc.filters.get("branch"):
        b = doc.filters["branch"]
        w.writerow(["Branch / الفرع", csv_safe(pick({"en": b.get("name") or "", "ar": b.get("name_ar") or b.get("name") or ""}, locale))])
    else:
        w.writerow(["Branch / الفرع", "All branches / كل الفروع"])
    if c.get("start"):
        w.writerow(["Compared with / المقارنة", csv_safe(f"{c['start']} .. {c['end']}")])
    w.writerow(["Generated / أُعدّ في", csv_safe(doc.generated_at)])
    w.writerow(["Currency / العملة", csv_safe(doc.currency)])
    w.writerow([])

    w.writerow([csv_safe("Key figures / المؤشرات")])
    w.writerow(["Measure / المؤشر", "Value / القيمة", "Change % / التغير"])
    for k in doc.kpis:
        # The figure goes in as a NUMBER, exactly as the detail tables below do
        # and as the workbook does, so the file can be summed and so no
        # precision is lost to the rounding the screen uses for reading. The
        # currency is named once in the header block above.
        value = (pick(k.unavailable, locale) if k.unavailable is not None
                 else raw_value(k.value, k.fmt))
        # The delta goes through as a number, not a string: csv_safe would
        # otherwise escape "-3.2" as a formula and leave a stray apostrophe.
        w.writerow([csv_safe(pick(k.label, locale)), csv_safe(value),
                    "" if k.delta is None else csv_safe(k.delta)])
    w.writerow([])

    for section, table in _tables(doc):
        w.writerow([csv_safe(pick(section.title, locale))])
        if section.note:
            w.writerow([csv_safe(pick(section.note, locale))])
        w.writerow([csv_safe(pick(col.label, locale)) for col in table.columns])
        for row in table.rows:
            w.writerow([csv_safe(_cell(row, col, locale)) for col in table.columns])
        if table.page_size and table.total and table.total > len(table.rows):
            w.writerow([csv_safe(f"Showing rows {(table.page - 1) * table.page_size + 1}"
                                 f"–{(table.page - 1) * table.page_size + len(table.rows)} of {table.total}")])
        w.writerow([])

    if doc.unavailable:
        w.writerow([csv_safe("Not available from this data / غير متوفر من هذه البيانات")])
        for u in doc.unavailable:
            w.writerow([csv_safe(pick(u["metric"], locale)), csv_safe(pick(u["why"], locale))])
        w.writerow([])
    if doc.notes:
        w.writerow([csv_safe("Notes / ملاحظات")])
        for n in doc.notes:
            w.writerow([csv_safe(pick(n, locale))])

    return b"\xef\xbb\xbf" + buf.getvalue().encode("utf-8")


# ── XLSX ─────────────────────────────────────────────────────────────────────

_HEAD_FILL = PatternFill("solid", fgColor="2B211B")
_HEAD_FONT = Font(color="FFFCF7", bold=True, size=11)
_TITLE_FONT = Font(bold=True, size=15, color="2B211B")
_LABEL_FONT = Font(color="8A786A", size=10)
_THIN = Side(style="thin", color="E2D6C3")
_BORDER = Border(bottom=_THIN)


def _sheet_name(used: set[str], raw: str) -> str:
    """Excel: 31 characters, and none of : \\ / ? * [ ]."""
    clean = "".join(ch for ch in raw if ch not in ':\\/?*[]')[:31].strip() or "Sheet"
    name, i = clean, 2
    while name.lower() in used:
        suffix = f" {i}"
        name = clean[: 31 - len(suffix)] + suffix
        i += 1
    used.add(name.lower())
    return name


def to_xlsx(doc: Document, locale: str = "en") -> bytes:
    wb = Workbook()
    used: set[str] = set()
    ws = wb.active
    ws.title = _sheet_name(used, "Summary" if locale != "ar" else "الملخص")
    rtl = locale == "ar"
    ws.sheet_view.rightToLeft = rtl

    org = doc.org
    org_name = (org.get("name_ar") or org.get("name")) if rtl else (org.get("name") or org.get("name_ar"))
    r = 1
    ws.cell(r, 1, pick(doc.title, locale)).font = _TITLE_FONT
    r += 1
    ws.cell(r, 1, org_name or "")
    r += 2

    p, c = doc.filters["period"], doc.filters["compare"]
    meta = [
        ("Period / الفترة", f"{p['start']} .. {p['end']} ({pick(p['label'], locale)})"),
        ("Branch / الفرع", _branch_label(doc, locale)),
        ("Comparison / المقارنة", f"{c['start']} .. {c['end']}" if c.get("start") else pick(c["label"], locale)),
        ("Generated / أُعدّ في", doc.generated_at),
        ("Currency / العملة", doc.currency),
    ]
    for label, value in meta:
        ws.cell(r, 1, label).font = _LABEL_FONT
        ws.cell(r, 2, value)
        r += 1
    r += 1

    if doc.summary:
        ws.cell(r, 1, "Executive summary / الملخص التنفيذي").font = _HEAD_FONT
        ws.cell(r, 1).fill = _HEAD_FILL
        r += 1
        for s in doc.summary:
            ws.cell(r, 1, pick(s, locale)).alignment = Alignment(wrap_text=True, horizontal="right" if rtl else "left")
            r += 1
        r += 1

    ws.cell(r, 1, "Measure / المؤشر").font = _HEAD_FONT
    ws.cell(r, 1).fill = _HEAD_FILL
    ws.cell(r, 2, "Value / القيمة").font = _HEAD_FONT
    ws.cell(r, 2).fill = _HEAD_FILL
    ws.cell(r, 3, "Change % / التغير").font = _HEAD_FONT
    ws.cell(r, 3).fill = _HEAD_FILL
    r += 1
    for k in doc.kpis:
        ws.cell(r, 1, pick(k.label, locale))
        if k.unavailable is not None or k.value is None:
            ws.cell(r, 2, pick(k.unavailable, locale) if k.unavailable else "—")
        else:
            cell = ws.cell(r, 2, raw_value(k.value, k.fmt))
            nf = xlsx_number_format(k.fmt)
            if nf:
                cell.number_format = nf
        if k.delta is not None:
            ws.cell(r, 3, k.delta).number_format = '#,##0.0"%"'
        if k.note:
            ws.cell(r, 4, pick(k.note, locale)).font = _LABEL_FONT
        r += 1
    r += 1

    if doc.unavailable:
        ws.cell(r, 1, "Not available from this data / غير متوفر من هذه البيانات").font = _HEAD_FONT
        ws.cell(r, 1).fill = _HEAD_FILL
        r += 1
        for u in doc.unavailable:
            ws.cell(r, 1, pick(u["metric"], locale))
            ws.cell(r, 2, pick(u["why"], locale)).alignment = Alignment(wrap_text=True)
            r += 1
        r += 1
    for n in doc.notes:
        ws.cell(r, 1, pick(n, locale)).font = _LABEL_FONT
        r += 1

    ws.column_dimensions["A"].width = 38
    ws.column_dimensions["B"].width = 46
    ws.column_dimensions["C"].width = 14
    ws.column_dimensions["D"].width = 40

    for section, table in _tables(doc):
        sh = wb.create_sheet(_sheet_name(used, pick(section.title, locale)))
        sh.sheet_view.rightToLeft = rtl
        row = 1
        sh.cell(row, 1, pick(section.title, locale)).font = _TITLE_FONT
        row += 1
        sh.cell(row, 1, f"{pick(doc.title, locale)} · {p['start']} .. {p['end']} · {_branch_label(doc, locale)}").font = _LABEL_FONT
        row += 1
        if section.note:
            sh.cell(row, 1, pick(section.note, locale)).font = _LABEL_FONT
            row += 1
        row += 1

        header_row = row
        for ci, col in enumerate(table.columns, start=1):
            cell = sh.cell(row, ci, pick(col.label, locale))
            cell.font = _HEAD_FONT
            cell.fill = _HEAD_FILL
            cell.alignment = Alignment(horizontal="center", wrap_text=True)
        row += 1
        for data in table.rows:
            for ci, col in enumerate(table.columns, start=1):
                v = _cell(data, col, locale)
                fmt = _fmt(data, col)
                cell = sh.cell(row, ci, raw_value(v, fmt))
                nf = xlsx_number_format(fmt, col.decimals)
                if nf and isinstance(cell.value, (int, float)):
                    cell.number_format = nf
                cell.border = _BORDER
                if fmt in ("text", "date"):
                    cell.alignment = Alignment(horizontal="right" if rtl else "left")
            row += 1
        if table.totals_row:
            for ci, col in enumerate(table.columns, start=1):
                v = _cell(table.totals_row, col, locale)
                cell = sh.cell(row, ci, raw_value(v, col.fmt))
                cell.font = Font(bold=True)
                nf = xlsx_number_format(col.fmt, col.decimals)
                if nf and isinstance(cell.value, (int, float)):
                    cell.number_format = nf
            row += 1

        sh.freeze_panes = sh.cell(header_row + 1, 1)
        sh.auto_filter.ref = f"A{header_row}:{get_column_letter(len(table.columns))}{row - 1}"
        for ci, col in enumerate(table.columns, start=1):
            width = 34 if col.fmt == "text" else 16
            sh.column_dimensions[get_column_letter(ci)].width = width

    out = io.BytesIO()
    wb.save(out)
    return out.getvalue()


def _branch_label(doc: Document, locale: str) -> str:
    b = doc.filters.get("branch")
    if not b:
        return "All branches" if locale != "ar" else "كل الفروع"
    return (b.get("name_ar") or b.get("name")) if locale == "ar" else (b.get("name") or b.get("name_ar")) or ""
