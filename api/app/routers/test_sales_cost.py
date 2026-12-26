import io
import pathlib
import types
import unittest
import uuid
from decimal import Decimal
from unittest import mock

from app.cleaning.fields import ENTITY_KEY, field_signature
from app.routers import data
from app.services.imports import uploads

CTX = types.SimpleNamespace(org_id=str(uuid.uuid4()), role="owner",
                            user=types.SimpleNamespace(id=str(uuid.uuid4())), can=lambda perm: True)
D = Decimal


class FakeConn:
    def __init__(self, catalog=()):
        self.catalog = [dict(p) for p in catalog]
        self.copies: dict[str, list[dict]] = {}
        self.inserts: list[tuple[str, tuple]] = []
        self.executed: list[tuple[str, object]] = []

    async def fetch(self, sql, *args):
        if "from products" in sql:
            return self.catalog
        return []

    async def fetchrow(self, sql, *args):
        return None

    async def fetchval(self, sql, *args):
        if "returning id" in sql:
            self.inserts.append((sql.split("into", 1)[1].split("(", 1)[0].strip(), args, sql))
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


def product(name, cost, price="10.000", barcode=None, sku=None):
    return {"id": str(uuid.uuid4()), "name": name, "cost": D(cost), "price": D(price),
            "barcode": barcode, "sku": sku, "category_id": None}


H = ["Invoice", "Date", "Branch", "Item", "Qty", "Price", "Cost", "Payment"]
F = {"Invoice": "invoice_number", "Date": "date", "Branch": "branch", "Item": "product", "Qty": "quantity",
     "Price": "unit_price", "Cost": "cost", "Payment": "payment_method"}


async def import_sales(rows, catalog=(), headers=H, fields=F):
    conn = FakeConn(catalog)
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
        res = await data.apply_run("r1", CTX)
    return res, conn.copies.get("sales", []), conn.copies.get("sale_items", []), conn


def costs(items):
    return sorted(D(str(i["unit_cost"])) for i in items)


def created_costs(conn):
    out = {}
    for table, args, sql in conn.inserts:
        if table == "products":
            out[args[1]] = D(str(args[5]))
    for r in conn.copies.get("products", []):
        out[r["name"]] = D(str(r["cost"]))
    return out


class RowCostWins(unittest.IsolatedAsyncioTestCase):
    CATALOG = [product("Yoghurt", "4.545", "6.136")]
    ROWS = [["1", "2026-02-01", "Khalda", "Yoghurt", "2", "6.136", "4.058", "cash"]]

    async def asyncSetUp(self):
        self.res, self.sales, self.items, self.conn = await import_sales(self.ROWS, self.CATALOG)

    async def test_the_line_records_what_the_sale_cost(self):
        self.assertEqual(costs(self.items), [D("4.058")])

    async def test_it_does_not_record_todays_catalogue_cost(self):
        self.assertNotEqual(costs(self.items), [D("4.545")])

    async def test_the_catalogue_is_left_alone(self):
        touched = [sql for sql, _ in self.conn.executed
                   if isinstance(sql, str) and "update products" in sql and "cost" in sql]
        self.assertEqual(touched, [])


class CostChangesOverTime(unittest.IsolatedAsyncioTestCase):
    CATALOG = [product("Yoghurt", "4.545", "6.136")]
    ROWS = [["1", "2026-01-10", "Khalda", "Yoghurt", "1", "6.136", "4.058", "cash"],
            ["2", "2026-06-10", "Khalda", "Yoghurt", "1", "6.136", "4.545", "cash"]]

    async def asyncSetUp(self):
        self.res, self.sales, self.items, _ = await import_sales(self.ROWS, self.CATALOG)

    async def test_each_sale_keeps_its_own_cost(self):
        self.assertEqual(costs(self.items), [D("4.058"), D("4.545")])

    async def test_total_cost_of_goods_is_the_historical_one(self):
        cogs = sum((D(str(i["unit_cost"])) * D(str(i["quantity"])) for i in self.items), D("0"))
        self.assertEqual(cogs, D("8.603"))

    async def test_profit_is_right_for_the_period(self):
        revenue = sum((D(str(s["subtotal"])) - D(str(s["discount"])) for s in self.sales), D("0"))
        cogs = sum((D(str(i["unit_cost"])) * D(str(i["quantity"])) for i in self.items), D("0"))
        self.assertEqual(revenue, D("12.272"))
        self.assertEqual(revenue - cogs, D("3.669"))


