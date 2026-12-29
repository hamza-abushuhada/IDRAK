"""The free file check on the website: the same answer from CSV and Excel, and clear refusals."""
import io
import unittest
from unittest import mock

from fastapi import FastAPI
from fastapi.testclient import TestClient
from openpyxl import Workbook

from app.routers import public

ROWS = [["Invoice", "Date", "Item", "Qty", "Unit price", "Total"],
        ["1", "2026-01-05", "Rice", "2", "3.000", "6.000"], ["1", "2026-01-05", "Rice", "2", "3.000", "6.000"],
        ["2", "05/01/2026", " rice ", "1", "3.000", "3.000"], ["3", "", "Sugar", "1", "1.250", "1.250"]]


class HealthCheck(unittest.TestCase):
    def setUp(self):
        app = FastAPI()
        app.include_router(public.router)
        self.web = TestClient(app)
        saved = mock.patch.object(public.db, "execute", mock.AsyncMock())
        self.saved = saved.start()
        self.addCleanup(saved.stop)

    def send(self, name, data):
        return self.web.post("/public/health-check", files={"file": (name, data)})

    def test_csv_and_excel_give_the_same_answer(self):
        book = Workbook()
        for r in ROWS:
            book.active.append(r)
        excel = io.BytesIO()
        book.save(excel)
        a = self.send("sales.csv", "\n".join(",".join(r) for r in ROWS).encode())
        b = self.send("sales.xlsx", excel.getvalue())
        self.assertEqual((a.status_code, b.status_code), (200, 200), a.text + b.text)
        self.assertEqual({**a.json(), "file_name": ""}, {**b.json(), "file_name": ""})
        self.assertEqual([c.args[1:3] for c in self.saved.await_args_list], [("sales.csv", 4), ("sales.xlsx", 4)])

    def test_refusals(self):
        self.assertEqual(self.send("broken.xlsx", b"PK\x03\x04 not a workbook").status_code, 422)
        self.assertEqual(self.send("empty.csv", b"").status_code, 422)
        self.assertEqual(self.send("big.csv", b"x" * (2 * 1024 * 1024 + 1)).status_code, 413)
        self.assertEqual(self.send("huge.csv", b"x" * (3 * 1024 * 1024)).status_code, 413)
        self.assertEqual(self.web.post("/public/health-check").status_code, 422)
        self.assertEqual(self.web.post("/public/health-check", data={"file": "not a file"}).status_code, 422)

    def test_the_answer_never_repeats_an_internal_error(self):
        with mock.patch.object(public, "read_table", side_effect=RuntimeError("secret path")), self.assertLogs(public.log, "INFO"):
            r = self.send("a.csv", b"a,b\n1,2\n")
        self.assertEqual(r.status_code, 422)
        self.assertNotIn("secret path", r.text)


if __name__ == "__main__":
    unittest.main()
