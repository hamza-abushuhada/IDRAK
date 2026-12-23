"""The money contract: a discount comes off revenue exactly once, in every source.

Run from api/:  python -m unittest app.services.test_sales_money

Sales reach sale_items through two writers that store line money in opposite
conventions (see the contract in app/services/salesnet.py):

    file import  line_total is GROSS, the discount sits beside it
    POS sync     line_total is already NET of the line discount

so no analytics query may subtract sale_items.discount: on a file import with
amount discounts that column holds the invoice discount repeated on every line,
and on a POS sale the discount is already gone from line_total.

These tests drive the real writers — app.routers.data.apply_run for files and
app.services.pos.model for POS — then apply the contract and check the net
revenue to the fils. They also guard the queries themselves, so a new profit
sum written the old way fails here instead of in production.
"""

import io
import pathlib
import re
import types
import unittest
import uuid
from decimal import Decimal
from unittest import mock

from app.cleaning.fields import ENTITY_KEY, field_signature
from app.routers import data
from app.services import salesnet as N
from app.services.pos import model

CTX = types.SimpleNamespace(org_id=str(uuid.uuid4()), role="owner",
                            user=types.SimpleNamespace(id=str(uuid.uuid4())), can=lambda perm: True)

D = Decimal


# --------------------------------------------------------------------------
# harness: run the real file import against a fake connection
# --------------------------------------------------------------------------
class FakeConn:
    def __init__(self):
        self.copies: dict[str, list[dict]] = {}
        self.inserts: list[tuple[str, tuple]] = []
        self.executed: list[tuple[str, object]] = []

    async def fetch(self, sql, *args):
        return []

    async def fetchrow(self, sql, *args):
        return None

    async def fetchval(self, sql, *args):
        if "returning id" in sql:
            self.inserts.append((sql.split("into", 1)[1].split("(", 1)[0].strip(), args))
            return uuid.uuid4()
        return None

    async def execute(self, sql, *args):
        self.executed.append((sql, args))
        return "DELETE 0"

    async def executemany(self, sql, records):
        self.executed.append((sql, list(records)))

    async def copy_records_to_table(self, table, records, columns):
        self.copies.setdefault(table, []).extend(dict(zip(columns, r)) for r in records)


class _Tx:
    def __init__(self, conn):
        self.conn = conn

    async def __aenter__(self):
        return self.conn

    async def __aexit__(self, *exc):
        return False


async def import_sales(headers, rows, fields):
    """Run the real importer over `rows` and return its sales and sale_items."""
    conn = FakeConn()
    mapping = {h: {"field": f, "confidence": 1.0, "source": "user"} for h, f in fields.items()}
    mapping[ENTITY_KEY] = {"entity": "sales", "fields": field_signature(mapping)}
    run_row = {"columns": headers, "mapping": mapping, "entity": "sales", "stats": {"entity": "sales"},
               "imported_at": None, "reverted_at": None, "upload_id": str(uuid.uuid4()), "file_name": "f.csv",
               "batch_id": None, "score_before": {"score": 50}, "score_after": {"score": 90},
               "content_hash": data.content_hash(headers, rows)}
    async def fetchrow(sql, *a):
        if "cleaning_runs" in sql:
            return run_row
        if "upload_data" in sql:
            return {"raw_rows": rows}
        return None

    with mock.patch.object(data.db, "fetchrow", fetchrow), \
            mock.patch.object(data.db, "fetch", mock.AsyncMock(return_value=[])), \
            mock.patch.object(data.db, "execute", mock.AsyncMock()), \
            mock.patch.object(data.db, "audit", mock.AsyncMock()), \
            mock.patch.object(data.db, "cache_clear", lambda: None), \
            mock.patch.object(data.db, "transaction", lambda: _Tx(conn)):
        await data.apply_run("r1", CTX)
    return conn.copies.get("sales", []), conn.copies.get("sale_items", [])


def net_of(sale, items):
    """The contract applied to one stored sale: header net, and the sum of its
    allocated line revenues. The two must agree to the fils."""
    mine = [i for i in items if i["sale_id"] == sale["id"]]
    g = sum((D(str(i["line_total"])) for i in mine), D("0"))
    header = N.sale_net_revenue(sale["subtotal"], sale["discount"])
    # Sum the exact shares, then round once — the aggregate is what reports show.
    lines = N._q3(sum((N.line_net_revenue(i["line_total"], sale["subtotal"], sale["discount"], g)
                       for i in mine), D("0")))
    return header, lines, mine


