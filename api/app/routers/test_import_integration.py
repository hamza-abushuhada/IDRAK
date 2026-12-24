"""The import against a real PostgreSQL: migration 017 and the twelve scenarios.

    $env:IDRAK_TEST_DATABASE_URL = "postgresql://postgres:postgres@localhost:5432/postgres"
    cd api; python -m unittest app.routers.test_import_integration

WITHOUT that variable every test here is SKIPPED. The unit tests answer the
import's queries from a fake connection: they prove what SQL is sent, not what
PostgreSQL does with it. Only this file proves the migration applies to a
database that already holds rows, that the fingerprint index is used, that the
advisory lock really serialises two imports, and that undo puts values back.
Treat a skipped run as "not verified", never as a pass.

It never touches production. It creates its own database (idrak_test_<random>),
applies db/migrations in order to it, runs on synthetic data only, and drops that
one database at the end. The server is identified before any DDL — loopback
address, or an explicit consent variable, and no IDRAK tables or Supabase
accounts on it — because a database name proves nothing: production is called
"postgres" too. See the guard below.
"""

import asyncio
import datetime as dt
import os
import re
import sys
import types
import unittest
import uuid
from decimal import Decimal
from pathlib import Path
from urllib.parse import urlparse
from unittest import mock

import asyncpg
from fastapi import HTTPException

from app.cleaning.fields import ENTITY_KEY, field_signature
from app.routers import data
from app.services import ai

ADMIN_URL = os.getenv("IDRAK_TEST_DATABASE_URL", "")
ALLOW_REMOTE = os.getenv("IDRAK_TEST_ALLOW_REMOTE", "")
MIGRATIONS = Path(__file__).resolve().parents[2] / "db" / "migrations"

# This suite runs CREATE DATABASE, DROP DATABASE and pg_terminate_backend. A
# database name proves nothing — production is called "postgres" on Supabase and
# on most managed hosts — so the server itself has to be identified, twice:
#
#   1. its ADDRESS must be loopback, the only address a throwaway server has in
#      local work and in the CI service container. Anything else needs
#      IDRAK_TEST_ALLOW_REMOTE to be set to the exact sentence below, and is
#      refused outright for the hosts managed providers serve production from.
#   2. its CONTENT must not be IDRaK's. Before the first CREATE DATABASE the
#      server is read: a database holding this product's own tables, or a
#      populated Supabase auth.users, means a real deployment and the suite
#      stops without writing anything.
#
# Both run before any DDL, and the only database dropped is the one this suite
# created, whose name it generated and checks again before dropping.
_LOOPBACK = {"localhost", "127.0.0.1", "::1", "[::1]", "0.0.0.0", ""}
_MANAGED_HOSTS = ("supabase.co", "supabase.com", "pooler.supabase.com", "neon.tech",
                  "rds.amazonaws.com", "azure.com", "cloudsql", "render.com", "railway.app",
                  "planetscale", "timescale", "digitalocean.com", "heroku")
_CONSENT = "yes, this server is a throwaway and holds no real data"
# IDRAK's own tables. Finding them means a real deployment, test or production.
_PRODUCT_TABLES = ("organizations", "sale_items", "cleaning_runs", "inventory_levels")
_TEST_DB = re.compile(r"^idrak_test_[0-9a-f]{10}$")


def _host(url: str) -> str:
    return (urlparse(url).hostname or "").lower()


def _url_reason(url: str) -> str | None:
    """Why this URL may not be used, from the address alone. None means allowed."""
    if not url:
        return "IDRAK_TEST_DATABASE_URL is not set: no real PostgreSQL to verify against"
    host = _host(url)
    if host in _LOOPBACK:
        return None
    for bad in _MANAGED_HOSTS:
        if bad in host:
            return (f"refusing {host}: managed providers serve production from these hosts. "
                    "Run this suite against a throwaway server on localhost.")
    if ALLOW_REMOTE != _CONSENT:
        return (f"{host} is not a loopback address. To use a throwaway server elsewhere set "
                f"IDRAK_TEST_ALLOW_REMOTE to exactly: {_CONSENT!r}")
    return None


async def verify_throwaway(conn) -> None:
    """Read the server before any DDL. Raises if it is a real deployment.

    Called on the admin connection, before CREATE DATABASE.
    """
    found = await conn.fetch("""select table_schema, table_name from information_schema.tables
                                where table_schema not in ('pg_catalog','information_schema')
                                  and table_name = any($1::text[])""", list(_PRODUCT_TABLES))
    if found:
        raise RuntimeError(
            f"refusing to run: {_host(ADMIN_URL)} already holds IDRAK's own tables "
            f"({', '.join(sorted({r['table_name'] for r in found}))}). This is a real "
            "deployment, not a throwaway server. Nothing was created or dropped.")
    users = await conn.fetchval("""select count(*) from information_schema.tables
                                   where table_schema='auth' and table_name='users'""")
    if users and await conn.fetchval("select count(*) from auth.users"):
        raise RuntimeError("refusing to run: auth.users already holds accounts, so this is a "
                           "Supabase project in use. Nothing was created or dropped.")


SKIP = _url_reason(ADMIN_URL)

# Synthetic data only. Three milks that look alike, one name under two barcodes.
SALES_H = ["Invoice No", "Date", "Branch", "Item", "Barcode", "SKU", "Qty", "Unit Price", "Cost"]
SALES_F = {"Invoice No": "invoice_number", "Date": "date", "Branch": "branch", "Item": "product",
           "Barcode": "barcode", "SKU": "sku", "Qty": "quantity", "Unit Price": "unit_price", "Cost": "cost"}
MILK_ROWS = [
    ["1001", "2026-01-05", "Main", "حليب كامل الدسم 1 لتر", "6281000011", "MLK-FULL", "2", "1.250", "0.900"],
    ["1002", "2026-01-05", "Main", "حليب قليل الدسم 1 لتر", "6281000012", "MLK-LOW", "1", "1.250", "0.900"],
    ["1003", "2026-01-05", "Main", "حليب خالي الدسم 1 لتر", "6281000013", "MLK-SKIM", "1", "1.350", "0.950"],
]
PRODUCTS_H = ["Item", "Barcode", "SKU", "Cost", "Price", "Stock", "Minimum Stock", "Branch"]
PRODUCTS_F = {"Item": "product", "Barcode": "barcode", "SKU": "sku", "Cost": "cost", "Price": "unit_price",
              "Stock": "stock", "Minimum Stock": "minimum_stock", "Branch": "branch"}


def mapping_of(fields, entity):
    m = {h: {"field": f, "confidence": 1.0, "source": "user"} for h, f in fields.items()}
    m[ENTITY_KEY] = {"entity": entity, "fields": field_signature(m)}
    return m


