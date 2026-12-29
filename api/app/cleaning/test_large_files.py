import random
import re
import unittest
from collections import defaultdict
from unittest import mock

from app.cleaning import engine, parsers
from app.cleaning.arabic import match_key

LETTERS = "0123456789" * 4 + "..,,-- ()%+eE٠١٢٣٤٥٦٧٨٩٫٬\u200f\u00a0²½Ⅷ０１jdJD$د.اfilsقطعةpcs\n\t_x"
ODD = ["", "0", "-0", "007", "-", "1.", ".5", "-.5", "--1", "1-", "1 ", "1\n", " 1", "٣", "1٣", "1.٣", "²", "1²", "１", "1e5", "1,000",
       "0,350", "(5)", "5%", "5 JD", "9" * 400, "12:30", "1.2.3", "+5", "1_000", "nan", "inf", "N/A", "x", "1\u200f"]


class PlainNumbers(unittest.TestCase):
    def test_the_short_way_reads_every_cell_like_the_long_way(self):
        r = random.Random(7)
        cells = ODD + ["".join(r.choice(LETTERS) for _ in range(r.randint(1, 8))) for _ in range(20_000)]
        cells += [f"{r.uniform(-9999, 9999):.{r.randint(0, 4)}f}" for _ in range(5_000)] + [1, 1.5, True, 0, None, -3]
        short = [repr(parsers.parse_number(c)) for c in cells]
        with mock.patch.object(parsers, "_PLAIN", re.compile(r"(?!)")):
            self.assertEqual(short, [repr(parsers.parse_number(c)) for c in cells])


class ProductCodes(unittest.TestCase):
    H = ["Product", "Barcode", "Price"]
    M = {"Product": "product", "Barcode": "barcode", "Price": "unit_price"}

    def file(self, names: int) -> list[list[str]]:
        r = random.Random(names)
        words = ["بيبسي", "Pepsi", "شيبس", "Chips", "أرز", "Rice", "سكر", "Sugar", "حليب", "Milk"]
        rows = []
        for i in range(names):
            name = f"{r.choice(words)} {r.choice(words)} {r.choice('ABCDEF')}{r.randint(1, names)}"
            for _ in range(2):
                written = r.choice([name, name, name.lower(), name.upper(), name.replace(" ", "  ")])
                rows.append([written, r.choice([str(62500 + i)] * 9 + [str(62500 + r.randint(0, 40)), ""]), f"{r.uniform(1, 90):.3f}"])
        return rows

    def test_the_same_names_are_reported_as_when_every_pair_was_compared(self):
        rows = self.file(250)
        clusters = []

        def watch(*args):
            clusters.append(cluster(*args))
            return clusters[-1]

        cluster = engine.cluster_values
        with mock.patch.object(engine, "cluster_values", watch):
            found = {f["value"] for f in engine.run(self.H, rows, self.M, entity="products")["flags"] if f["reason"] == "identity_conflict"}
        codes = defaultdict(lambda: defaultdict(set))
        for name, code, _ in rows:
            codes[name]
            if code:
                codes[name]["barcode"].add(code)
        name_of = clusters[0]
        want = {v for v, mine in codes.items() if len(mine["barcode"]) > 1 or any(
            o != v and engine.identities_clash(mine, theirs) and (match_key(v) == match_key(o) or name_of[v][0] == name_of[o][0])
            for o, theirs in codes.items())}
        self.assertEqual(found, want)
        self.assertGreater(len(want), 10)

    def test_a_long_product_list_is_not_compared_name_by_name(self):
        rows, asked = self.file(1500), 0
        real = engine.identities_clash

        def count(a, b):
            nonlocal asked
            asked += 1
            return real(a, b)

        with mock.patch.object(engine, "cluster_values", lambda values, *_: {v: (v, 1.0) for v in values}), \
                mock.patch.object(engine, "identities_clash", count):
            engine.run(self.H, rows, self.M, entity="products")
        self.assertLess(asked, 30_000)


if __name__ == "__main__":
    unittest.main()