# --------------------------------------------------------------------------
# source 1 — file import, percentage discounts
# --------------------------------------------------------------------------
class FilePercentDiscount(unittest.IsolatedAsyncioTestCase):
    """One invoice, two lines, 10% off each. Gross 10.000, discount 1.000."""

    H = ["Invoice", "Date", "Branch", "Item", "Qty", "Price", "Cost", "Discount", "Payment"]
    F = {"Invoice": "invoice_number", "Date": "date", "Branch": "branch", "Item": "product", "Qty": "quantity",
         "Price": "unit_price", "Cost": "cost", "Discount": "discount", "Payment": "payment_method"}
    ROWS = [["7", "2026-03-01", "Khalda", "Tea", "2", "2.000", "1.000", "10%", "cash"],
            ["7", "2026-03-01", "Khalda", "Soap", "3", "2.000", "1.500", "10%", "cash"]]

    async def asyncSetUp(self):
        self.sales, self.items = await import_sales(self.H, self.ROWS, self.F)
        self.sale = self.sales[0]

    async def test_the_file_writer_stores_gross_line_totals(self):
        self.assertEqual(sorted(D(str(i["line_total"])) for i in self.items), [D("4.000"), D("6.000")])
        self.assertEqual(self.sale["subtotal"], D("10.000"))

    async def test_the_discount_is_on_the_sale_once_and_the_total_is_net(self):
        self.assertEqual(self.sale["discount"], D("1.000"))
        self.assertEqual(self.sale["total"], D("9.000"))

    async def test_the_contract_takes_the_discount_off_once(self):
        header, lines, _ = net_of(self.sale, self.items)
        self.assertEqual(header, D("9.000"))
        self.assertEqual(lines, D("9.000"))

    async def test_summing_line_totals_alone_overstates_revenue(self):
        """The bug being fixed: the old queries summed line_total and kept the discount."""
        raw = sum((D(str(i["line_total"])) for i in self.items), D("0"))
        self.assertEqual(raw, D("10.000"))
        self.assertEqual(raw - net_of(self.sale, self.items)[0], self.sale["discount"])

    async def test_profit_is_net_revenue_minus_cost(self):
        header, _, mine = net_of(self.sale, self.items)
        cogs = sum((D(str(i["unit_cost"])) * D(str(i["quantity"])) for i in mine), D("0"))
        self.assertEqual(cogs, D("6.500"))          # 2x1.000 + 3x1.500
        self.assertEqual(header - cogs, D("2.500"))  # not 3.500


# --------------------------------------------------------------------------
# source 2 — file import, an amount discount repeated on every row
# --------------------------------------------------------------------------
class FileAmountDiscount(unittest.IsolatedAsyncioTestCase):
    """The landmine. The file carries one invoice discount of 1.500 and repeats
    it on all three rows; the importer stores it on every line but counts it
    once on the sale. Subtracting sale_items.discount would take 4.500."""

    H = ["Invoice", "Date", "Branch", "Item", "Qty", "Price", "Cost", "Discount", "Payment"]
    F = FilePercentDiscount.F
    ROWS = [["8", "2026-03-02", "Khalda", "Tea", "1", "5.000", "2.000", "1.500", "cash"],
            ["8", "2026-03-02", "Khalda", "Soap", "1", "5.000", "2.000", "1.500", "cash"],
            ["8", "2026-03-02", "Khalda", "Rice", "1", "5.000", "2.000", "1.500", "cash"]]

    async def asyncSetUp(self):
        self.sales, self.items = await import_sales(self.H, self.ROWS, self.F)
        self.sale = self.sales[0]

    async def test_the_sale_carries_the_invoice_discount_once(self):
        self.assertEqual(self.sale["subtotal"], D("15.000"))
        self.assertEqual(self.sale["discount"], D("1.500"))
        self.assertEqual(self.sale["total"], D("13.500"))

    async def test_sale_items_discount_is_not_a_line_discount_here(self):
        """Documents why the contract never reads this column."""
        self.assertEqual([D(str(i["discount"])) for i in self.items], [D("1.500")] * 3)
        self.assertEqual(sum((D(str(i["discount"])) for i in self.items), D("0")), D("4.500"))
        self.assertNotEqual(sum((D(str(i["discount"])) for i in self.items), D("0")), self.sale["discount"])

    async def test_the_contract_still_takes_it_off_once(self):
        header, lines, _ = net_of(self.sale, self.items)
        self.assertEqual(header, D("13.500"))
        self.assertEqual(lines, D("13.500"))

    async def test_subtracting_the_line_column_would_triple_the_discount(self):
        wrong = sum((D(str(i["line_total"])) - D(str(i["discount"])) for i in self.items), D("0"))
        self.assertEqual(wrong, D("10.500"))
        self.assertEqual(net_of(self.sale, self.items)[0] - wrong, D("3.000"))