@unittest.skipIf(SKIP, SKIP or "")
class RealDatabase(unittest.IsolatedAsyncioTestCase):
    """One throwaway database per test class run, built from db/migrations."""

    db_name = ""
    url = ""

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
            await verify_throwaway(admin)          # before any DDL
            await admin.execute(f'create database "{cls.db_name}"')
        finally:
            await admin.close()
        conn = await asyncpg.connect(cls.url)
        try:
            # Supabase gives the app auth.users and the anon / authenticated /
            # service_role roles; a bare server needs both, so the real migrations
            # apply unchanged, REVOKE statements included.
            await conn.execute("create schema if not exists auth;"
                               " create table if not exists auth.users (id uuid primary key);")
            for role in ("anon", "authenticated", "service_role"):
                await conn.execute(f"""do $$ begin
                    if not exists (select 1 from pg_roles where rolname='{role}') then
                        create role {role} nologin noinherit;
                    end if; end $$;""")
            await cls._migrate(conn, up_to="016")
        finally:
            await conn.close()

    @classmethod
    async def _migrate(cls, conn, up_to: str | None = None):
        """Apply the migrations in name order, optionally stopping before a prefix."""
        await conn.execute("create table if not exists schema_migrations (name text primary key,"
                           " applied_at timestamptz default now())")
        done = {r["name"] for r in await conn.fetch("select name from schema_migrations")}
        for f in sorted(MIGRATIONS.glob("*.sql")):
            if f.name in done:
                continue
            if up_to and f.name[:3] > up_to:
                continue
            async with conn.transaction():
                await conn.execute(f.read_text(encoding="utf-8"))
                await conn.execute("insert into schema_migrations(name) values($1)", f.name)

    @classmethod
    async def _drop(cls):
        # Only ever the database this suite generated and created itself.
        assert _TEST_DB.match(cls.db_name), cls.db_name
        admin = await asyncpg.connect(ADMIN_URL)
        try:
            await admin.execute("select pg_terminate_backend(pid) from pg_stat_activity where datname=$1", cls.db_name)
            await admin.execute(f'drop database if exists "{cls.db_name}"')
        finally:
            await admin.close()

    async def asyncSetUp(self):
        self.pool = await asyncpg.create_pool(self.url, min_size=1, max_size=6, init=data.db._init_conn)
        self._pool_patch = mock.patch.object(data.db, "_pool", self.pool)
        self._pool_patch.start()
        data._HASH_COLUMN = None
        self.ai_patch = mock.patch.object(ai, "available", return_value=False)
        self.ai_patch.start()
        self.org = await self._org()
        self.ctx = types.SimpleNamespace(org_id=str(self.org), role="owner",
                                         user=types.SimpleNamespace(id=str(self.user)), can=lambda p: True)

    async def asyncTearDown(self):
        self.ai_patch.stop()
        self._pool_patch.stop()
        await self.pool.close()
        data._HASH_COLUMN = None

    async def _org(self, name="Synthetic Co"):
        async with self.pool.acquire() as c:
            self.user = await c.fetchval("insert into auth.users(id) values(gen_random_uuid()) returning id")
            org = await c.fetchval("insert into organizations(name) values($1) returning id", name)
            await c.execute("insert into profiles(id,full_name) values($1,'Synthetic User')"
                            " on conflict do nothing", self.user)
            await c.execute("insert into memberships(org_id,user_id,role) values($1,$2,'owner')", org, self.user)
        return org

    # ── helpers that drive the real endpoints ────────────────────────────────

    async def upload(self, headers, rows, fields, entity, name="file.csv", ctx=None):
        ctx = ctx or self.ctx
        up = await data._create_upload(ctx, name, _csv(headers, rows))
        upload_id = up["id"]
        async with self.pool.acquire() as c:
            await c.execute("update uploads set mapping=$2, entity=$3 where id=$1",
                            upload_id, mapping_of(fields, entity), entity)
        return str(upload_id)

    async def clean(self, upload_id, ctx=None):
        run = await data.clean(upload_id, ctx or self.ctx)
        return str(run["id"])

    async def decide(self, run_id, **body):
        return await data.decide(run_id, data.Decision(**body), self.ctx)

    async def apply(self, run_id, ctx=None):
        return await data.apply_run(run_id, ctx or self.ctx)

    async def one(self, sql, *args):
        async with self.pool.acquire() as c:
            return await c.fetchval(sql, *args)

    async def many(self, sql, *args):
        async with self.pool.acquire() as c:
            return [dict(r) for r in await c.fetch(sql, *args)]


def _csv(headers, rows) -> bytes:
    out = [",".join(f'"{h}"' for h in headers)]
    out += [",".join(f'"{v}"' for v in r) for r in rows]
    return ("\n".join(out)).encode("utf-8")


@unittest.skipIf(SKIP, SKIP or "")
class Migration017(RealDatabase):
    """It must add, never change or remove, and must apply to a database with rows.

    Every test here gets its own database, migrated to 016 only: they are about
    what the schema looks like before and after 017, so one test's migration must
    not decide the next test's starting point.
    """

    @classmethod
    async def _build(cls):
        pass          # nothing shared: each test builds its own below

    @classmethod
    async def _drop(cls):
        pass

    async def asyncSetUp(self):
        self.__class__.db_name = f"idrak_test_{uuid.uuid4().hex[:10]}"
        self.__class__.url = ADMIN_URL.rstrip("/").rsplit("/", 1)[0] + "/" + self.db_name
        await RealDatabase._build.__func__(self.__class__)
        await super().asyncSetUp()

    async def asyncTearDown(self):
        await super().asyncTearDown()
        await RealDatabase._drop.__func__(self.__class__)

    async def test_it_applies_over_existing_rows_and_keeps_them(self):
        up = await self.upload(SALES_H, MILK_ROWS, SALES_F, "sales", "before.csv")
        before = await self.many("select id, file_name, row_count, columns from uploads order by created_at")
        self.assertEqual(await self.one("select count(*) from information_schema.columns"
                                        " where table_name='uploads' and column_name='content_hash'"), 0)
        async with self.pool.acquire() as c:
            await self._migrate(c)
        after = await self.many("select id, file_name, row_count, columns from uploads order by created_at")
        self.assertEqual(before, after)      # nothing rewritten
        self.assertIsNone(await self.one("select content_hash from uploads where id=$1", uuid.UUID(up)))

    async def test_it_only_adds_a_nullable_column_and_an_index(self):
        async with self.pool.acquire() as c:
            await self._migrate(c)
        col = await self.many("""select data_type, is_nullable, column_default from information_schema.columns
                                 where table_name='uploads' and column_name='content_hash'""")
        self.assertEqual(col, [{"data_type": "text", "is_nullable": "YES", "column_default": None}])
        self.assertEqual(await self.one("select count(*) from pg_indexes where indexname='uploads_org_content_hash'"), 1)

    async def test_running_it_twice_changes_nothing(self):
        async with self.pool.acquire() as c:
            await self._migrate(c)
            await c.execute((MIGRATIONS / "017_import_safety.sql").read_text(encoding="utf-8"))
        self.assertEqual(await self.one("select count(*) from information_schema.columns"
                                        " where table_name='uploads' and column_name='content_hash'"), 1)

    async def test_the_app_works_before_the_migration_and_guards_after_it(self):
        # Before: an upload and an import still go through, with no guard.
        up = await self.upload(SALES_H, MILK_ROWS, SALES_F, "sales", "pre.csv")
        res = await self.apply(await self.clean(up))
        self.assertEqual(res["imported"]["sales"], 3)
        async with self.pool.acquire() as c:
            await self._migrate(c)
        data._HASH_COLUMN = None
        # After: the same rows under another name are refused.
        again = await self.upload(SALES_H, MILK_ROWS, SALES_F, "sales", "post.csv")
        run2 = await self.clean(again)
        res2 = await self.apply(run2)   # the pre-migration upload has no hash to match
        self.assertEqual(res2["imported"]["already_imported"], 3)


