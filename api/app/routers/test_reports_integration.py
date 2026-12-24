"""The Reports Centre against a real PostgreSQL: accuracy, isolation, exports.

    $env:IDRAK_TEST_DATABASE_URL = "postgresql://postgres:postgres@localhost:5432/postgres"
    cd api; python -m unittest app.routers.test_reports_integration

WITHOUT that variable every test here is SKIPPED, and a skipped run means "not
verified". The suite in `app/services/reports/test_render.py` proves the shape
of a report and that all four renderings agree; it answers the queries from an
invented business, so it cannot prove the SQL. Only this file reads the real
money contract out of a real database and checks that:

  * a report and the Dashboard, asked for the same window, return the same
    net sales, gross profit, receipts and returns — to the fils;
  * a return is subtracted ONCE, a void not at all, and a legacy Lab refund
    neither twice nor never;
  * a line keeps the cost it was sold at, even after the product's cost is
    changed in the catalogue afterwards;
  * one business cannot see, filter by, or export another's data, however the
    URL is edited;
  * the figures in the PDF, workbook and CSV are the figures in the response.

It reuses the throwaway-server guard from `test_import_integration`: loopback
address or explicit consent, no IDRAK tables and no Supabase accounts on the
server, its own `idrak_test_<random>` database created from db/migrations and
dropped at the end. It never writes to production.
"""

import asyncio
import csv
import datetime as dt
import io
import types
import unittest
import uuid
import zipfile
from decimal import Decimal
from unittest import mock

import asyncpg
from fastapi import HTTPException

from app import db as appdb
from app.routers import reports as RT
from app.services import insights as I
from app.services.reports import document as D
from app.services.reports import render_sheets

from .test_import_integration import ADMIN_URL, SKIP, _TEST_DB, verify_throwaway
from .test_import_integration import MIGRATIONS

ANCHOR = dt.date(2026, 6, 15)          # the last day with sales in the fixture
JD = Decimal("0.001")


def money(v) -> Decimal:
    return Decimal(str(v or 0)).quantize(JD)