# --------------------------------------------------------------------------
# source 3 — POS sync (Loyverse / Demo / Lab all build model.Sale)
# --------------------------------------------------------------------------
def pos_rows(sale: model.Sale):
    """What pipeline._apply_sale writes for a model.Sale, as plain dicts."""
    sid = uuid.uuid4()
    header = {"id": sid, "subtotal": sale.subtotal(), "discount": sale.discount,
              "tax": sale.tax, "total": sale.total(), "status": sale.status}
    items = [{"sale_id": sid, "quantity": l.quantity, "unit_price": l.unit_price,
              "unit_cost": l.unit_cost, "discount": l.discount, "line_total": l.line_total()}
             for l in sale.lines]
    return header, items


def pline(name, qty, price, cost, disc="0"):
    return model.SaleLine(product=model.ProductRef(name=name), quantity=D(qty),
                          unit_price=D(price), unit_cost=D(cost), discount=D(disc))


def psale(lines, status="completed", discount="0", tax="0", number="L1"):
    return model.Sale(external_id=number, invoice_number=number,
                      occurred_at="2026-03-03T10:00:00", lines=lines, branch="Khalda",
                      payment_method="cash", discount=D(discount), tax=D(tax), status=status)


class PosLineDiscount(unittest.TestCase):
    """Loyverse folds receipt discounts into the lines and leaves sale.discount 0."""

    def setUp(self):
        self.sale = psale([pline("Tea", "2", "2.000", "1.000", "0.400"),
                           pline("Soap", "3", "2.000", "1.500", "0.600")])
        self.header, self.items = pos_rows(self.sale)

    def test_the_pos_writer_stores_net_line_totals(self):
        self.assertEqual([i["line_total"] for i in self.items], [D("3.600"), D("5.400")])
        self.assertEqual(self.header["subtotal"], D("9.000"))
        self.assertEqual(self.header["discount"], D("0"))

    def test_the_contract_changes_nothing_for_pos(self):
        header, lines, _ = net_of(self.header, self.items)
        self.assertEqual(header, D("9.000"))
        self.assertEqual(lines, D("9.000"))
        self.assertEqual(lines, sum((i["line_total"] for i in self.items), D("0")))

    def test_subtracting_the_line_column_would_take_the_discount_twice(self):
        wrong = sum((i["line_total"] - i["discount"] for i in self.items), D("0"))
        self.assertEqual(wrong, D("8.000"))
        self.assertEqual(net_of(self.header, self.items)[0] - wrong, D("1.000"))

    def test_profit_matches_the_file_import_for_the_same_basket(self):
        """Same goods, same prices, same 10% off: both sources must agree."""
        header, _, mine = net_of(self.header, self.items)
        cogs = sum((i["unit_cost"] * i["quantity"] for i in mine), D("0"))
        self.assertEqual(header - cogs, D("2.500"))


class PosInvoiceDiscountOnTop(unittest.TestCase):
    """A source that also sends an invoice-level discount: it must come off once
    and be spread over the lines."""

    def setUp(self):
        self.sale = psale([pline("Tea", "1", "6.000", "2.000"),
                           pline("Soap", "1", "4.000", "1.000")], discount="1.000")
        self.header, self.items = pos_rows(self.sale)

    def test_header(self):
        self.assertEqual((self.header["subtotal"], self.header["discount"], self.header["total"]),
                         (D("10.000"), D("1.000"), D("9.000")))

    def test_allocation_splits_it_by_line_value(self):
        _, _, mine = net_of(self.header, self.items)
        shares = [N.line_net_revenue(i["line_total"], self.header["subtotal"], self.header["discount"],
                                     D("10.000"), places=3) for i in mine]
        self.assertEqual(shares, [D("5.400"), D("3.600")])
        self.assertEqual(sum(shares, D("0")), D("9.000"))