@unittest.skipIf(SKIP, SKIP or "")
class Scenarios(RealDatabase):
    """The twelve cases, each against real tables."""

    @classmethod
    async def _build(cls):
        await super()._build()
        conn = await asyncpg.connect(cls.url)
        try:
            await cls._migrate(conn)   # 017 included
        finally:
            await conn.close()

    # 1. a products file of look-alike milks
    async def test_different_milks_become_different_products(self):
        rows = [["حليب كامل الدسم 1 لتر", "6281000011", "MLK-FULL", "0.900", "1.250", "10", "5", "Main"],
                ["حليب قليل الدسم 1 لتر", "6281000012", "MLK-LOW", "0.900", "1.250", "8", "5", "Main"],
                ["حليب خالي الدسم 1 لتر", "6281000013", "MLK-SKIM", "0.950", "1.350", "6", "5", "Main"]]
        await self.apply(await self.clean(await self.upload(PRODUCTS_H, rows, PRODUCTS_F, "products")))
        names = await self.many("select name from products where org_id=$1 order by name", self.org)
        self.assertEqual(len(names), 3, names)

    # 2. one name, two barcodes
    async def test_one_name_under_two_barcodes_is_two_items(self):
        rows = [["حليب 1 لتر", "6281000077", "", "0.900", "1.450", "", "", ""],
                ["حليب 1 لتر", "6281000088", "", "1.000", "1.650", "", "", ""]]
        res = await self.apply(await self.clean(await self.upload(PRODUCTS_H, rows, PRODUCTS_F, "products")))
        self.assertEqual(res["imported"]["products_created"], 2)
        self.assertEqual(await self.one("select count(distinct barcode) from products where org_id=$1", self.org), 2)

    # 3. two identical, genuine lines on one invoice
    async def test_two_identical_lines_keep_both_quantities(self):
        line = ["1003", "2026-01-05", "Main", "بيبسي 330 مل", "5449000011", "PEP", "1", "0.350", "0.220"]
        run = await self.clean(await self.upload(SALES_H, [line, list(line)], SALES_F, "sales"))
        res = await self.apply(run)
        self.assertEqual(res["imported"]["lines"], 2)
        self.assertEqual(await self.one("select sum(quantity) from sale_items where org_id=$1", self.org), 2)
        self.assertEqual(res["not_applied"].get("duplicate_row"), 1)

    # 4. the same file twice under another name
    async def test_the_same_file_renamed_is_refused(self):
        await self.apply(await self.clean(await self.upload(SALES_H, MILK_ROWS, SALES_F, "sales", "january.csv")))
        run2 = await self.clean(await self.upload(SALES_H, MILK_ROWS, SALES_F, "sales", "january (1).csv"))
        with self.assertRaises(HTTPException) as cm:
            await self.apply(run2)
        self.assertEqual(cm.exception.detail["code"], "duplicate_file")
        self.assertEqual(await self.one("select count(*) from sales where org_id=$1", self.org), 3)

    # 5. two concurrent requests for one file
    async def test_two_concurrent_imports_write_the_file_once(self):
        run = await self.clean(await self.upload(SALES_H, MILK_ROWS, SALES_F, "sales"))
        results = await asyncio.gather(self.apply(run), self.apply(run), return_exceptions=True)
        ok = [r for r in results if not isinstance(r, Exception)]
        failed = [r for r in results if isinstance(r, HTTPException)]
        self.assertEqual(len(ok), 1, results)
        self.assertEqual(len(failed), 1, results)
        self.assertEqual(await self.one("select count(*) from sales where org_id=$1", self.org), 3)

    async def test_an_import_cut_off_at_its_last_write_leaves_nothing_and_can_be_repeated(self):
        """An error, or the connection lost, after every sale was written but before the end."""
        tables = ("sales", "sale_items", "products", "branches", "customers", "inventory_levels")

        async def held():
            return {t: await self.one(f"select count(*) from {t} where org_id=$1", self.org) for t in tables}

        run = await self.clean(await self.upload(SALES_H, MILK_ROWS, SALES_F, "sales"))
        before = await held()
        for how in ("raise exception 'disk full'", "perform pg_terminate_backend(pg_backend_pid())"):
            with self.subTest(how):
                await self.one(f"""create or replace function _cut() returns trigger language plpgsql as
                                   $f$ begin if new.status = 'imported' then {how}; end if; return new; end $f$""")
                await self.one("create or replace trigger _cut before update on uploads for each row execute function _cut()")
                try:
                    with self.assertRaises((asyncpg.PostgresError, asyncpg.InterfaceError, OSError)):
                        await self.apply(run)
                finally:
                    await self.one("drop trigger _cut on uploads")
                self.assertEqual(await held(), before)
                self.assertIsNone(await self.one("select imported_at from cleaning_runs where id=$1", run))
        res = await self.apply(run)
        self.assertEqual(res["imported"]["sales"], 3)
        self.assertEqual(await self.one("select count(*) from sales where org_id=$1", self.org), 3)

    # 6 & 7. a later file with old and new invoices, and new lines on an invoice already there
    async def test_a_later_file_imports_its_new_invoices_and_skips_the_old(self):
        await self.apply(await self.clean(await self.upload(SALES_H, MILK_ROWS, SALES_F, "sales", "week1.csv")))
        more = MILK_ROWS + [
            ["1004", "2026-01-06", "Main", "أرز بسمتي 5 كغ", "", "RICE", "1", "7.500", "5.000"],
            ["1005", "2026-01-07", "Main", "زيت ذرة 1 لتر", "", "OIL", "2", "2.100", "1.500"]]
        res = await self.apply(await self.clean(await self.upload(SALES_H, more, SALES_F, "sales", "month.csv")))
        self.assertEqual(res["imported"]["sales"], 2)
        self.assertEqual(res["imported"]["already_imported"], 3)
        self.assertEqual(await self.one("select count(*) from sales where org_id=$1", self.org), 5)
        # Nothing was skipped silently: every skipped invoice says why.
        self.assertEqual(res["skipped"]["count"], 3)
        for item in res["skipped"]["sample"]:
            self.assertTrue(item["reason"] and item["reason_ar"], item)

    async def test_a_new_line_on_an_invoice_already_imported_is_reported_not_dropped(self):
        first = [["1001", "2026-01-05", "Main", "حليب كامل الدسم 1 لتر", "6281000011", "MLK-FULL", "2", "1.250", "0.900"]]
        await self.apply(await self.clean(await self.upload(SALES_H, first, SALES_F, "sales", "a.csv")))
        grown = first + [["1001", "2026-01-05", "Main", "بيبسي 330 مل", "5449000011", "PEP", "1", "0.350", "0.220"]]
        res = await self.apply(await self.clean(await self.upload(SALES_H, grown, SALES_F, "sales", "b.csv")))
        # The invoice is one record: its extra line is not written into the invoice that
        # is already there, and the user is told, with the invoice number in the reason.
        self.assertEqual(res["imported"]["sales"], 0)
        self.assertEqual(res["skipped"]["count"], 1)
        self.assertIn("1001", res["skipped"]["sample"][0]["reason"])
        self.assertEqual(await self.one("select count(*) from sale_items where org_id=$1", self.org), 1)

    # 8. the same number, day and branch from two sources
    async def test_the_same_invoice_number_from_two_sources_on_one_day(self):
        till1 = [["7", "2026-01-05", "Main", "حليب كامل الدسم 1 لتر", "6281000011", "MLK-FULL", "1", "1.250", "0.900"]]
        till2 = [["7", "2026-01-05", "Main", "أرز بسمتي 5 كغ", "", "RICE", "1", "7.500", "5.000"]]
        await self.apply(await self.clean(await self.upload(SALES_H, till1, SALES_F, "sales", "till1.csv")))
        res = await self.apply(await self.clean(await self.upload(SALES_H, till2, SALES_F, "sales", "till2.csv")))
        # Same number, same day, same branch: Idrak cannot tell a second till from a
        # re-import, so it does not write it twice — and says so instead of dropping it.
        self.assertEqual(res["imported"]["sales"], 0)
        self.assertEqual(res["skipped"]["count"], 1)
        self.assertIn("7", res["skipped"]["sample"][0]["reason"])

    # 9. approving and rejecting a merge
    #
    # What a merge decides here is the SPELLING, not the number of items. A pair the
    # engine proposes merging is a pair it reads as one product, and the import reads
    # it the same way through its own name key — so one item is written either way,
    # and that is correct. The gate shows in the data as the name that item is written
    # under: the row's own spelling while the merge is not approved, the canonical one
    # after it is. Two items that are genuinely different are kept apart by identity,
    # which the barcode and milk tests above cover.
    COLA = [["1001", "2026-01-05", "Main", "Coca-Cola 330ml", "", "COLA", "1", "0.350", "0.220"],
            ["1002", "2026-01-05", "Main", "COCA COLA 330ML", "", "", "1", "0.350", "0.220"],
            ["1003", "2026-01-06", "Main", "COCA COLA 330ML", "", "", "1", "0.350", "0.220"]]

    async def _cola(self, decision=None):
        run = await self.clean(await self.upload(SALES_H, self.COLA, SALES_F, "sales"))
        if decision:
            await self.decide(run, rule="product_match", status=decision)
        res = await self.apply(run)
        names = [r["name"] for r in await self.many("select name from products where org_id=$1", self.org)]
        return run, res, names

    async def test_a_merge_is_written_only_once_it_is_approved(self):
        run, res, names = await self._cola()
        self.assertEqual(res["not_applied"].get("product_match"), 1)   # held back
        self.assertEqual(names, ["Coca-Cola 330ml"])                   # the row's own spelling
        left = await self.many("select status from cleaning_changes where run_id=$1 and rule='product_match'",
                               uuid.UUID(run))
        self.assertEqual([r["status"] for r in left], ["proposed"])    # never auto-approved

    async def test_an_approved_merge_writes_the_canonical_name(self):
        _, res, names = await self._cola("approved")
        self.assertEqual(names, ["Coca Cola 330ml"])
        self.assertFalse(res["not_applied"].get("product_match"))

    async def test_a_rejected_merge_stays_rejected(self):
        run, _, names = await self._cola("rejected")
        self.assertEqual(names, ["Coca-Cola 330ml"])
        self.assertEqual(await self.one("select count(*) from cleaning_changes where run_id=$1"
                                        " and rule='product_match' and status='rejected'", uuid.UUID(run)), 1)

    # 10. undoing a stock import
    async def test_undo_puts_stock_reorder_and_batches_back(self):
        base = [["حليب كامل الدسم 1 لتر", "6281000011", "MLK-FULL", "0.900", "1.250", "10", "5", "Main"]]
        await self.apply(await self.clean(await self.upload(PRODUCTS_H, base, PRODUCTS_F, "products", "p1.csv")))
        pid = await self.one("select id from products where org_id=$1", self.org)
        self.assertEqual(await self.one("select quantity from inventory_levels where product_id=$1", pid), 10)
        second = [["حليب كامل الدسم 1 لتر", "6281000011", "MLK-FULL", "1.100", "1.400", "40", "25", "Main"]]
        run2 = await self.clean(await self.upload(PRODUCTS_H, second, PRODUCTS_F, "products", "p2.csv"))
        await self.apply(run2)
        self.assertEqual(await self.one("select quantity from inventory_levels where product_id=$1", pid), 40)
        recorded = await self.one("select stats->'old_costs' from cleaning_runs where id=$1", uuid.UUID(run2))
        await data.undo_run(run2, self.ctx)
        self.assertEqual(await self.one("select quantity from inventory_levels where product_id=$1", pid), 10)
        self.assertEqual(await self.one("select reorder_level from products where id=$1", pid), 5)
        self.assertEqual(await self.one("select cost from products where id=$1", pid), Decimal("0.900"),
                         f"old_costs the run recorded: {recorded!r}")
        self.assertEqual(await self.one("select price from products where id=$1", pid), Decimal("1.250"))

    async def test_a_saved_column_rule_from_before_does_not_hide_the_stock(self):
        async def read(csv):
            rules = [(self.org, h, f) for h, f in (("Item", "product"), ("Stock Quantity", "quantity"))]
            async with data.db.transaction() as c:
                await c.execute("delete from mapping_fingerprints where org_id=$1", self.org)
                await c.executemany("insert into cleaning_rules(org_id,column_kind,match_value,replace_value) values($1,'column',$2,$3) on conflict do nothing", rules)
            up = await data._create_upload(self.ctx, "f.csv", csv.encode())
            return up["mapping"]["Stock Quantity"]
        got = await read("Item,Stock Quantity\nRice,5\nTea,7\n")
        self.assertEqual((got["field"], got["review"]), ("stock", True))
        got = await read("Item,Stock Quantity,Date\nRice,5,2026-06-01\nTea,7,2026-06-02\n")
        self.assertEqual(got["field"], "quantity")

    async def test_a_repeated_list_is_not_said_to_double_sales(self):
        head, fields = ["Item", "Price"], {"Item": "product", "Price": "unit_price"}
        for name in ("a.csv", "b.csv"):
            run = await self.clean(await self.upload(head, [["Rice", "2.500"]], fields, "products", name))
            if name == "a.csv":
                await self.apply(run)
        with self.assertRaises(HTTPException) as cm:
            await self.apply(run)
        self.assertEqual(cm.exception.detail["code"], "duplicate_file")
        self.assertNotIn("sales", cm.exception.detail["en"])
        self.assertNotIn("المبيعات", cm.exception.detail["ar"])
        # The name keeps its own reading order inside the Arabic sentence.
        self.assertIn("\u2068a.csv\u2069", cm.exception.detail["ar"])

    async def test_undo_takes_back_the_branch_the_file_added(self):
        head = ["Receipt", "Date", "Product", "Qty", "Price", "Total", "Branch"]
        fields = {"Receipt": "invoice_number", "Date": "date", "Product": "product", "Qty": "quantity",
                  "Price": "unit_price", "Total": "total", "Branch": "branch"}
        async def names():
            return sorted(r["name"] for r in await self.many("select name from branches where org_id=$1", self.org))
        async def load(no, branch):
            run = await self.clean(await self.upload(head, [[no, "2026-06-01", "Rice", "1", "2.500", "2.500", branch]], fields, "sales", f"{no}.csv"))
            await self.apply(run)
            return run
        first = await load("A-1", "Main")
        before = await names()
        run = await load("B-1", "West")
        self.assertEqual(await names(), sorted([*before, "West"]))
        self.assertEqual((await data.undo_run(run, self.ctx))["branches_removed"], 1)
        self.assertEqual(await names(), before)
        # Used by another file since: it stays.
        run = await load("C-1", "West")
        await load("D-1", "West")
        self.assertEqual((await data.undo_run(run, self.ctx))["branches_removed"], 0)
        self.assertIn("West", await names())
        await data.undo_run(first, self.ctx)
        self.assertTrue(await names())

    async def test_correcting_one_cell_changes_that_cell_only(self):
        head = ["Receipt", "Date", "Product", "Qty", "Price", "Total", "Branch"]
        fields = {"Receipt": "invoice_number", "Date": "date", "Product": "product", "Qty": "quantity",
                  "Price": "unit_price", "Total": "total", "Branch": "branch"}
        rows = [["R-1", "2026-06-01", "Rice", "١", "JD 2.500", "JD 2.500", "Main"],
                ["R-2", "2026-06-01", "Rice", "١", "JD 2.500", "JD 2.500", "Main"],
                ["R-2", "2026-06-01", "Rice", "١", "JD 2.500", "JD 2.500", "Main"]]
        up = await self.upload(head, rows, fields, "sales", "cells.csv")
        run = await self.clean(up)
        for col, value in (("Price", "3.000"), ("Total", "3.000"), ("Receipt", "R-9")):
            res = await data.edit_cell(run, data.EditIn(row=0, column=col, value=value), self.ctx)
            self.assertFalse(res["learned"], col)
        self.assertEqual(await self.one("select count(*) from cleaning_rules where org_id=$1", self.org), 0)
        for bad in ({"row": 9, "column": "Price"}, {"row": 0, "column": "Nope"}):
            with self.assertRaises(HTTPException) as e:
                await data.edit_cell(run, data.EditIn(value="1", **bad), self.ctx)
            self.assertEqual(e.exception.status_code, 404)
        before = await self.one("select score_after from cleaning_runs where id=$1", uuid.UUID(run))
        await self.decide(run, status="approved", all=True)
        await self.apply(run)
        got = await self.many("select invoice_number, total from sales where org_id=$1 order by 1", self.org)
        self.assertEqual([(g["invoice_number"], float(g["total"])) for g in got], [("R-2", 2.5), ("R-9", 3.0)])
        after = await self.one("select score_after from cleaning_runs where id=$1", uuid.UUID(run))
        self.assertLess(before["dimensions"]["uniqueness"], 100)
        self.assertEqual(after["dimensions"]["uniqueness"], 100)
        self.assertEqual(float(await self.one("select health_after from uploads where id=$1", uuid.UUID(up))), after["score"])
        with self.assertRaises(HTTPException) as e:
            await data.edit_cell(run, data.EditIn(row=0, column="Price", value="1"), self.ctx)
        self.assertEqual(e.exception.status_code, 409)

    HAND_H = ["Receipt", "Date", "Product", "Qty", "Price", "Tax", "Total", "Branch"]
    HAND_F = {"Receipt": "invoice_number", "Date": "date", "Product": "product", "Qty": "quantity",
              "Price": "unit_price", "Tax": "tax", "Total": "total", "Branch": "branch"}

    async def asks(self, run):
        """The review tab: reason -> how many."""
        r = await data.get_run(run, self.ctx)
        cards = {i["key"]: i["count"] for i in r["stats"]["issues"] if i["kind"] == "flag"}
        self.assertEqual(sum(cards.values()), r["stats"]["flag_count"])
        return {k: n for k, n in cards.items() if k != "unknown_product"}

    async def edit(self, run, row, column, value):
        return await data.edit_cell(run, data.EditIn(row=row, column=column, value=value), self.ctx)

    async def test_the_review_follows_every_correction_made_by_hand(self):
        await self.one("insert into branches(org_id,name) values($1,'Main') returning id", self.org)
        rows = [["H-1", "2026-06-01", "Rice", "1", "5.800", "0.800", "5.800", "Main"],
                ["H-2", "31/13/2026", "Rice", "1", "5.800", "0.800", "5.800", "Main"],
                ["H-3", "2026-06-01", "Rice", "abc", "5.800", "0.800", "5.800", "Main"],
                ["H-4", "2026-06-01", "", "1", "5.800", "0.800", "5.800", "Main"],
                ["H-5", "2026-06-01", "Rice", "1", "5.800", "0.800", "58.000", "Main"],
                ["H-6", "2026-06-02", "Rice", "1", "5.800", "", "5.800", "Mian"],
                ["H-7", "2026-06-02", "Rice", "2", "5.800", "1.600", "11.600", "Mian"],
                ["H-8", "2026-06-02", "Rice", "1", "5.800", "0.800", "5.800", "Main"]]
        run = await self.clean(await self.upload(self.HAND_H, rows, self.HAND_F, "sales", "hand.csv"))
        self.assertEqual(await self.asks(run), {"invalid_date": 1, "invalid_number": 1, "missing_required": 1,
                                                "total_mismatch": 1, "missing_tax": 1, "unknown_branch": 1})
        # The rows to correct are in the grid's first view, though nothing was proposed on them.
        grid = await data.run_grid(run, only_changed=True, ctx=self.ctx)
        self.assertEqual([x["i"] for x in grid["rows"]], [1, 2, 3, 4, 5])
        self.assertEqual(grid["total"], 5)
        # A correction that is wrong itself is asked about again, on the new value.
        await self.edit(run, 1, "Date", "2026-14-14")
        self.assertEqual((await self.asks(run))["invalid_date"], 1)
        await self.edit(run, 1, "Date", "2026-06-01")
        await self.edit(run, 2, "Qty", "1")
        await self.edit(run, 3, "Product", "Rice")
        # The quantity was the wrong half: the warning on the total goes with it.
        await self.edit(run, 4, "Qty", "10")
        self.assertEqual(await self.asks(run), {"missing_tax": 1, "unknown_branch": 1})
        await self.edit(run, 4, "Tax", "8.000")
        await self.edit(run, 5, "Tax", "0.800")
        res = await self.edit(run, 5, "Branch", "Main")
        self.assertEqual((res["learned"], res["also"]), (True, 1))
        self.assertEqual(await self.asks(run), {})
        # Breaking a good cell is asked about too.
        await self.edit(run, 7, "Date", "yesterday-ish")
        self.assertEqual(await self.asks(run), {"invalid_date": 1})
        await self.edit(run, 7, "Date", "2026-06-02")
        res = await self.apply(run)
        self.assertEqual((res["skipped"]["count"], res["branches_created"], res["tax"]["missing"]), (0, [], 0))
        self.assertEqual(await self.one("select count(*) from branches where org_id=$1", self.org), 1)
        got = await self.many("""select count(*) n, sum(total) total, sum(tax) tax from sales where org_id=$1""", self.org)
        self.assertEqual((got[0]["n"], float(got[0]["total"]), float(got[0]["tax"])), (8, 104.4, 14.4))  # 18 x 5.800, 0.800 of it tax

    async def test_a_cell_left_unreadable_by_hand_never_becomes_a_sale(self):
        rows = [["U-1", "2026-06-01", "Rice", "1", "5.000", "0", "5.000", "Main"],
                ["U-2", "2026-06-01", "Rice", "1", "5.000", "0", "5.000", "Main"],
                ["U-3", "2026-06-01", "Rice", "1", "5.000", "0", "5.000", "Main"]]
        run = await self.clean(await self.upload(self.HAND_H, rows, self.HAND_F, "sales", "worse.csv"))
        await self.edit(run, 1, "Date", "soon")
        await self.edit(run, 2, "Qty", "")
        self.assertEqual(await self.asks(run), {"invalid_date": 1, "missing_required": 1})
        res = await self.apply(run)
        self.assertEqual(res["skipped"]["count"], 2)
        self.assertEqual([r["invoice_number"] for r in await self.many(
            "select invoice_number from sales where org_id=$1", self.org)], ["U-1"])

    async def test_a_long_list_of_new_items_does_not_hide_the_one_bad_date(self):
        rows = [[f"L-{i}", "2026-06-01", f"Item number {i}", "1", "5.000", "0", "5.000", "Main"] for i in range(620)]
        rows[600][1] = "31/13/2026"
        rows[610][1] = "32/12/2026"
        products = [["Seed item", "", "ZZ-1", "0.900", "1.250", "1", "5", "Main"]]
        await self.apply(await self.clean(await self.upload(PRODUCTS_H, products, PRODUCTS_F, "products", "seed.csv")))
        run = await self.clean(await self.upload(self.HAND_H, rows, self.HAND_F, "sales", "long.csv"))
        r = await data.get_run(run, self.ctx)
        self.assertGreater(r["stats"]["flag_count"], 500)
        self.assertEqual((await self.asks(run))["invalid_date"], 2)
        await self.edit(run, 600, "Date", "2026-06-01")
        self.assertEqual((await self.asks(run))["invalid_date"], 1)
        shown = [f["row"] for f in (await data.get_run(run, self.ctx))["stats"]["flags"] if f["reason"] == "invalid_date"]
        self.assertEqual(shown, [610])

    async def test_an_item_counted_at_zero_has_nothing_left_to_expire(self):
        head, fields = PRODUCTS_H + ["Expiry"], {**PRODUCTS_F, "Expiry": "expiry_date"}
        def item(sku, stock, day):
            return [f"Item {sku}", "", sku, "0.900", "1.250", stock, "5", "Main", day]
        async def left():
            return sorted((r["sku"], float(r["quantity"]), str(r["expiry_date"])) for r in await self.many(
                "select p.sku, b.quantity, b.expiry_date from inventory_batches b join products p on p.id=b.product_id where b.org_id=$1", self.org))
        await self.apply(await self.clean(await self.upload(head, [
            item("AA-1", "10", "2027-01-05"), item("BB-2", "4", "2027-01-06"), item("CC-3", "7", "2027-01-07")], fields, "products", "e1.csv")))
        before = [("AA-1", 10.0, "2027-01-05"), ("BB-2", 4.0, "2027-01-06"), ("CC-3", 7.0, "2027-01-07")]
        self.assertEqual(await left(), before)
        run2 = await self.clean(await self.upload(head, [
            item("AA-1", "0", "2027-01-05"), item("BB-2", "0", ""), item("CC-3", "7", "2027-01-07")], fields, "products", "e2.csv"))
        await self.apply(run2)
        self.assertEqual(await left(), before[2:])
        await data.undo_run(run2, self.ctx)
        self.assertEqual(await left(), before)

    # A product list says which category each item is in: it was read, shown as
    # recognised on the mapping screen, and dropped.
    async def test_a_payment_method_left_unanswered_is_kept_as_written(self):
        """"Cash", with its spelling fix neither approved nor rejected, was stored as not recorded."""
        head, fields = SALES_H + ["Paid by"], {**SALES_F, "Paid by": "payment_method"}
        rows = [r + [p] for r, p in zip(MILK_ROWS, ("Cash", "كاش", "Barter"))]
        got = await self.apply(await self.clean(await self.upload(head, rows, fields, "sales")))
        self.assertEqual({r["invoice_number"]: r["payment_method"] for r in await self.many(
            "select invoice_number, payment_method from sales where org_id=$1", self.org)},
            {"1001": "cash", "1002": "cash", "1003": "other"})
        self.assertEqual(got["imported"]["payment_other"], 1)

    async def test_a_product_list_brings_its_categories(self):
        head, fields = PRODUCTS_H + ["Category"], {**PRODUCTS_F, "Category": "category"}
        await self.apply(await self.clean(await self.upload(PRODUCTS_H, [
            ["Labneh 500g", "6281000011", "LAB-5", "1.700", "2.100", "", "", ""],
            ["Pita Large", "6281000012", "PIT-L", "0.300", "0.450", "", "", ""]], PRODUCTS_F, "products", "bare.csv")))
        async with self.pool.acquire() as c:   # the shop filed one of them itself
            own = await c.fetchval("insert into categories(org_id,name,name_ar) values($1,'Breads','خبز') returning id", self.org)
            await c.execute("update products set category_id=$2 where org_id=$1 and sku='PIT-L'", self.org, own)
        await self.apply(await self.clean(await self.upload(head, [
            ["Labneh 500g", "6281000011", "LAB-5", "1.700", "2.100", "", "", "", "Dairy"],
            ["Pita Large", "6281000012", "PIT-L", "0.300", "0.450", "", "", "", "Bakery"],
            ["Halloumi 250g", "6281000013", "HAL-2", "1.900", "2.350", "", "", "", "Dairy"]], fields, "products", "full.csv")))
        got = {r["sku"]: r["name"] for r in await self.many(
            "select p.sku, c.name from products p left join categories c on c.id=p.category_id where p.org_id=$1", self.org)}
        self.assertEqual(got, {"LAB-5": "Dairy", "HAL-2": "Dairy", "PIT-L": "Breads"})

    # One reorder level for the whole shop, written by a file with a row per branch.
    async def test_branch_minimums_add_up_to_the_shop_s_reorder_level(self):
        rows = [["Ketchup 500g", "6281000021", "KET-5", "0.900", "1.150", "18", "8", "Khalda"],
                ["Ketchup 500g", "6281000021", "KET-5", "0.900", "1.150", "16", "7", "Jubaiha"],
                ["Ketchup 500g", "6281000021", "KET-5", "0.900", "1.150", "12", "5", "Sweifieh"]]
        await self.apply(await self.clean(await self.upload(PRODUCTS_H, rows, PRODUCTS_F, "products", "a.csv")))
        level = "select reorder_level from products where org_id=$1 and sku='KET-5'"
        self.assertEqual(await self.one(level, self.org), 20)
        rows2 = [r[:6] + [str(int(r[6]) + 1)] + r[7:] for r in rows]
        run = await self.clean(await self.upload(PRODUCTS_H, rows2, PRODUCTS_F, "products", "b.csv"))
        await self.apply(run)
        self.assertEqual(await self.one(level, self.org), 23)
        await data.undo_run(run, self.ctx)
        self.assertEqual(await self.one(level, self.org), 20)

    async def test_undo_goes_back_past_every_cost_a_purchases_file_wrote(self):
        await self.apply(await self.clean(await self.upload(PRODUCTS_H, [
            ["Tahini 400g", "6281000031", "TAH-4", "1.500", "1.950", "", "", ""]], PRODUCTS_F, "products", "p.csv")))
        head = ["Invoice", "Date", "Supplier", "Item", "Barcode", "SKU", "Qty", "Unit Cost"]
        fields = {"Invoice": "invoice_number", "Date": "date", "Supplier": "supplier", "Item": "product",
                  "Barcode": "barcode", "SKU": "sku", "Qty": "quantity", "Unit Cost": "unit_price"}
        run = await self.clean(await self.upload(head, [
            [f"PI-{i}", f"2026-0{i}-05", "Levant", "Tahini 400g", "6281000031", "TAH-4", "10", cost]
            for i, cost in ((1, "1.520"), (2, "1.560"), (3, "1.600"))], fields, "purchases", "buy.csv"))
        await self.apply(run)
        cost = "select cost from products where org_id=$1 and sku='TAH-4'"
        self.assertEqual(await self.one(cost, self.org), Decimal("1.600"))
        await data.undo_run(run, self.ctx)
        self.assertEqual(await self.one(cost, self.org), Decimal("1.500"))

    # 11. undoing after later work
    async def test_undo_leaves_a_correction_made_after_the_import(self):
        base = [["حليب كامل الدسم 1 لتر", "6281000011", "MLK-FULL", "0.900", "1.250", "10", "5", "Main"]]
        await self.apply(await self.clean(await self.upload(PRODUCTS_H, base, PRODUCTS_F, "products", "p1.csv")))
        pid = await self.one("select id from products where org_id=$1", self.org)
        second = [["حليب كامل الدسم 1 لتر", "6281000011", "MLK-FULL", "1.100", "1.400", "40", "25", "Main"]]
        run2 = await self.clean(await self.upload(PRODUCTS_H, second, PRODUCTS_F, "products", "p2.csv"))
        await self.apply(run2)
        async with self.pool.acquire() as c:   # someone fixes the cost afterwards
            await c.execute("update products set cost=1.250 where id=$1", pid)
            await c.execute("update inventory_levels set quantity=37 where product_id=$1", pid)
        await data.undo_run(run2, self.ctx)
        self.assertEqual(await self.one("select cost from products where id=$1", pid), Decimal("1.250"))
        self.assertEqual(await self.one("select quantity from inventory_levels where product_id=$1", pid), 37)

    async def test_undo_keeps_a_customer_who_has_invoices_from_another_file(self):
        with_phone = [["1001", "2026-01-05", "Main", "حليب كامل الدسم 1 لتر", "6281000011", "MLK-FULL", "1", "1.250", "0.900"]]
        rows = [r + [] for r in with_phone]
        headers = SALES_H + ["Phone", "Customer"]
        fields = {**SALES_F, "Phone": "phone", "Customer": "customer_name"}
        first = [rows[0] + ["+962791234567", "Ali"]]
        run1 = await self.clean(await self.upload(headers, first, fields, "sales", "s1.csv"))
        await self.apply(run1)
        cust = await self.one("select id from customers where org_id=$1", self.org)
        later = [["2002", "2026-02-05", "Main", "أرز بسمتي 5 كغ", "", "RICE", "1", "7.500", "5.000",
                  "+962791234567", "Ali"]]
        await self.apply(await self.clean(await self.upload(headers, later, fields, "sales", "s2.csv")))
        res = await data.undo_run(run1, self.ctx)
        self.assertEqual(res["kept"].get("customers"), 1)
        self.assertEqual(await self.one("select count(*) from customers where id=$1", cust), 1)
        self.assertEqual(await self.one("select customer_id from sales where org_id=$1", self.org), cust)

    async def test_undo_takes_back_the_staff_and_categories_the_file_created(self):
        headers, fields = SALES_H + ["Cashier", "Category"], {**SALES_F, "Cashier": "cashier", "Category": "category"}
        row = lambda no, day, who, cat: [no, day, "Main", "Tea " + cat, "", "T-" + cat, "1", "1.250", "0.900", who, cat]
        await self.apply(await self.clean(await self.upload(headers, [row("1", "2026-01-05", "Issam", "Drinks")], fields, "sales", "s1.csv")))
        run = await self.clean(await self.upload(headers, [row("2", "2026-02-05", "Test Cashier", "Tests"),
                                                           row("3", "2026-02-06", "Issam", "Drinks")], fields, "sales", "s2.csv"))
        await self.apply(run)
        self.assertEqual(await self.one("select count(*) from employees where org_id=$1", self.org), 2)
        await data.undo_run(run, self.ctx)
        self.assertEqual([r["full_name"] for r in await self.many("select full_name from employees where org_id=$1", self.org)], ["Issam"])
        self.assertEqual([r["name"] for r in await self.many("select name from categories where org_id=$1", self.org)], ["Drinks"])

    def _staffed(self):
        headers, fields = SALES_H + ["Cashier", "Category"], {**SALES_F, "Cashier": "cashier", "Category": "category"}
        return headers, fields, lambda no, day, who, cat: [no, day, "Main", "Tea " + cat, "", "T-" + cat, "1", "1.250", "0.900", who, cat]

    async def _import(self, rows, name):
        headers, fields, _ = self._staffed()
        run = await self.clean(await self.upload(headers, rows, fields, "sales", name))
        await self.apply(run)
        return run

    async def test_undo_leaves_a_namesake_someone_else_added(self):
        """The till adds its own "Rana" at another branch: same name, not this file's."""
        row = self._staffed()[2]
        early = await self.one("insert into employees(org_id,full_name) values($1,'Lina') returning id", self.org)
        run = await self._import([row("1", "2026-01-05", "Rana", "Tests"), row("2", "2026-01-05", "Lina", "Tests")], "s1.csv")
        till = await self.one("insert into employees(org_id,full_name) values($1,'Rana') returning id", self.org)
        same = await self.one("insert into categories(org_id,name) values($1,'Tests') returning id", self.org)
        res = await data.undo_run(run, self.ctx)
        self.assertEqual({r["id"] for r in await self.many("select id from employees where org_id=$1", self.org)}, {early, till})
        self.assertEqual([r["id"] for r in await self.many("select id from categories where org_id=$1", self.org)], [same])
        self.assertEqual((res["employees_removed"], res["categories_removed"]), (1, 1))

    async def test_undo_keeps_staff_and_categories_that_later_work_uses(self):
        row = self._staffed()[2]
        run = await self._import([row("1", "2026-01-05", "Rana", "Drinks"), row("2", "2026-01-05", "Huda", "Shelf")], "s1.csv")
        await self._import([row("3", "2026-02-05", "Rana", "Drinks")], "s2.csv")
        shelf = await self.one("select id from categories where org_id=$1 and name='Shelf'", self.org)
        await self.one("insert into categories(org_id,name,parent_id) values($1,'Top shelf',$2) returning id", self.org, shelf)
        res = await data.undo_run(run, self.ctx)
        self.assertEqual([r["full_name"] for r in await self.many("select full_name from employees where org_id=$1", self.org)], ["Rana"])
        self.assertEqual({r["name"] for r in await self.many("select name from categories where org_id=$1", self.org)}, {"Drinks", "Shelf", "Top shelf"})
        self.assertEqual(await self.one("select count(*) from sales where org_id=$1 and employee_id is null", self.org), 0)
        self.assertEqual((res["employees_removed"], res["categories_removed"]), (1, 0))

    async def test_undo_of_an_import_from_before_ids_were_kept_takes_only_that_moment_s_staff(self):
        row = self._staffed()[2]
        run = await self._import([row("1", "2026-01-05", "Rana", "Tests")], "s1.csv")
        async with self.pool.acquire() as c:
            await c.execute("update cleaning_runs set stats = stats - 'employee_ids_created' - 'category_ids_created' where id=$1", run)
        till = await self.one("insert into employees(org_id,full_name) values($1,'Rana') returning id", self.org)
        await data.undo_run(run, self.ctx)
        self.assertEqual([r["id"] for r in await self.many("select id from employees where org_id=$1", self.org)], [till])
        self.assertEqual(await self.one("select count(*) from categories where org_id=$1", self.org), 1)     # unknown, so left

    async def test_undo_then_import_again_then_undo_ends_where_it_started(self):
        row = self._staffed()[2]
        run = await self._import([row("1", "2026-01-05", "Rana", "Tests")], "s1.csv")
        await data.undo_run(run, self.ctx)
        await self.apply(run)
        self.assertEqual(await self.one("select count(*) from employees where org_id=$1", self.org), 1)
        await data.undo_run(run, self.ctx)
        for table in ("employees", "categories", "products", "sales"):
            self.assertEqual(await self.one(f"select count(*) from {table} where org_id=$1", self.org), 0, table)

    async def _ids(self, table):
        return {r["id"] for r in await self.many(f"select id from {table} where org_id=$1", self.org)}

    async def test_deleting_a_file_never_touches_what_it_did_not_create(self):
        """Same names in the file, on records that were there before: an idle branch and a new hire."""
        headers, fields, row = self._staffed()
        for table, name in (("branches", "name"), ("employees", "full_name"), ("categories", "name")):
            value = {"branches": "Main", "employees": "New Hire", "categories": "Drinks"}[table]
            await self.one(f"insert into {table}(org_id,{name}) values($1,$2) returning id", self.org, value)
        before = {t: await self._ids(t) for t in ("branches", "employees", "categories")}
        never = await self.upload(headers, [row("1", "2026-01-05", "New Hire", "Drinks")], fields, "sales", "never.csv")
        await data.delete_upload(str(never), self.ctx)
        self.assertEqual({t: await self._ids(t) for t in before}, before)
        up = await self.upload(headers, [row("2", "2026-01-06", "New Hire", "Drinks")], fields, "sales", "undone.csv")
        run = await self.clean(up)
        await self.apply(run)
        await data.undo_run(run, self.ctx)
        await data.delete_upload(str(up), self.ctx)
        self.assertEqual({t: await self._ids(t) for t in before}, before)

    async def test_deleting_an_imported_file_takes_what_it_did_create(self):
        headers, fields, row = self._staffed()
        kept = await self.one("insert into branches(org_id,name) values($1,'Khalda') returning id", self.org)
        rows = [row("1", "2026-01-05", "Rana", "Tests")]
        rows[0][2] = "Sweifieh"
        up = await self.upload(headers, rows, fields, "sales", "s.csv")
        await self.apply(await self.clean(up))
        self.assertEqual(len(await self._ids("branches")), 2)
        res = await data.delete_upload(str(up), self.ctx)
        self.assertEqual((res["deleted"]["branches"], res["deleted"]["employees"], res["deleted"]["categories"]), (1, 1, 1))
        self.assertEqual(await self._ids("branches"), {kept})

    # 12. organizations are apart
    async def test_two_organizations_do_not_see_each_other_s_files(self):
        await self.apply(await self.clean(await self.upload(SALES_H, MILK_ROWS, SALES_F, "sales", "shared.csv")))
        other = await self._org("Other Synthetic Co")
        ctx2 = types.SimpleNamespace(org_id=str(other), role="owner",
                                     user=types.SimpleNamespace(id=str(self.user)), can=lambda p: True)
        up = await self.upload(SALES_H, MILK_ROWS, SALES_F, "sales", "shared.csv", ctx=ctx2)
        res = await self.apply(await self.clean(up, ctx2), ctx2)   # same content, another org: imports
        self.assertEqual(res["imported"]["sales"], 3)
        self.assertEqual(await self.one("select count(*) from sales where org_id=$1", other), 3)
        self.assertEqual(await self.one("select count(*) from sales where org_id=$1", self.org), 3)

    async def test_the_fingerprint_lookup_uses_its_index(self):
        await self.upload(SALES_H, MILK_ROWS, SALES_F, "sales")
        async with self.pool.acquire() as c:
            # On a table of a few rows the planner reads them all, and it is right to;
            # what matters is that the index is there and serves this exact predicate.
            await c.execute("set local enable_seqscan = off")
            plan = "\n".join(r["QUERY PLAN"] for r in await c.fetch(
                "explain select id from uploads where org_id=$1 and content_hash = $2",
                self.org, "x" * 64))
        self.assertIn("uploads_org_content_hash", plan)


