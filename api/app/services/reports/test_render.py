"""Ten reports, four ways to read them — and all four must say the same thing.

These run with no database: `samples.synthetic_business()` stands in for the
query layer, so the REAL builders, the REAL filter resolution and the REAL PDF,
workbook and CSV renderers run end to end over invented rows.

What that proves is the part the figures cannot vary: that every report builds
and renders in both languages, that a workbook carries numbers as numbers, that
a CSV cannot smuggle a formula into someone's Excel, and above all that the
value in a file is the value on the screen. Whether the FIGURES are right is a
question about SQL, and it is answered in `test_reports_integration.py`
against a real PostgreSQL.
"""

from __future__ import annotations

import asyncio
import csv
import datetime as dt
import io
import unittest
import zipfile
from unittest import mock

from . import builders as B
from . import document as D
from . import filters as F
from . import registry as REG
from . import render_pdf, render_sheets
from .samples import empty_business, synthetic_business

LOCALES = ("en", "ar")


def build(report_id: str, *, period="last_30", compare="previous", page=1,
          granularity="day", stock_view="all") -> D.Document:
    async def go():
        f = await F.resolve("sample-org", preset=period, compare=compare)
        return await B.BUILDERS[report_id]("sample-org", f, page=page,
                                           granularity=granularity, stock_view=stock_view)
    return asyncio.run(go())


def all_docs() -> dict[str, D.Document]:
    return {rid: build(rid) for rid in B.BUILDERS}


def cells(doc: D.Document):
    """Every table cell in the document, as (table title, column, raw, formatted)."""
    for s in doc.sections:
        if not s.table:
            continue
        for row in s.table.rows:
            for col in s.table.columns:
                yield s.title, col, row.get(col.key)


class Catalogue(unittest.TestCase):
    def test_the_ten_reports_are_registered_and_buildable(self):
        self.assertEqual(len(REG.SPECS), 10)
        self.assertEqual({s.id for s in REG.SPECS}, set(B.BUILDERS))

    def test_every_card_is_bilingual_and_carries_an_icon(self):
        for s in REG.SPECS:
            card = s.card()
            for key in ("title", "blurb"):
                self.assertTrue(card[key]["en"] and card[key]["ar"], f"{s.id}/{key}")
            self.assertTrue(card["icon"], s.id)

    def test_snapshot_reports_do_not_claim_to_be_period_scoped(self):
        """Stock on hand and leak estimates are "now", not "the last 30 days"."""
        snapshots = {s.id for s in REG.SPECS if not s.period_scoped}
        self.assertEqual(snapshots, {"inventory", "money_leaks"})


