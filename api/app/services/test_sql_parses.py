"""Every query the money fixes touch is parsed by PostgreSQL's own grammar.

Run from api/:  python -m unittest app.services.test_sql_parses
Needs pglast (libpg_query, the server's real parser):  pip install pglast
Skipped, not failed, where it isn't installed — it is a dev tool, not a runtime
dependency, so CI without it loses this check but nothing else.

A1, A2 and A3 rewrote eight analytics sums and added a CTE join to four of
them. Those statements had never been through a PostgreSQL parser: the earlier
guard counted parentheses, which a misplaced comma or a stray alias walks past.
This captures the SQL each changed endpoint actually builds — fragments
substituted, $n in place — and parses it.

What this is not: the parser checks grammar, not that a column exists or a join
resolves. Running these against a database with the schema is still the only
thing that proves those, and this file does not claim to replace it.
"""

import datetime as dt
import types
import unittest
import uuid
from unittest import mock

try:
    from pglast import parse_sql
    from pglast.parser import ParseError
    HAVE_PGLAST = True
except ImportError:                                    # pragma: no cover
    HAVE_PGLAST = False

CTX = types.SimpleNamespace(org_id=str(uuid.uuid4()), role="owner",
                            user=types.SimpleNamespace(id=str(uuid.uuid4())), can=lambda perm: True)


async def capture(call):
    """Every SQL string an endpoint issues, with empty results underneath."""
    seen: list[str] = []

    async def grab(sql, *a):
        seen.append(sql)
        return []

    async def grab_one(sql, *a):
        seen.append(sql)
        return None

    from app import db
    with mock.patch.object(db, "fetch", grab), mock.patch.object(db, "fetchrow", grab_one), \
            mock.patch.object(db, "fetchval", grab_one), mock.patch.object(db, "cache_get", lambda *a: None), \
            mock.patch.object(db, "cache_set", lambda k, v: v):
        try:
            await call()
        except Exception:
            pass                                       # empty fixtures; we want the SQL
    return seen


@unittest.skipUnless(HAVE_PGLAST, "pglast not installed")
class ThePostgresGrammarAcceptsThem(unittest.IsolatedAsyncioTestCase):
    def _parse_all(self, sqls, where):
        self.assertTrue(sqls, f"no SQL captured from {where}")
        for sql in sqls:
            with self.subTest(where=where, sql=sql[:90].replace("\n", " ")):
                try:
                    parse_sql(sql)
                except ParseError as exc:
                    self.fail(f"{where}: PostgreSQL rejects this statement — {exc}\n\n{sql}")

    async def test_dashboard(self):
        """The KPI, trend, product, category and channel sums — six of the eight."""
        from app.services import insights
        self._parse_all(await capture(lambda: insights.dashboard.__wrapped__(
            CTX.org_id, 30, None, dt.date(2026, 1, 1), dt.date(2026, 1, 31))), "insights.dashboard")

    async def test_products_list(self):
        """A1's allocation join and A3's realised margin, in one statement."""
        from app.routers import workspace
        self._parse_all(await capture(lambda: workspace.products(ctx=CTX)), "workspace.products")

    async def test_branches(self):
        """The branch margin, keyed on branch_id with the org passed as $3."""
        from app.routers import workspace
        self._parse_all(await capture(lambda: workspace.branches(ctx=CTX)), "workspace.branches")

    async def test_leaks(self):
        from app.services import insights
        self._parse_all(await capture(lambda: insights.leaks.__wrapped__(CTX.org_id)), "insights.leaks")

    async def test_leaks_with_the_shrinkage_gate_open(self):
        """Gated off today, so parse it deliberately: a statement nobody runs is
        still a statement somebody will turn on."""
        from app.services import insights
        with mock.patch.object(insights, "SHRINKAGE_ENABLED", True):
            self._parse_all(await capture(lambda: insights.leaks.__wrapped__(CTX.org_id)), "insights.leaks (gate open)")

    async def test_compliance(self):
        from app.services import insights
        self._parse_all(await capture(lambda: insights.compliance.__wrapped__(CTX.org_id, 90)), "insights.compliance")

    async def test_forecast(self):
        from app.services import insights
        self._parse_all(await capture(lambda: insights.forecast.__wrapped__(CTX.org_id)), "insights.forecast")

    async def test_reorder(self):
        from app.services import insights
        self._parse_all(await capture(lambda: insights.reorder.__wrapped__(CTX.org_id)), "insights.reorder")


@unittest.skipUnless(HAVE_PGLAST, "pglast not installed")
class TheContractFragmentsAreValidOnTheirOwn(unittest.TestCase):
    """Each salesnet fragment, wrapped in the smallest statement that uses it,
    so a broken fragment is named rather than hidden inside a 40-line query."""

    def _ok(self, sql, name):
        try:
            parse_sql(sql)
        except ParseError as exc:
            self.fail(f"salesnet.{name} does not parse — {exc}\n\n{sql}")

    def test_net_sale_and_sale_profit(self):
        from app.services import salesnet as N
        self._ok(f"select {N.NET_SALE}, {N.COLLECTED}, {N.SALE_DISCOUNT} from sales s", "NET_SALE / COLLECTED")
        self._ok(f"select {N.GROUP_PROFIT}, {N.GROUP_COSTED} from sales s cross join lateral {N.SALE_MONEY}",
                 "SALE_MONEY / GROUP_PROFIT")

    def test_line_allocation_with_its_denominator(self):
        from app.services import salesnet as N
        self._ok(f"select {N.NET_LINE}, {N.LINE_PROFIT} from sale_items si "
                 f"join sales s on s.id=si.sale_id join {N.line_gross()} lg on lg.sale_id=si.sale_id",
                 "NET_LINE / LINE_PROFIT")

    def test_the_denominator_for_a_branch_keyed_query(self):
        from app.services import salesnet as N
        self._ok(f"select 1 from {N.line_gross('$3')} lg", "line_gross($3)")

    def test_the_sign_and_counted_predicates(self):
        from app.services import salesnet as N
        self._ok(f"select sum({N.SIGN}) from sales s where {N.COUNTED}", "SIGN / COUNTED")