class WhenTheRowHasNoCost(unittest.IsolatedAsyncioTestCase):
    CATALOG = [product("Yoghurt", "4.545", "6.136")]
    ROWS = [["1", "2026-02-01", "Khalda", "Yoghurt", "1", "6.136", "", "cash"]]

    async def asyncSetUp(self):
        self.res, self.sales, self.items, _ = await import_sales(self.ROWS, self.CATALOG)

    async def test_it_falls_back_to_the_product_cost(self):
        self.assertEqual(costs(self.items), [D("4.545")])

    async def test_the_sale_is_kept(self):
        self.assertEqual(len(self.sales), 1)
        self.assertEqual(self.res["skipped"]["count"], 0)


class WhenTheRowCostIsUnreadable(unittest.IsolatedAsyncioTestCase):
    CATALOG = [product("Yoghurt", "4.545", "6.136")]
    ROWS = [["1", "2026-02-01", "Khalda", "Yoghurt", "1", "6.136", "n/a", "cash"],
            ["2", "2026-02-02", "Khalda", "Yoghurt", "1", "6.136", "-3.000", "cash"]]

    async def asyncSetUp(self):
        self.res, self.sales, self.items, _ = await import_sales(self.ROWS, self.CATALOG)

    async def test_both_sales_are_kept(self):
        self.assertEqual(len(self.sales), 2)
        self.assertEqual(self.res["skipped"]["count"], 0)

    async def test_each_falls_back_to_the_product_cost(self):
        self.assertEqual(costs(self.items), [D("4.545"), D("4.545")])


class NewProducts(unittest.IsolatedAsyncioTestCase):
    ROWS = [["1", "2026-02-01", "Khalda", "Tea", "1", "2.000", "1.250", "cash"],
            ["2", "2026-02-02", "Khalda", "Soap", "1", "3.000", "", "cash"]]

    async def asyncSetUp(self):
        self.res, self.sales, self.items, self.conn = await import_sales(self.ROWS)

    async def test_a_new_product_takes_the_cost_on_its_row(self):
        self.assertEqual(created_costs(self.conn)["Tea"], D("1.250"))

    async def test_a_product_with_no_cost_anywhere_is_created_at_zero_and_counted(self):
        self.assertEqual(created_costs(self.conn)["Soap"], D("0"))
        self.assertEqual(self.res["imported"].get("products_no_cost"), 1)

    async def test_the_line_for_that_product_books_no_cost(self):
        soap = [i for i in self.items if D(str(i["unit_price"])) == D("3.000")]
        self.assertEqual([D(str(i["unit_cost"])) for i in soap], [D("0")])


class Returns(unittest.IsolatedAsyncioTestCase):
    CATALOG = [product("Yoghurt", "4.545", "6.136")]
    ROWS = [["1", "2026-02-01", "Khalda", "Yoghurt", "2", "6.136", "4.058", "cash"],
            ["2", "2026-02-05", "Khalda", "Yoghurt", "-1", "6.136", "4.058", "cash"]]

    async def asyncSetUp(self):
        self.res, self.sales, self.items, _ = await import_sales(self.ROWS, self.CATALOG)

    async def test_the_return_line_carries_the_row_cost_too(self):
        ret = next(s for s in self.sales if s["status"] == "returned")
        line = next(i for i in self.items if i["sale_id"] == ret["id"])
        self.assertEqual(D(str(line["unit_cost"])), D("4.058"))

    async def test_net_cost_of_goods_after_the_return(self):
        by_sale = {s["id"]: s["status"] for s in self.sales}
        net = sum(((1 if by_sale[i["sale_id"]] == "completed" else -1)
                   * D(str(i["unit_cost"])) * D(str(i["quantity"])) for i in self.items), D("0"))
        self.assertEqual(net, D("4.058"))