# --------------------------------------------------------------------------
# refunds and voids
# --------------------------------------------------------------------------
class RefundsAndVoids(unittest.IsolatedAsyncioTestCase):
    H = FilePercentDiscount.H
    F = FilePercentDiscount.F
    # invoice 9 sells two lines; invoice 9 also carries one negative line (a return)
    ROWS = [["9", "2026-03-04", "Khalda", "Tea", "2", "2.000", "1.000", "10%", "cash"],
            ["9", "2026-03-04", "Khalda", "Soap", "3", "2.000", "1.500", "10%", "cash"],
            ["9", "2026-03-04", "Khalda", "Tea", "-1", "2.000", "1.000", "", "cash"]]

    async def asyncSetUp(self):
        self.sales, self.items = await import_sales(self.H, self.ROWS, self.F)

    async def test_a_negative_line_becomes_its_own_return_document(self):
        statuses = sorted(s["status"] for s in self.sales)
        self.assertEqual(statuses, ["completed", "returned"])

    async def test_a_file_return_carries_no_discount_so_the_contract_is_identity(self):
        ret = next(s for s in self.sales if s["status"] == "returned")
        header, lines, mine = net_of(ret, self.items)
        self.assertEqual(ret["discount"], D("0"))
        self.assertEqual(header, D("2.000"))
        self.assertEqual(lines, D("2.000"))
        self.assertEqual(lines, sum((D(str(i["line_total"])) for i in mine), D("0")))

    async def test_net_of_returns_is_the_completed_sale_minus_the_return(self):
        comp = next(s for s in self.sales if s["status"] == "completed")
        ret = next(s for s in self.sales if s["status"] == "returned")
        net = net_of(comp, self.items)[0] - net_of(ret, self.items)[0]
        self.assertEqual(net, D("7.000"))   # 9.000 kept - 2.000 given back

    def test_a_partial_pos_refund_is_valued_on_its_own_lines(self):
        full = psale([pline("Tea", "2", "2.000", "1.000", "0.400"),
                      pline("Soap", "3", "2.000", "1.500", "0.600")])
        part = psale([pline("Tea", "1", "2.000", "1.000", "0.200")], status="returned", number="L1-R")
        fh, fi = pos_rows(full)
        rh, ri = pos_rows(part)
        self.assertEqual(net_of(rh, ri)[0], D("1.800"))
        self.assertEqual(net_of(fh, fi)[0] - net_of(rh, ri)[0], D("7.200"))

    def test_a_full_pos_refund_cancels_the_sale_exactly(self):
        lines = [pline("Tea", "2", "2.000", "1.000", "0.400"), pline("Soap", "3", "2.000", "1.500", "0.600")]
        full = psale(lines)
        back = psale([pline("Tea", "2", "2.000", "1.000", "0.400"),
                      pline("Soap", "3", "2.000", "1.500", "0.600")], status="returned", number="L1-R")
        fh, fi = pos_rows(full)
        rh, ri = pos_rows(back)
        self.assertEqual(net_of(fh, fi)[0] - net_of(rh, ri)[0], D("0.000"))

    def test_a_void_is_excluded_by_sign_not_by_the_contract(self):
        void = psale([pline("Tea", "2", "2.000", "1.000", "0.400")], status="void")
        vh, vi = pos_rows(void)
        self.assertEqual(net_of(vh, vi)[0], D("3.600"))     # the contract still values it
        self.assertIn("when s.status='completed' then 1", N.SIGN)
        self.assertIn("else 0 end", N.SIGN)                  # ...and SIGN drops it


# --------------------------------------------------------------------------
# the contract itself
# --------------------------------------------------------------------------
class Contract(unittest.TestCase):
    def test_allocation_sums_back_to_the_header_for_any_split(self):
        """Whatever the line split, the exact shares add up to the sale's net revenue."""
        for n in (1, 2, 3, 5, 7, 11, 23):
            tot = D("100.000")
            each = tot / n
            parts = [N.line_net_revenue(each, tot, D("7.000"), tot) for _ in range(n)]
            self.assertEqual(N._q3(sum(parts, D("0"))), D("93.000"), f"{n} lines")

    def test_rounding_each_line_first_would_drift_which_is_why_we_do_not(self):
        tot = D("100.000")
        parts = [N.line_net_revenue(tot / 7, tot, D("7.000"), tot, places=3) for _ in range(7)]
        self.assertEqual(sum(parts, D("0")), D("93.002"))   # off by two fils
        self.assertNotEqual(sum(parts, D("0")), D("93.000"))

    def test_money_that_reaches_a_report_carries_three_decimal_places(self):
        self.assertEqual(N.sale_net_revenue(D("10.0004"), D("1.0001")).as_tuple().exponent, -3)
        one = N.line_net_revenue(D("3.3333"), D("10.000"), D("1.000"), D("10.000"), places=3)
        self.assertEqual(one.as_tuple().exponent, -3)

    def test_a_sale_with_no_line_value_cannot_divide_by_zero(self):
        self.assertEqual(N.line_net_revenue(D("0"), D("0"), D("0"), D("0")), D("0.000"))

    def test_zero_discount_leaves_the_line_untouched(self):
        self.assertEqual(N.line_net_revenue(D("4.000"), D("10.000"), D("0"), D("10.000")), D("4.000"))


