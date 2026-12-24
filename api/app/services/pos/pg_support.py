"""Synthetic Connect fixtures on an isolated, loopback-only PostgreSQL server."""

import asyncio
import unittest
import uuid
from unittest import mock
from urllib.parse import urlsplit

import asyncpg

from app import db
from app.routers import test_import_integration as imports


@unittest.skipUnless(imports.ADMIN_URL, "IDRAK_TEST_DATABASE_URL is required for PostgreSQL")
class ConnectPostgresCase(unittest.IsolatedAsyncioTestCase):
    @classmethod
    def setUpClass(cls):
        url = urlsplit(imports.ADMIN_URL)
        if (url.scheme not in {"postgresql", "postgres"} or url.query or url.fragment
                or url.hostname not in {"127.0.0.1", "localhost", "::1"}):
            raise RuntimeError("Connect tests require a loopback PostgreSQL URL without overrides")
        cls.db_name = "idrak_test_" + uuid.uuid4().hex[:10]
        cls.url = url._replace(path="/" + cls.db_name).geturl()
        asyncio.run(cls._build())

    @classmethod
    async def _build(cls):
        admin = await asyncpg.connect(imports.ADMIN_URL)
        try:
            await imports.verify_throwaway(admin)
            await admin.execute(f'CREATE DATABASE "{cls.db_name}"')
            cls.addClassCleanup(lambda: asyncio.run(cls._drop()))
            for role in ("anon", "authenticated", "service_role"):
                if not await admin.fetchval("SELECT 1 FROM pg_roles WHERE rolname=$1", role):
                    await admin.execute(f"CREATE ROLE {role} NOLOGIN NOINHERIT")
        finally:
            await admin.close()
        conn = await asyncpg.connect(cls.url)
        try:
            await conn.execute("CREATE SCHEMA auth; CREATE TABLE auth.users(id uuid PRIMARY KEY, email text)")
            await imports.RealDatabase._migrate(conn)
        finally:
            await conn.close()

    @classmethod
    async def _drop(cls):
        if not imports._TEST_DB.fullmatch(cls.db_name):
            raise RuntimeError("Unexpected test database name")
        admin = await asyncpg.connect(imports.ADMIN_URL)
        try:
            await admin.execute(f'DROP DATABASE "{cls.db_name}"')
        finally:
            await admin.close()

    async def asyncSetUp(self):
        self.pool = await asyncpg.create_pool(self.url, min_size=1, max_size=8, init=db._init_conn)
        self.addAsyncCleanup(self.pool.close)
        self.enterContext(mock.patch.object(db, "_pool", self.pool))
        self.org = await self.pool.fetchval("INSERT INTO organizations(name) VALUES('Test shop') RETURNING id")
        self.addAsyncCleanup(self.pool.execute, "DELETE FROM organizations WHERE id=$1", self.org)
        self.connection_id = await self.pool.fetchval(
            """INSERT INTO pos_connections(org_id, provider_code, account_ref, display_name, status)
               VALUES($1, 'loyverse', $2, 'Test merchant', 'connected') RETURNING id""",
            self.org, str(uuid.uuid4()))