class EveryReportBuilds(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.ctx = synthetic_business()
        cls.ctx.__enter__()
        cls.docs = all_docs()

    @classmethod
    def tearDownClass(cls):
        cls.ctx.__exit__(None, None, None)

    def test_each_report_names_itself_the_business_and_the_dates(self):
        for rid, doc in self.docs.items():
            with self.subTest(rid):
                j = doc.as_json()
                self.assertEqual(j["report"], rid)
                self.assertTrue(j["title"]["en"] and j["title"]["ar"])
                self.assertTrue(j["org"]["name"])
                self.assertTrue(j["filters"]["period"]["start"] <= j["filters"]["period"]["end"])
                self.assertTrue(j["generated_at"])

    def test_each_report_has_a_summary_in_both_languages(self):
        for rid, doc in self.docs.items():
            with self.subTest(rid):
                self.assertTrue(doc.summary, rid)
                for para in doc.summary:
                    self.assertTrue(para["en"].strip() and para["ar"].strip())

    def test_each_report_carries_indicators_and_at_least_one_section(self):
        for rid, doc in self.docs.items():
            with self.subTest(rid):
                self.assertTrue(doc.kpis, rid)
                self.assertTrue(doc.sections, rid)

    def test_every_label_in_a_document_is_bilingual(self):
        """One missing Arabic string is a page that silently falls back to English."""
        for rid, doc in self.docs.items():
            with self.subTest(rid):
                for k in doc.kpis:
                    self.assertTrue(k.label["ar"].strip(), f"{rid}: kpi {k.key}")
                for s in doc.sections:
                    self.assertTrue(s.title["ar"].strip(), f"{rid}: section {s.key}")
                    for c in (s.table.columns if s.table else []):
                        self.assertTrue(c.label["ar"].strip(), f"{rid}: column {c.key}")

    def test_an_unavailable_indicator_shows_a_reason_and_never_a_zero(self):
        """The spec's rule, enforced structurally: no invented value."""
        seen = 0
        for rid, doc in self.docs.items():
            for k in doc.kpis:
                if k.unavailable:
                    seen += 1
                    self.assertIsNone(k.value, f"{rid}: {k.key} both unavailable and valued")
                    self.assertTrue(k.unavailable["ar"].strip())
            for u in doc.unavailable:
                seen += 1
                self.assertTrue(u["metric"]["en"] and u["why"]["ar"], rid)
        self.assertGreater(seen, 0, "no report declared anything unavailable — suspicious")

    def test_profitability_never_calls_gross_profit_a_net_profit(self):
        doc = self.docs["profitability"]
        what = " ".join(u["metric"]["en"].lower() for u in doc.unavailable)
        self.assertIn("net profit", what,
                      "profitability must say that accounting net profit is not available")
        for k in doc.kpis:
            if "net profit" in k.label["en"].lower():
                self.assertTrue(k.unavailable, "a net-profit KPI must be marked unavailable")

    def test_money_leaks_keeps_tied_up_capital_out_of_the_losses(self):
        doc = self.docs["money_leaks"]
        keys = {k.key: k for k in doc.kpis}
        self.assertIn("tied_up", keys)
        self.assertIn("measured", keys)
        self.assertNotEqual(keys["tied_up"].value, keys["measured"].value)
        # The disabled shrinkage estimate must not reappear under any name.
        text = (" ".join(p["en"].lower() for p in doc.summary)
                + " ".join(k.label["en"].lower() for k in doc.kpis))
        self.assertNotIn("shrinkage", text)

    def test_finding_tables_name_their_rows_and_their_branch_in_both_languages(self):
        """An employee or a supplier is not a "Product", and an Arabic table does not name branches in English."""
        from app.services.reports import builders as B
        row = {"name": "Omar", "name_ar": "عمر", "branch": "Khalda", "branch_ar": "خلدا", "pct": 9.0}
        for kind, head in {"cashier_anomaly": "Employee", "supplier_price": "Supplier", "stockout": "Product"}.items():
            with self.subTest(kind):
                table = B._leak_table({"kind": kind, "items": [row]})
                self.assertEqual([c.label["en"] for c in table.columns], [head, "Branch", "Increase"])
                self.assertEqual(table.rows[0]["branch"], {"en": "Khalda", "ar": "خلدا"})

    def test_a_returns_finding_has_no_raw_column_names(self):
        from app.services.reports import builders as B
        table = B._leak_table({"kind": "returns", "items": [{"id": "p", "name": "A", "name_ar": None, "qty": 2, "refunded": 3.0, "profit_lost": 1.0}]})
        self.assertEqual([c.label["en"] for c in table.columns], ["Product", "Returned", "Refunded", "Profit lost"])

    def test_inventory_says_its_stock_figures_are_a_snapshot(self):
        doc = self.docs["inventory"]
        what = " ".join(u["metric"]["en"].lower() for u in doc.unavailable)
        self.assertIn("historical", what)

    def test_customers_separates_anonymous_sales_from_known_customers(self):
        keys = {k.key for k in self.docs["customers"].kpis}
        self.assertTrue({"known", "anon_share"} <= keys, keys)

    def test_channel_rows_add_back_up_to_net_sales(self):
        """Every counted sale sits in exactly one channel and in exactly one source.

        The report tells the reader so in a note, and the shares are computed
        against that total, so the arithmetic has to hold.
        """
        doc = self.docs["sales_channels"]
        net = next(k.value for k in doc.kpis if k.key == "net_sales")
        for key in ("channels", "sources"):
            table = next(s.table for s in doc.sections if s.key == key)
            rev = next(c for c in table.columns if c.key == "revenue")
            total = sum(r[rev.key] or 0 for r in table.rows)
            self.assertAlmostEqual(total, net, places=2, msg=f"{key} does not reconcile")
            shares = sum(r["share"] or 0 for r in table.rows)
            self.assertAlmostEqual(shares, 100.0, places=0, msg=f"{key} shares do not total 100%")

    def test_no_share_of_the_business_can_exceed_the_business(self):
        for rid, doc in self.docs.items():
            for k in doc.kpis:
                if k.fmt == "pct" and "share" in k.key and k.value is not None:
                    with self.subTest(f"{rid}/{k.key}"):
                        self.assertLessEqual(k.value, 100.0)
                        self.assertGreaterEqual(k.value, 0.0)

    def test_a_table_page_declares_its_own_size(self):
        """The screen pages; a file does not. Both have to say which they are."""
        paged = [s.table for d in self.docs.values() for s in d.sections
                 if s.table and s.table.page_size]
        self.assertTrue(paged)
        for t in paged:
            self.assertLessEqual(len(t.rows), t.page_size)
            self.assertIsNotNone(t.total)


class Formatting(unittest.TestCase):
    def test_nothing_missing_is_ever_printed_as_zero(self):
        for fmt in ("money", "int", "num", "pct", "qty", "date", "text"):
            for loc in LOCALES:
                self.assertEqual(D.fmt_value(None, fmt, loc), "—", f"{fmt}/{loc}")

    def test_a_real_zero_still_prints_as_zero(self):
        """A branch that sold nothing sold zero — that is a fact, not a gap."""
        self.assertIn("0", D.fmt_value(0, "money", "en"))
        self.assertEqual(D.fmt_value(0, "int", "en"), "0")

    def test_money_keeps_fils_on_small_amounts_and_drops_them_on_large(self):
        self.assertEqual(D.money_decimals(0.375), 3)
        self.assertEqual(D.money_decimals(249.5), 1)
        self.assertEqual(D.money_decimals(18420.0), 0)

    def test_a_margin_is_printed_without_a_plus_sign(self):
        """A 23% margin is a level, not a change: only deltas carry a sign."""
        self.assertEqual(D.fmt_value(23.6, "pct", "en"), "23.6%")
        # A real minus sign (U+2212), not a hyphen: it lines up with digits.
        self.assertEqual(D.fmt_value(-4.2, "pct", "en"), "\u22124.2%")

    def test_the_currency_is_named_in_both_languages(self):
        self.assertIn("JD", D.fmt_value(100, "money", "en"))
        self.assertIn("د.أ", D.fmt_value(100, "money", "ar"))

    def test_raw_values_stay_numbers_for_the_workbook(self):
        self.assertEqual(D.raw_value(1234.5, "money"), 1234.5)
        self.assertEqual(D.raw_value(None, "money"), None)
        self.assertIsInstance(D.raw_value(7, "int"), int)
        self.assertIsInstance(D.raw_value(7, "money"), float)
        self.assertEqual(D.raw_value("Labneh", "text"), "Labneh")


class Exports(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.ctx = synthetic_business()
        cls.ctx.__enter__()
        cls.docs = all_docs()

    @classmethod
    def tearDownClass(cls):
        cls.ctx.__exit__(None, None, None)

    def test_every_report_produces_a_pdf_in_both_languages(self):
        for rid, doc in self.docs.items():
            for loc in LOCALES:
                with self.subTest(f"{rid}/{loc}"):
                    blob = render_pdf.to_pdf(doc, loc)
                    self.assertTrue(blob.startswith(b"%PDF-"))
                    self.assertGreater(len(blob), 8000, "suspiciously empty PDF")

    def test_no_indicator_text_runs_out_of_its_box(self):
        """A long note used to print on one line, across the box beside it."""
        cell = render_pdf.ReportPDF.cell
        wide = []

        def measured(pdf, w=None, h=None, text="", *a, **k):
            if w and text and pdf.get_string_width(text) > w:
                wide.append(text)
            return cell(pdf, w, h, text, *a, **k)

        for rid, doc in self.docs.items():
            for loc in LOCALES:
                pdf = render_pdf.ReportPDF(doc, loc)
                pdf.add_page()
                with mock.patch.object(render_pdf.ReportPDF, "cell", measured):
                    pdf.kpi_grid()
        self.assertEqual(wide, [])

    def test_a_heading_stays_with_the_table_it_names(self):
        section = next(s for s in self.docs["money_leaks"].sections
                       if s.table and s.table.rows and not (s.note or s.chart or s.findings))
        for loc in LOCALES:
            for room in range(12, 60, 4):          # whatever is left of the page
                pdf = render_pdf.ReportPDF(self.docs["money_leaks"], loc)
                pdf.add_page()
                pdf.set_y(render_pdf.A4_H - 20 - room)
                seen = []
                table = pdf.table
                with mock.patch.object(pdf, "multi_cell", side_effect=lambda *a, _m=pdf.multi_cell, **k: (seen.append(pdf.page_no()), _m(*a, **k))[1]), \
                     mock.patch.object(pdf, "table", side_effect=lambda *a, **k: (seen.append(pdf.page_no()), table(*a, **k))[1]):
                    render_pdf._section(pdf, section)
                self.assertEqual(seen[0], seen[1], f"{loc}, {room} mm left")

    def test_a_pdf_numbers_its_pages_rather_than_printing_the_alias(self):
        """fpdf's {nb} alias cannot survive text shaping, so we count pages ourselves."""
        for loc in LOCALES:
            blob = render_pdf.to_pdf(self.docs["business_overview"], loc)
            self.assertNotIn(b"{nb}", blob)

    def test_every_report_produces_a_real_workbook(self):
        for rid, doc in self.docs.items():
            for loc in LOCALES:
                with self.subTest(f"{rid}/{loc}"):
                    blob = render_sheets.to_xlsx(doc, loc)
                    z = zipfile.ZipFile(io.BytesIO(blob))
                    self.assertIn("xl/workbook.xml", z.namelist())

    def test_a_workbook_has_a_summary_sheet_and_one_sheet_per_table(self):
        import openpyxl
        for rid, doc in self.docs.items():
            with self.subTest(rid):
                wb = openpyxl.load_workbook(io.BytesIO(render_sheets.to_xlsx(doc, "en")))
                tables = [s for s in doc.sections if s.table and s.table.rows]
                self.assertEqual(len(wb.sheetnames), 1 + len(tables), wb.sheetnames)

    def test_a_workbook_keeps_figures_as_numbers_a_merchant_can_total(self):
        import openpyxl
        wb = openpyxl.load_workbook(io.BytesIO(render_sheets.to_xlsx(self.docs["profitability"], "en")))
        ws = wb[wb.sheetnames[1]]
        numeric = 0
        for row in ws.iter_rows(min_row=ws.freeze_panes and 5 or 2):
            for cell in row:
                if isinstance(cell.value, (int, float)):
                    numeric += 1
                    self.assertNotEqual(cell.number_format, "General",
                                        f"{cell.coordinate} is a bare number with no format")
        self.assertGreater(numeric, 10, "a profitability sheet with no numbers in it")

    def test_an_arabic_workbook_opens_right_to_left(self):
        import openpyxl
        wb = openpyxl.load_workbook(io.BytesIO(render_sheets.to_xlsx(self.docs["sales_performance"], "ar")))
        for name in wb.sheetnames:
            self.assertTrue(wb[name].sheet_view.rightToLeft, name)
        en = openpyxl.load_workbook(io.BytesIO(render_sheets.to_xlsx(self.docs["sales_performance"], "en")))
        self.assertFalse(en[en.sheetnames[0]].sheet_view.rightToLeft)

    def test_every_report_produces_a_csv_excel_opens_as_arabic(self):
        for rid, doc in self.docs.items():
            for loc in LOCALES:
                with self.subTest(f"{rid}/{loc}"):
                    blob = render_sheets.to_csv(doc, loc)
                    self.assertTrue(blob.startswith(b"\xef\xbb\xbf"), "missing UTF-8 BOM")
                    blob.decode("utf-8")       # raises if we wrote anything else
        ar = render_sheets.to_csv(self.docs["customers"], "ar").decode("utf-8-sig")
        self.assertRegex(ar, r"[\u0600-\u06FF]")

    def test_the_comparison_is_numbers_in_a_spreadsheet_and_to_the_fils(self):
        """It was written as the screen words it: "JD 116.6", which cannot be summed and drops two decimals."""
        from openpyxl import load_workbook
        doc = build("sales_performance")
        want = {pick["label"]["en"]: pick for s in doc.sections if s.key == "comparison" for pick in s.table.rows}
        self.assertEqual(len(want), 9)
        wb = load_workbook(io.BytesIO(render_sheets.to_xlsx(doc, "en")))
        got = {r[0].value: r for r in wb["Period comparison"].iter_rows() if r[0].value in want}
        text = render_sheets.to_csv(doc, "en").decode("utf-8-sig").split("Period comparison", 1)[1]
        lines = {r[0]: r for r in csv.reader(io.StringIO(text)) if r and r[0] in want}
        for name, row in want.items():
            for i, key in ((1, "current_value"), (2, "previous_value")):
                with self.subTest(row=name, column=key):
                    exact = round(float(row[key]), 3)
                    self.assertIsInstance(got[name][i].value, (int, float))
                    self.assertAlmostEqual(got[name][i].value, exact, places=3)
                    self.assertAlmostEqual(float(lines[name][i]), exact, places=3)
                    self.assertEqual(got[name][i].number_format, "#,##0" if name == "Receipts" else "#,##0.000")

    def test_the_csv_names_its_columns_in_arabic_too(self):
        self.assertIn("Measure / المؤشر,Value / القيمة,Change % / التغير",
                      render_sheets.to_csv(self.docs["sales_performance"], "ar").decode("utf-8-sig"))

    def test_dates_in_an_arabic_note_read_as_written(self):
        note = "مقارنة بـ 2026-10-20 – 2026-11-18."
        self.assertEqual(render_pdf.ltr_dates(note, True), "مقارنة بـ \u20662026-10-20 – 2026-11-18\u2069.")
        self.assertEqual(render_pdf.ltr_dates(note, False), note)

    def test_a_minus_stays_in_front_of_its_number_in_arabic(self):
        self.assertEqual(render_pdf.shown(-86.6, "pct", "ar"), "\u2066−86.6%\u2069")
        self.assertTrue(render_pdf.shown(-0.007, "money", "ar").startswith("\u2066-0.007\u2069 "))
        self.assertEqual(render_pdf.shown(-86.6, "pct", "en"), "−86.6%")
        self.assertEqual(render_pdf.shown(12.5, "pct", "ar"), "12.5%")
        self.assertEqual(render_pdf.signed("Dates 500g - 2", True), "Dates 500g - 2")

    def test_one_day_is_not_one_days(self):
        self.assertEqual([B._ar_days(n) for n in (1, 2, 3, 10, 11, 30, 101, 103, 365)],
                         ["يوم واحد", "يومين", "3 أيام", "10 أيام", "11 يوماً", "30 يوماً", "101 يوم", "103 أيام", "365 يوماً"])
        one, thirty = build("sales_performance", period="today"), build("sales_performance")
        self.assertTrue(one.summary[0]["en"].endswith("over 1 day.") and one.summary[0]["ar"].endswith("خلال يوم واحد."))
        self.assertTrue(thirty.summary[0]["en"].endswith("over 30 days.") and thirty.summary[0]["ar"].endswith("خلال 30 يوماً."))

    def test_a_csv_cannot_carry_a_formula_into_a_spreadsheet(self):
        for danger in ("=cmd|'/c calc'!A1", "+1+1", "-1+1", "@SUM(A1)", "\tx", "\rx"):
            safe = render_sheets.csv_safe(danger)
            self.assertTrue(safe.startswith("'"), danger)
        for ordinary in ("Labneh 500g", "لبنة 500 غرام", "1,240.500", ""):
            self.assertEqual(render_sheets.csv_safe(ordinary), ordinary)

    def test_a_negative_number_is_still_a_number_in_the_csv(self):
        """Escaping a leading minus would turn −12.4% into text; numbers pass through."""
        self.assertEqual(render_sheets.csv_safe(-12.4), "-12.4")
        self.assertEqual(render_sheets.csv_safe(-0.0), "-0.0")

    def test_the_csv_repeats_the_period_the_report_covers(self):
        doc = self.docs["sales_performance"]
        text = render_sheets.to_csv(doc, "en").decode("utf-8-sig")
        period = doc.filters["period"]
        self.assertIn(period["start"], text)
        self.assertIn(period["end"], text)
        self.assertIn(period["label"]["en"], text)

    def test_the_file_says_the_same_as_the_screen(self):
        """The claim the whole centre rests on, checked value by value.

        Every detail-table cell the API would hand the web app has to appear in
        the CSV the API builds from the same document. One builder, four
        renderers, nothing recomputed anywhere.
        """
        for rid, doc in self.docs.items():
            with self.subTest(rid):
                text = render_sheets.to_csv(doc, "en").decode("utf-8-sig")
                rows = {tuple(r) for r in csv.reader(io.StringIO(text))}
                flat = {c for row in rows for c in row}
                checked = 0
                # A row that mixes kinds of figure is worded on screen and a number in
                # the file: worded the same way, that number has to be the screen's.
                for row in (r for sec in doc.sections if sec.table for r in sec.table.rows if "format" in r):
                    for key in ("current", "previous"):
                        exact = D.raw_value(row[f"{key}_value"], row["format"])
                        self.assertIn(str(exact), flat, f"{rid}: {row['label']['en']}")
                        self.assertEqual(D.fmt_value(exact, row["format"], "en"), row[key]["en"])
                for _title, col, raw in cells(doc):
                    if isinstance(raw, dict) and col.key in ("current", "previous"):
                        continue
                    shown = D.fmt_value(raw, col.fmt, "en") if not isinstance(raw, dict) \
                        else raw.get("en", "")
                    if shown in ("—", ""):
                        continue
                    # To the fils, the way the money is stored; not a division's leftovers.
                    expected = D.raw_value(raw, col.fmt) if isinstance(raw, (int, float)) else shown
                    self.assertIn(str(expected) if not isinstance(raw, dict) else shown, flat,
                                  f"{rid}: {col.key}={shown!r} is on screen but not in the file")
                    checked += 1
                self.assertGreater(checked, 0, f"{rid}: nothing compared")

    def test_the_indicators_in_the_file_are_the_indicators_on_the_screen(self):
        for rid, doc in self.docs.items():
            with self.subTest(rid):
                text = render_sheets.to_csv(doc, "en").decode("utf-8-sig")
                for k in doc.kpis:
                    if k.unavailable:
                        self.assertIn(k.unavailable["en"], text, f"{rid}: {k.key}")
                    elif k.value is not None:
                        self.assertIn(str(D.raw_value(k.value, k.fmt)), text, f"{rid}: {k.key}")


class Pagination(unittest.TestCase):
    def test_asking_past_the_last_page_returns_no_rows_rather_than_the_first(self):
        with synthetic_business():
            doc = build("profitability", page=99)
        paged = [s.table for s in doc.sections if s.table and s.table.page_size]
        self.assertTrue(paged)
        self.assertEqual(paged[0].rows, [])

    def test_a_later_page_shows_different_rows(self):
        with synthetic_business():
            first = build("inventory", page=1)
            second = build("inventory", page=2)
        a = [s.table for s in first.sections if s.table and s.table.page_size][0]
        b = [s.table for s in second.sections if s.table and s.table.page_size][0]
        self.assertNotEqual(a.rows, b.rows)


class WithoutData(unittest.TestCase):
    """A shop with nothing in it still gets a readable report, not a crash."""

    @classmethod
    def setUpClass(cls):
        cls.ctx = empty_business()
        cls.ctx.__enter__()
        cls.docs = all_docs()

    @classmethod
    def tearDownClass(cls):
        cls.ctx.__exit__(None, None, None)

    def test_every_report_builds_and_renders_on_an_empty_business(self):
        for rid, doc in self.docs.items():
            with self.subTest(rid):
                self.assertTrue(doc.summary, rid)
                self.assertTrue(render_pdf.to_pdf(doc, "ar").startswith(b"%PDF-"))
                render_sheets.to_xlsx(doc, "ar")
                render_sheets.to_csv(doc, "ar")

    def test_nothing_is_invented_to_fill_the_gap(self):
        """With no rows behind it, a figure is either absent or an honest zero."""
        for rid, doc in self.docs.items():
            with self.subTest(rid):
                for k in doc.kpis:
                    if k.value is not None:
                        self.assertIn(k.value, (0, 0.0),
                                      f"{rid}: {k.key} = {k.value} out of thin air")

    def test_an_empty_business_is_told_so_rather_than_shown_blank_tables(self):
        for rid, doc in self.docs.items():
            with self.subTest(rid):
                said = " ".join(p["en"].lower() for p in doc.summary)
                self.assertTrue(said.strip(), rid)
                for s in doc.sections:
                    self.assertFalse(s.is_empty, f"{rid}: {s.key} is a heading with nothing under it")


def _ret(v):
    async def go():
        return v
    return go()

if __name__ == "__main__":
    unittest.main()