# --------------------------------------------------------------------------
# guard: no analytics query may go back to the old expressions
# --------------------------------------------------------------------------
class QueriesFollowTheContract(unittest.TestCase):
    FILES = ["app/services/insights.py", "app/routers/workspace.py", "app/routers/insights.py",
             "app/routers/reports.py", "app/services/assistant.py"]

    def _sources(self):
        root = pathlib.Path(__file__).resolve().parents[2]
        for rel in self.FILES:
            p = root / rel
            if p.exists():
                with io.open(p, encoding="utf-8") as f:
                    yield rel, f.read()

    def test_no_query_treats_the_stored_line_total_as_net_revenue(self):
        bad = re.compile(r"line_total\s*-\s*si\.unit_cost")
        for rel, src in self._sources():
            self.assertIsNone(bad.search(src),
                              f"{rel} still computes profit from the raw line_total; use salesnet.SALE_MONEY "
                              f"or salesnet.LINE_PROFIT so the discount comes off once.")

    def test_no_query_subtracts_the_line_discount_column(self):
        bad = re.compile(r"-\s*si\.discount|si\.discount\s*\)")
        for rel, src in self._sources():
            self.assertIsNone(bad.search(src),
                              f"{rel} reads sale_items.discount, which means different things per source. "
                              f"Use the sale-level identity instead.")

    def test_the_allocation_denominator_is_scoped_to_one_org(self):
        self.assertIn("si2.org_id=", N.line_gross("$1").replace(" ", ""))
        self.assertIn("$1", N.line_gross("$1"))
        self.assertIn("$3", N.line_gross("$3"))

    def test_net_line_divides_by_the_joined_sale_total(self):
        self.assertIn("nullif(lg.g,0)", N.NET_LINE)
        self.assertIn("s.total - s.tax", N.NET_LINE)


if __name__ == "__main__":
    unittest.main()


# --------------------------------------------------------------------------
# every affected query still renders as coherent SQL
# --------------------------------------------------------------------------
class AffectedQueriesRender(unittest.IsolatedAsyncioTestCase):
    """Captures the SQL each changed endpoint builds and checks it holds
    together: balanced, and allocation always joined to its denominator.

    This is not a substitute for running them against Postgres, which needs a
    database; it catches a broken fragment without one.
    """

    @staticmethod
    def _check(case, sql):
        case.assertEqual(sql.count("("), sql.count(")"), f"unbalanced parentheses:\n{sql}")
        if "lg.g" in sql:
            case.assertIn("lg on lg.sale_id=si.sale_id", sql, f"NET_LINE without its denominator:\n{sql}")
            case.assertIn("from sale_items si2", sql)
        case.assertNotIn("si.line_total - si.unit_cost", sql)

    async def _capture(self, call):
        seen = []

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
                pass            # the fake rows are empty; we only want the SQL
        return seen

    async def test_dashboard(self):
        from app.services import insights
        import datetime as dt
        sqls = await self._capture(lambda: insights.dashboard.__wrapped__(
            CTX.org_id, 30, None, dt.date(2026, 1, 1), dt.date(2026, 1, 31)))
        self.assertTrue(sqls, "no SQL captured")
        money = [s for s in sqls if "unit_cost" in s or "subtotal - s.discount" in s]
        self.assertGreaterEqual(len(money), 4, "expected the KPI, trend, product, category and channel queries")
        for s in sqls:
            self._check(self, s)

    async def test_products_page(self):
        from app.routers import workspace
        sqls = await self._capture(lambda: workspace.products(ctx=CTX))
        self.assertTrue(any("lg.g" in s for s in sqls), "the products list no longer allocates")
        for s in sqls:
            self._check(self, s)

    async def test_branches_page(self):
        from app.routers import workspace
        sqls = await self._capture(lambda: workspace.branches(ctx=CTX))
        for s in sqls:
            self._check(self, s)

    async def test_the_branch_margin_query_scopes_allocation_to_the_org(self):
        """One query for all branches: the org is $1, for the sales and the denominator."""
        import io as _io
        import pathlib as _pl
        with _io.open(_pl.Path(__file__).resolve().parents[1] / "routers" / "workspace.py", encoding="utf-8") as f:
            src = f.read()
        margins = src[src.index('margins = '):src.index('for r in rows:', src.index('margins = '))]
        self.assertIn('{N.line_gross()}', margins)
        self.assertIn('s.org_id=$1', margins)