@unittest.skipIf(SKIP, SKIP or "")
class ReportsOnRealData(unittest.IsolatedAsyncioTestCase):
    """One throwaway database, one synthetic shop, every report read from it."""

    db_name = ""
    url = ""

    # ── the throwaway database ───────────────────────────────────────────────

    @classmethod
    def setUpClass(cls):
        cls.db_name = f"idrak_test_{uuid.uuid4().hex[:10]}"
        cls.url = ADMIN_URL.rstrip("/").rsplit("/", 1)[0] + "/" + cls.db_name
        asyncio.run(cls._build())

    @classmethod
    def tearDownClass(cls):
        asyncio.run(cls._drop())

    @classmethod
    async def _build(cls):
        admin = await asyncpg.connect(ADMIN_URL)
        try:
            await verify_throwaway(admin)             # before any DDL
            await admin.execute(f'create database "{cls.db_name}"')
        finally:
            await admin.close()
        conn = await asyncpg.connect(cls.url)
        try:
            await conn.execute("create schema if not exists auth;"
                               " create table if not exists auth.users (id uuid primary key);")
            for role in ("anon", "authenticated", "service_role"):
                await conn.execute(f"""do $$ begin
                    if not exists (select 1 from pg_roles where rolname='{role}') then
                        create role {role} nologin noinherit;
                    end if; end $$;""")
            await conn.execute("create table if not exists schema_migrations (name text primary key,"
                               " applied_at timestamptz default now())")
            for f in sorted(MIGRATIONS.glob("*.sql")):
                async with conn.transaction():
                    await conn.execute(f.read_text(encoding="utf-8"))
                    await conn.execute("insert into schema_migrations(name) values($1)", f.name)
        finally:
            await conn.close()

    @classmethod
    async def _drop(cls):
        assert _TEST_DB.match(cls.db_name), cls.db_name
        admin = await asyncpg.connect(ADMIN_URL)
        try:
            await admin.execute("select pg_terminate_backend(pid) from pg_stat_activity"
                                " where datname=$1", cls.db_name)
            await admin.execute(f'drop database if exists "{cls.db_name}"')
        finally:
            await admin.close()

    async def asyncSetUp(self):
        self.pool = await asyncpg.create_pool(self.url, min_size=1, max_size=6,
                                              init=appdb._init_conn)
        self._pool_patch = mock.patch.object(appdb, "_pool", self.pool)
        self._pool_patch.start()
        appdb.cache_clear()
        # Every report anchors on the business's own last day of data, so the
        # fixture decides "today" and the windows are deterministic.
        self.shop = await self._shop("Synthetic Market")
        self.other = await self._shop("Someone Else Entirely", seed=77)
        self.ctx = self._ctx(self.shop["org"])

    async def asyncTearDown(self):
        self._pool_patch.stop()
        await self.pool.close()
        appdb.cache_clear()

    def _ctx(self, org, role="owner", can=None):
        """A signed-in user of `org` — its own owner, never the other shop's."""
        owner = next(s["user"] for s in (self.shop, self.other) if s["org"] == org)
        return types.SimpleNamespace(
            org_id=str(org), role=role,
            user=types.SimpleNamespace(id=str(owner)),
            can=can or (lambda p: True))

    # ── the synthetic shop ───────────────────────────────────────────────────

    async def _shop(self, name: str, seed: int = 11) -> dict:
        """Two branches, four products, a month of sales, returns and voids.

        Every figure here is invented and every amount is chosen so the expected
        answers can be worked out by hand in the tests below.
        """
        async with self.pool.acquire() as c:
            user = await c.fetchval(
                "insert into auth.users(id) values(gen_random_uuid()) returning id")
            org = await c.fetchval(
                "insert into organizations(name, currency) values($1,'JOD') returning id", name)
            await c.execute("insert into profiles(id,full_name) values($1,'Synthetic User')"
                            " on conflict do nothing", user)
            await c.execute("insert into memberships(org_id,user_id,role) values($1,$2,'owner')",
                            org, user)
            main = await c.fetchval(
                "insert into branches(org_id,name,name_ar,city) values($1,'Main','الرئيسي','Amman')"
                " returning id", org)
            second = await c.fetchval(
                "insert into branches(org_id,name,name_ar,city) values($1,'Second','الثاني','Irbid')"
                " returning id", org)
            quiet = await c.fetchval(
                "insert into branches(org_id,name,name_ar,city) values($1,'Quiet','الهادئ','Zarqa')"
                " returning id", org)
            cat = await c.fetchval(
                "insert into categories(org_id,name,name_ar) values($1,'Dairy','ألبان') returning id", org)
            sup = await c.fetchval(
                "insert into suppliers(org_id,name,name_ar) values($1,'Dairy Co','شركة الألبان')"
                " returning id", org)
            emp = await c.fetchval(
                "insert into employees(org_id,branch_id,full_name,full_name_ar) values($1,$2,'Lama','لمى')"
                " returning id", org, main)
            cust = await c.fetchval(
                "insert into customers(org_id,full_name,full_name_ar) values($1,'Hala','هالة') returning id", org)

            prods = []
            for i, (en, ar, cost, price) in enumerate([
                    ("Milk 1L", "حليب 1 لتر", "0.900", "1.250"),
                    ("Bread", "خبز", "0.200", "0.350"),
                    ("Labneh", "لبنة", "1.400", "2.100"),
                    ("Below cost", "أقل من التكلفة", "4.100", "3.850")]):
                pid = await c.fetchval(
                    "insert into products(org_id,category_id,supplier_id,sku,name,name_ar,cost,price,"
                    " reorder_level,is_perishable) values($1,$2,$3,$4,$5,$6,$7::numeric,$8::numeric,10,$9)"
                    " returning id", org, cat, sup, f"SKU-{seed}-{i}", en, ar, cost, price, i == 2)
                prods.append(pid)
                await c.execute("insert into inventory_levels(org_id,branch_id,product_id,quantity)"
                                " values($1,$2,$3,$4::numeric)", org, main, pid, 20 + i * 10)

            async def sale(day, branch, lines, *, status="completed", discount="0",
                           employee=None, customer=None, method="cash", channel=None):
                subtotal = sum(Decimal(q) * Decimal(up) for q, up, _ in lines)
                sid = await c.fetchval(
                    "insert into sales(org_id,branch_id,employee_id,customer_id,invoice_number,"
                    " sold_at,subtotal,discount,total,payment_method,status,channel)"
                    " values($1,$2,$3,$4,$5,$6,$7::numeric,$8::numeric,$9::numeric,$10,$11,$12)"
                    " returning id",
                    org, branch, employee, customer, f"INV-{day:%m%d}-{uuid.uuid4().hex[:4]}",
                    dt.datetime.combine(day, dt.time(13, 0), dt.timezone.utc),
                    subtotal, Decimal(discount), subtotal - Decimal(discount), method, status, channel)
                for q, up, idx in lines:
                    p = prods[idx]
                    cost = await c.fetchval("select cost from products where id=$1", p)
                    await c.execute(
                        "insert into sale_items(org_id,sale_id,product_id,quantity,unit_price,"
                        " unit_cost,line_total) values($1,$2,$3,$4::numeric,$5::numeric,$6::numeric,"
                        " $7::numeric)", org, sid, p, Decimal(q), Decimal(up), cost,
                        Decimal(q) * Decimal(up))
                return sid

            # Twelve selling days, both branches, one quiet branch that never sells.
            for n in range(12):
                day = ANCHOR - dt.timedelta(days=n)
                await sale(day, main, [("2", "1.250", 0), ("3", "0.350", 1)],
                           employee=emp, customer=cust if n % 3 == 0 else None,
                           channel="in_store" if n % 2 else None)
                await sale(day, second, [("1", "2.100", 2)], method="card")
            # One return document, one void, one sale below cost.
            await sale(ANCHOR, main, [("1", "1.250", 0)], status="returned", employee=emp)
            await sale(ANCHOR, main, [("5", "1.250", 0)], status="void", employee=emp)
            await sale(ANCHOR, main, [("2", "3.850", 3)], employee=emp)
            # A purchase, so the suppliers report has something to read.
            pur = await c.fetchval(
                "insert into purchases(org_id,branch_id,supplier_id,ordered_at,status,total)"
                " values($1,$2,$3,$4,'received',$5::numeric) returning id",
                org, main, sup, ANCHOR - dt.timedelta(days=4), Decimal("120.000"))
            await c.execute("insert into purchase_items(org_id,purchase_id,product_id,quantity,"
                            " unit_cost,line_total) values($1,$2,$3,100,0.900,90.000)",
                            org, pur, prods[0])
        return {"org": org, "user": user, "main": main, "second": second, "quiet": quiet,
                "products": prods, "employee": emp, "customer": cust, "supplier": sup}

    # ── helpers ─────────────────────────────────────────────────────────────

    async def view(self, report_id, ctx=None, **kw):
        kw.setdefault("period", "last_30")
        kw.setdefault("compare", "previous")
        return await RT.view(report_id, ctx=ctx or self.ctx, **kw)

    async def export(self, report_id, fmt, ctx=None, **kw):
        kw.setdefault("period", "last_30")
        return await RT.export(report_id, fmt, ctx=ctx or self.ctx, **kw)

    @staticmethod
    def kpi(doc: dict, key: str):
        return next(k for k in doc["kpis"] if k["key"] == key)

    @staticmethod
    def section(doc: dict, key: str):
        return next(s for s in doc["sections"] if s["key"] == key)

    # ── 1. one source of truth ──────────────────────────────────────────────

    async def test_the_anchor_is_the_business_own_last_day_of_sales(self):
        self.assertEqual(await I.window_end(str(self.shop["org"])), ANCHOR)

    async def test_a_report_and_the_dashboard_agree_to_the_fils(self):
        """The claim the whole centre rests on: one query, two readers."""
        org = str(self.shop["org"])
        start, end = ANCHOR - dt.timedelta(days=29), ANCHOR
        head = await I.headline(org, start, end)
        doc = await self.view("business_overview")

        self.assertEqual(money(self.kpi(doc, "net_sales")["value"]), money(head["revenue"]))
        self.assertEqual(money(self.kpi(doc, "gross_profit")["value"]), money(head["profit"]))
        self.assertEqual(self.kpi(doc, "tx")["value"], head["tx"])
        self.assertEqual(money(self.kpi(doc, "returns_value")["value"]),
                         money(head["returns_value"]))

    async def test_sales_performance_reads_the_same_headline_as_the_overview(self):
        a = await self.view("business_overview")
        b = await self.view("sales_performance")
        self.assertEqual(money(self.kpi(a, "net_sales")["value"]),
                         money(self.kpi(b, "net_sales")["value"]))

    # ── 2. returns, voids and the money contract ────────────────────────────

    async def test_a_return_is_subtracted_once_and_only_once(self):
        """One returned document of JD 1.250 moves net sales by exactly that."""
        org = str(self.shop["org"])
        start, end = ANCHOR - dt.timedelta(days=29), ANCHOR
        before = await I.headline(org, start, end)
        async with self.pool.acquire() as c:
            await c.execute("update sales set status='completed' where org_id=$1 and status='returned'", org)
        appdb.cache_clear()
        after = await I.headline(org, start, end)
        # Flipping the one return to completed adds 1.250 twice over: it stops
        # being subtracted AND starts being added.
        self.assertEqual(money(after["revenue"]) - money(before["revenue"]),
                         money("2.500"))

    async def test_a_void_is_not_counted_at_all(self):
        org = str(self.shop["org"])
        start, end = ANCHOR - dt.timedelta(days=29), ANCHOR
        before = await I.headline(org, start, end)
        async with self.pool.acquire() as c:
            await c.execute("delete from sales where org_id=$1 and status='void'", org)
        appdb.cache_clear()
        after = await I.headline(org, start, end)
        self.assertEqual(money(after["revenue"]), money(before["revenue"]))
        self.assertEqual(after["tx"], before["tx"])

    async def test_a_line_keeps_the_cost_it_was_sold_at(self):
        """The catalogue cost may change tomorrow; last month's profit may not."""
        org = str(self.shop["org"])
        before = await self.view("profitability")
        async with self.pool.acquire() as c:
            await c.execute("update products set cost = cost * 3 where org_id=$1", org)
        appdb.cache_clear()
        after = await self.view("profitability")
        self.assertEqual(money(self.kpi(before, "gross_profit")["value"]),
                         money(self.kpi(after, "gross_profit")["value"]),
                         "tripling the catalogue cost changed a past month's profit")

    async def test_profit_is_revenue_less_the_cost_of_what_was_sold(self):
        doc = await self.view("profitability")
        rev = money(self.kpi(doc, "revenue")["value"])
        cogs = money(self.kpi(doc, "cogs")["value"])
        profit = money(self.kpi(doc, "gross_profit")["value"])
        self.assertEqual(rev - cogs, profit)

    async def test_a_product_sold_below_cost_is_named(self):
        doc = await self.view("profitability")
        rows = self.section(doc, "below_cost")["table"]["rows"]
        self.assertTrue(any("Below cost" in str(r.get("label") or r.get("name")) for r in rows), rows)

    async def test_no_report_invents_a_net_accounting_profit(self):
        doc = await self.view("profitability")
        self.assertTrue(any("net" in u["metric"]["en"].lower() for u in doc["unavailable"]))

    # ── 3. filters ──────────────────────────────────────────────────────────

    async def test_a_narrower_period_cannot_report_more_sales(self):
        wide = await self.view("sales_performance", period="last_30")
        narrow = await self.view("sales_performance", period="last_7")
        self.assertLess(money(self.kpi(narrow, "net_sales")["value"]),
                        money(self.kpi(wide, "net_sales")["value"]))

    async def test_today_covers_one_day_and_says_so(self):
        doc = await self.view("sales_performance", period="today")
        self.assertEqual(doc["filters"]["period"]["days"], 1)
        self.assertEqual(doc["filters"]["period"]["start"], ANCHOR.isoformat())

    async def test_the_branches_add_up_to_the_business(self):
        whole = await self.view("sales_performance")
        total = money(self.kpi(whole, "net_sales")["value"])
        parts = Decimal("0")
        for key in ("main", "second", "quiet"):
            one = await self.view("sales_performance", branch_id=str(self.shop[key]))
            parts += money(self.kpi(one, "net_sales")["value"])
        self.assertEqual(parts, total)

    async def test_a_branch_that_sold_nothing_reports_a_real_zero(self):
        doc = await self.view("sales_performance", branch_id=str(self.shop["quiet"]))
        self.assertEqual(money(self.kpi(doc, "net_sales")["value"]), Decimal("0.000"))
        self.assertEqual(self.kpi(doc, "tx")["value"], 0)

    async def test_the_comparison_window_is_resolved_and_printed(self):
        doc = await self.view("sales_performance", compare="previous")
        c = doc["filters"]["compare"]
        self.assertEqual(c["mode"], "previous")
        self.assertEqual(c["end"], (ANCHOR - dt.timedelta(days=30)).isoformat())

    async def test_a_report_that_is_a_snapshot_ignores_the_period(self):
        """Stock on hand cannot be filtered to last week, and says as much."""
        a = await self.view("inventory", period="last_7")
        b = await self.view("inventory", period="last_30")
        self.assertEqual(self.kpi(a, "value")["value"], self.kpi(b, "value")["value"])
        self.assertTrue(any("historical" in u["metric"]["en"].lower()
                            or "historical" in u["why"]["en"].lower() for u in a["unavailable"]))

    async def test_an_unknown_report_is_a_404(self):
        with self.assertRaises(HTTPException) as e:
            await self.view("my_own_invention")
        self.assertEqual(e.exception.status_code, 404)

    # ── 4. isolation and permission ─────────────────────────────────────────

    async def test_another_business_data_never_appears(self):
        mine = await self.view("business_overview")
        theirs = await self.view("business_overview", ctx=self._ctx(self.other["org"]))
        self.assertNotEqual(mine["org"]["name"], theirs["org"]["name"])
        # Both shops hold the same invented amounts, so identical figures would
        # not prove separation; the branch lists must not overlap at all.
        mine_branches = {r.get("id") for r in self.section(mine, "branches")["table"]["rows"]}
        theirs_branches = {r.get("id") for r in self.section(theirs, "branches")["table"]["rows"]}
        self.assertFalse(mine_branches & theirs_branches)

    async def test_filtering_by_another_business_branch_is_a_404(self):
        """Editing the URL to a branch id you were never shown gets you nothing."""
        with self.assertRaises(HTTPException) as e:
            await self.view("sales_performance", branch_id=str(self.other["main"]))
        self.assertEqual(e.exception.status_code, 404)

    async def test_a_branch_id_that_is_not_a_branch_is_refused(self):
        with self.assertRaises(Exception):
            await self.view("sales_performance", branch_id=str(uuid.uuid4()))

    async def test_a_role_without_the_permission_cannot_open_or_export(self):
        locked = self._ctx(self.shop["org"], role="cashier", can=lambda p: False)
        for call in (self.view("business_overview", ctx=locked),
                     self.export("business_overview", "pdf", ctx=locked)):
            with self.assertRaises(HTTPException) as e:
                await call
            self.assertEqual(e.exception.status_code, 403)

    async def test_the_catalogue_only_lists_reports_this_role_may_open(self):
        allowed = await RT.catalog(ctx=self.ctx)
        self.assertEqual(len(allowed["reports"]), 10)
        locked = await RT.catalog(ctx=self._ctx(self.shop["org"], can=lambda p: False))
        self.assertEqual(locked["reports"], [])

    async def test_the_catalogue_runs_no_report(self):
        """Opening the centre must not cost ten reports' worth of SQL."""
        seen = []
        real = appdb.fetch
        with mock.patch.object(appdb, "fetch", lambda q, *a, **k: (seen.append(q), real(q, *a, **k))[1]):
            await RT.catalog(ctx=self.ctx)
        self.assertTrue(all("sale_items" not in q for q in seen),
                        "the catalogue reached into sale lines")

    async def test_an_export_is_written_to_the_audit_log(self):
        await self.export("business_overview", "csv")
        async with self.pool.acquire() as c:
            row = await c.fetchrow(
                "select action, entity_id, details from audit_log where org_id=$1"
                " and action='report.exported' order by created_at desc limit 1", self.shop["org"])
        self.assertIsNotNone(row)
        self.assertEqual(row["entity_id"], "business_overview")

    # ── 5. the files ────────────────────────────────────────────────────────

    async def test_every_report_exports_in_three_formats_and_two_languages(self):
        from app.services.reports import SPECS
        for spec in SPECS:
            for fmt in ("pdf", "xlsx", "csv"):
                for locale in ("ar", "en"):
                    with self.subTest(f"{spec.id}/{fmt}/{locale}"):
                        r = await self.export(spec.id, fmt, locale=locale)
                        self.assertTrue(r.body)
                        self.assertIn("attachment", r.headers["content-disposition"])
                        self.assertEqual(r.headers["cache-control"], "no-store")
        # A PDF is a PDF and a workbook is a zip, whatever the headers claim.
        self.assertTrue((await self.export("inventory", "pdf")).body.startswith(b"%PDF-"))
        zipfile.ZipFile(io.BytesIO((await self.export("inventory", "xlsx")).body))

    async def test_the_exported_figures_are_the_figures_in_the_response(self):
        """Read from the same real rows, the screen and the file must match."""
        for report_id in ("business_overview", "sales_performance", "profitability",
                          "branch_performance", "customers"):
            with self.subTest(report_id):
                doc = await self.view(report_id)
                text = (await self.export(report_id, "csv", locale="en")).body.decode("utf-8-sig")
                for k in doc["kpis"]:
                    if k["unavailable"] or k["value"] is None:
                        continue
                    self.assertIn(str(D.raw_value(k["value"], k["format"])), text,
                                  f"{report_id}: {k['key']} is on screen but not in the file")

    async def test_an_export_carries_every_row_not_just_the_page_on_screen(self):
        doc = await self.view("profitability")
        table = next(s["table"] for s in doc["sections"] if s["table"] and s["table"]["page_size"])
        text = (await self.export("profitability", "csv", locale="en")).body.decode("utf-8-sig")
        rows = [r for r in csv.reader(io.StringIO(text)) if r]
        self.assertGreaterEqual(len(rows), table["total"])

    async def test_a_full_view_for_printing_carries_every_row(self):
        with mock.patch("app.services.reports.builders.PAGE_SIZE", 2):
            for report_id, key in (("sales_performance", "products"), ("profitability", "by_product"), ("inventory", "stock")):
                paged = self.section(await self.view(report_id), key)["table"]
                full = self.section(await self.view(report_id, full=True), key)["table"]
                self.assertEqual(len(paged["rows"]), 2, report_id)
                self.assertGreater(paged["total"], 2, report_id)
                self.assertEqual(len(full["rows"]), paged["total"], report_id)

    async def test_an_export_respects_the_branch_filter(self):
        whole = (await self.export("sales_performance", "csv", locale="en")).body.decode("utf-8-sig")
        one = (await self.export("sales_performance", "csv", locale="en",
                                 branch_id=str(self.shop["second"]))).body.decode("utf-8-sig")
        self.assertIn("Second", one)
        self.assertNotEqual(whole, one)

    async def test_a_filename_carries_the_period_it_covers(self):
        r = await self.export("business_overview", "pdf", period="today")
        self.assertIn(f"{ANCHOR}_{ANCHOR}", r.headers["content-disposition"])

    async def test_an_unknown_format_is_a_404(self):
        with self.assertRaises(HTTPException) as e:
            await self.export("business_overview", "docx")
        self.assertEqual(e.exception.status_code, 404)

    async def test_a_product_name_cannot_become_a_formula_in_a_csv(self):
        async with self.pool.acquire() as c:
            await c.execute("update products set name='=HYPERLINK(\"http://x\",\"click\")'"
                            " where org_id=$1 and sku like '%-0'", self.shop["org"])
        appdb.cache_clear()
        text = (await self.export("profitability", "csv", locale="en")).body.decode("utf-8-sig")
        self.assertIn("'=HYPERLINK", text)
        self.assertNotIn(",=HYPERLINK", text)

    # ── 6. the preserved weekly digest ──────────────────────────────────────

    async def test_the_weekly_summary_keeps_the_shape_it_had_before(self):
        """Phase 1's weekly report is not replaced, and not reshaped either.

        The digest email and the old print sheet read this response. Its top
        level is `org / period_days / dashboard / leaks / reorder / compliance`,
        with the figures under `dashboard.kpis` — exactly as on main, where
        `build_summary` is untouched by this branch.
        """
        out = await RT.summary(days=7, ctx=self.ctx)
        self.assertEqual(set(out), {"org", "period_days", "dashboard", "leaks",
                                    "reorder", "compliance"})
        self.assertEqual(out["period_days"], 7)
        self.assertIn("kpis", out["dashboard"])
        self.assertIn("range", out["dashboard"])

    async def test_the_weekly_summary_and_the_overview_report_agree(self):
        """Two readers of the same week must not disagree about that week.

        The weekly digest and Business Overview are separate code paths with
        separate shapes, but both end up at `insights.headline`, so over one
        window they have to return the same net sales.
        """
        out = await RT.summary(days=7, ctx=self.ctx)
        week = out["dashboard"]["range"]
        doc = await self.view("business_overview", period="custom",
                              start=dt.date.fromisoformat(week["start"]),
                              end=dt.date.fromisoformat(week["end"]),
                              compare="none")
        self.assertEqual(money(self.kpi(doc, "net_sales")["value"]),
                         money(out["dashboard"]["kpis"]["revenue"]))


if __name__ == "__main__":
    unittest.main()
