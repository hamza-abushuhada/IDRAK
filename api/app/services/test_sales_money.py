import io
import pathlib
import re
import types
import unittest
import uuid
from decimal import ROUND_HALF_UP, Decimal
from unittest import mock

from app.cleaning.fields import ENTITY_KEY, field_signature
from app.routers import data
from app.services.imports import uploads
from app.services import salesnet as N
from app.services.pos import model

CTX = types.SimpleNamespace(org_id=str(uuid.uuid4()), role="owner",
                            user=types.SimpleNamespace(id=str(uuid.uuid4())), can=lambda perm: True)

D = Decimal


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
    conn = FakeConn()
    mapping = {h: {"field": f, "confidence": 1.0, "source": "user"} for h, f in fields.items()}
    mapping[ENTITY_KEY] = {"entity": "sales", "fields": field_signature(mapping)}
    run_row = {"columns": headers, "mapping": mapping, "entity": "sales", "stats": {"entity": "sales"},
               "imported_at": None, "reverted_at": None, "upload_id": str(uuid.uuid4()), "file_name": "f.csv",
               "batch_id": None, "score_before": {"score": 50}, "score_after": {"score": 90},
               "content_hash": uploads.content_hash(headers, rows)}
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


def three_places(x):
    return x.quantize(D("0.001"), rounding=ROUND_HALF_UP)


def line_share(line_total, sale, gross):
    return D(str(line_total)) * (D(str(sale["subtotal"])) - D(str(sale["discount"]))) / D(str(gross)) if gross else D("0")


def net_of(sale, items):
    mine = [i for i in items if i["sale_id"] == sale["id"]]
    g = sum((D(str(i["line_total"])) for i in mine), D("0"))
    header = three_places(D(str(sale["subtotal"])) - D(str(sale["discount"])))
    lines = three_places(sum((line_share(i["line_total"], sale, g) for i in mine), D("0")))
    return header, lines, mine


class FilePercentDiscount(unittest.IsolatedAsyncioTestCase):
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
        raw = sum((D(str(i["line_total"])) for i in self.items), D("0"))
        self.assertEqual(raw, D("10.000"))
        self.assertEqual(raw - net_of(self.sale, self.items)[0], self.sale["discount"])

    async def test_profit_is_net_revenue_minus_cost(self):
        header, _, mine = net_of(self.sale, self.items)
        cogs = sum((D(str(i["unit_cost"])) * D(str(i["quantity"])) for i in mine), D("0"))
        self.assertEqual(cogs, D("6.500"))
        self.assertEqual(header - cogs, D("2.500"))


class FileAmountDiscount(unittest.IsolatedAsyncioTestCase):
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


def pos_rows(sale: model.Sale):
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
        header, _, mine = net_of(self.header, self.items)
        cogs = sum((i["unit_cost"] * i["quantity"] for i in mine), D("0"))
        self.assertEqual(header - cogs, D("2.500"))


class PosInvoiceDiscountOnTop(unittest.TestCase):
    def setUp(self):
        self.sale = psale([pline("Tea", "1", "6.000", "2.000"),
                           pline("Soap", "1", "4.000", "1.000")], discount="1.000")
        self.header, self.items = pos_rows(self.sale)

    def test_header(self):
        self.assertEqual((self.header["subtotal"], self.header["discount"], self.header["total"]),
                         (D("10.000"), D("1.000"), D("9.000")))

    def test_allocation_splits_it_by_line_value(self):
        _, _, mine = net_of(self.header, self.items)
        shares = [three_places(line_share(i["line_total"], self.header, "10.000")) for i in mine]
        self.assertEqual(shares, [D("5.400"), D("3.600")])
        self.assertEqual(sum(shares, D("0")), D("9.000"))


class RefundsAndVoids(unittest.IsolatedAsyncioTestCase):
    H = FilePercentDiscount.H
    F = FilePercentDiscount.F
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
        self.assertEqual(net, D("7.000"))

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
        self.assertEqual(net_of(vh, vi)[0], D("3.600"))
        self.assertIn("when s.status='completed' then 1", N.SIGN)
        self.assertIn("else 0 end", N.SIGN)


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

    def test_the_allocation_denominator_is_the_lines_of_that_one_sale(self):
        self.assertIn("si2.sale_id=si.sale_id", N.SALE_GROSS.replace(" ", ""))
        self.assertNotIn("group by", N.SALE_GROSS)
        self.assertIn("sum(si.line_total) over (partition by si.sale_id)", N.sold_lines("s.org_id=$1"))

    def test_the_one_pass_reading_chooses_sales_and_never_lines(self):
        for rel, src in self._sources():
            for start in (m.end() for m in re.finditer(r"N\.sold_lines\(", src)):
                call = src[start:start + 200].split(")}")[0]
                self.assertNotRegex(call, r"si\.(product_id|line_total)|\bp\.", f"{rel} leaves lines out of the receipt they are shares of")

    def test_net_line_divides_by_the_joined_sale_total(self):
        self.assertIn("nullif(lg.g,0)", N.NET_LINE)
        self.assertIn("s.total", N.NET_LINE)


if __name__ == "__main__":
    unittest.main()


class AffectedQueriesRender(unittest.IsolatedAsyncioTestCase):
    @staticmethod
    def _check(case, sql):
        case.assertEqual(sql.count("("), sql.count(")"), f"unbalanced parentheses:\n{sql}")
        if "lg.g" in sql:
            case.assertIn(f"cross join lateral {N.SALE_GROSS} lg", sql, f"NET_LINE without its denominator:\n{sql}")
            case.assertRegex(sql, r"s\.org_id=\$\d", f"the sales being shared out are not one org's:\n{sql}")
        if "l.net" in sql:
            case.assertIn("over (partition by si.sale_id)", sql, f"a line's share without its receipt:\n{sql}")
            case.assertRegex(sql, r"where s\.org_id=\$\d", f"the sales being shared out are not one org's:\n{sql}")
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
                pass
        return seen

    async def test_dashboard(self):
        from app.services import insights
        import datetime as dt
        sqls = await self._capture(lambda: insights.dashboard.__wrapped__(
            CTX.org_id, 30, None, dt.date(2026, 1, 1), dt.date(2026, 1, 31)))
        self.assertTrue(sqls, "no SQL captured")
        money = [s for s in sqls if "unit_cost" in s or "subtotal - s.discount" in s]
        self.assertGreaterEqual(len(money), 3, "expected this period, the one before, and the products")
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
        from app.routers import workspace
        sqls = await self._capture(lambda: workspace.branches(ctx=CTX))
        margins = [q for q in sqls if q.startswith("select l.branch_id,") and "l.net" in q]
        self.assertEqual(len(margins), 1, "one margin query for every branch")
        self.assertIn("where s.org_id=$1", margins[0])