class TheGuardItself(unittest.TestCase):
    """Runs with no database: what the suite will and will not connect to."""

    def test_a_loopback_server_is_allowed(self):
        for url in ("postgresql://postgres:postgres@localhost:5432/postgres",
                    "postgresql://postgres@127.0.0.1:5432/idrak_test_x",
                    "postgresql://postgres@[::1]:5432/postgres"):
            self.assertIsNone(_url_reason(url), url)

    def test_a_managed_host_is_refused_even_with_consent(self):
        with mock.patch.object(sys.modules[__name__], "ALLOW_REMOTE", _CONSENT):
            for url in ("postgresql://postgres:p@db.abcdefgh.supabase.co:5432/postgres",
                        "postgresql://u:p@ep-cool.eu-central-1.aws.neon.tech/neondb",
                        "postgresql://u:p@idrak.cvabcd.eu-west-1.rds.amazonaws.com:5432/postgres"):
                self.assertIn("managed providers", _url_reason(url) or "", url)

    def test_any_other_remote_host_needs_the_exact_consent(self):
        url = "postgresql://postgres:p@10.0.0.9:5432/postgres"
        with mock.patch.object(sys.modules[__name__], "ALLOW_REMOTE", ""):
            self.assertIn("not a loopback address", _url_reason(url) or "")
        with mock.patch.object(sys.modules[__name__], "ALLOW_REMOTE", "1"):
            self.assertIn("not a loopback address", _url_reason(url) or "")
        with mock.patch.object(sys.modules[__name__], "ALLOW_REMOTE", _CONSENT):
            self.assertIsNone(_url_reason(url))

    def test_the_name_postgres_alone_grants_nothing(self):
        # The old guard passed this URL: the database is called postgres, as on
        # every managed host, production included.
        self.assertIsNotNone(_url_reason("postgresql://u:p@db.xyz.supabase.co:5432/postgres"))

    async def _verify(self, answers):
        conn = mock.AsyncMock()
        conn.fetch = mock.AsyncMock(return_value=answers.get("tables", []))
        conn.fetchval = mock.AsyncMock(side_effect=answers.get("vals", [0]))
        await verify_throwaway(conn)

    def test_a_server_holding_idrak_tables_is_refused_before_any_ddl(self):
        with self.assertRaises(RuntimeError) as cm:
            asyncio.run(self._verify({"tables": [{"table_schema": "public", "table_name": "sale_items"}]}))
        self.assertIn("real", str(cm.exception))

    def test_a_supabase_project_with_accounts_is_refused(self):
        with self.assertRaises(RuntimeError) as cm:
            asyncio.run(self._verify({"vals": [1, 3]}))   # auth.users exists, 3 accounts
        self.assertIn("Supabase", str(cm.exception))

    def test_an_empty_server_passes(self):
        asyncio.run(self._verify({"vals": [0]}))

    def test_only_a_name_this_suite_generated_can_be_dropped(self):
        self.assertTrue(_TEST_DB.match("idrak_test_0123456789"))
        for bad in ("postgres", "idrak", "idrak_test", "idrak_test_short", "template1"):
            self.assertIsNone(_TEST_DB.match(bad), bad)


if __name__ == "__main__":
    unittest.main()