class ImportOrderNoLongerChangesTheNumbers(unittest.IsolatedAsyncioTestCase):
    ROWS = [["1", "2026-01-10", "Khalda", "Yoghurt", "1", "6.136", "4.058", "cash"],
            ["2", "2026-06-10", "Khalda", "Yoghurt", "1", "6.136", "4.545", "cash"]]

    async def test_the_same_rows_store_the_same_costs_whatever_the_catalogue_says(self):
        seen = []
        for catalogue_cost in ("4.058", "4.545", "9.999", "0.000"):
            _, _, items, _ = await import_sales(self.ROWS, [product("Yoghurt", catalogue_cost, "6.136")])
            seen.append(costs(items))
        self.assertEqual(seen, [[D("4.058"), D("4.545")]] * 4,
                         "the stored cost still depends on the catalogue, so import order still matters")

    async def test_and_the_same_when_the_product_is_brand_new(self):
        _, _, items, _ = await import_sales(self.ROWS)
        self.assertEqual(costs(items), [D("4.058"), D("4.545")])


class PosKeepsItsOwnCost(unittest.TestCase):
    def test_the_pipeline_writes_the_events_cost_not_the_catalogue(self):
        src = _read("services/pos/pipeline.py")
        self.assertIn("line.unit_cost, line.discount, line.line_total()", src,
                      "the POS pipeline must keep writing the cost the source sent")

    def test_a_pos_line_carries_its_cost_through_the_model(self):
        from app.services.pos import model
        line = model.SaleLine(product=model.ProductRef(name="Yoghurt"), quantity=D("2"),
                              unit_price=D("6.136"), unit_cost=D("4.058"))
        self.assertEqual(line.unit_cost, D("4.058"))
        self.assertEqual(line.canonical()["unit_cost"], "4.058")

    def test_a_source_that_sends_no_cost_still_records_zero(self):
        from app.services.pos import model
        line = model.SaleLine(product=model.ProductRef(name="Yoghurt"), quantity=D("1"),
                              unit_price=D("6.136"))
        self.assertEqual(line.unit_cost, D("0"))


def _read(rel):
    root = pathlib.Path(__file__).resolve().parents[1]
    with io.open(root / rel, encoding="utf-8") as f:
        return f.read()


class ResolverFollowsTheRule(unittest.TestCase):
    def test_the_known_product_branch_consults_the_row_before_the_catalogue(self):
        import ast
        tree = ast.parse(_read("services/imports/records.py"))
        fn = next(n for n in ast.walk(tree)
                  if isinstance(n, ast.AsyncFunctionDef) and n.name == "product_id")
        branch = next(n for n in fn.body if isinstance(n, ast.If)
                      and isinstance(n.test, ast.Name) and n.test.id == "existing")
        returns = [n for n in ast.walk(branch) if isinstance(n, ast.Return)]
        self.assertGreater(len(returns), 1,
                           "product_id() has a single exit for a known product, so the row's cost "
                           "cannot be reaching the sale line.")
        reads_the_row = [r for r in returns
                         if any(isinstance(x, ast.Name) and x.id in ("cost", "own")
                                for x in ast.walk(r))]
        self.assertTrue(reads_the_row,
                        "no exit for a known product returns a cost taken from the row; a sale line "
                        "must record what the goods cost on that sale.")

    def test_the_sales_path_still_consumes_the_resolved_cost(self):
        src = _read("services/imports/sales.py")
        self.assertIn("pid, cost = await self._product(row, name, each, cost)", src)
        self.assertIn("pid, cost = await self._product(row, name, each, abs(cost)", src)


if __name__ == "__main__":
    unittest.main()
