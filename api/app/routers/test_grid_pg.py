"""The rows of a cleaned file, a page at a time."""
from app.routers import data
from app.routers.test_repeated_files_pg import F, H, SALES, Case


class Rows(Case):
    async def page(self, run, **asked):
        g = await data.run_grid(run, ctx=self.ctx, **asked)
        return g["total"], [(r["i"], [c["v"] for c in r["cells"]]) for r in g["rows"]]

    async def test_every_page_holds_its_own_rows(self):
        rows = [[str(i), "2026-01-05", "Main", "Rice" if i % 3 else " Rice ", "2", "3.000", "6.000" if i % 7 else "9.000"] for i in range(30)]
        run = await self.clean(await self.upload(H, rows, F, "sales"))
        shown = list(enumerate(rows))
        for offset, limit in ((0, 25), (25, 25), (10, 3), (29, 1), (30, 25), (900, 25), (2 ** 31, 25), (2 ** 40, 25), (0, 200)):
            self.assertEqual(await self.page(run, offset=offset, limit=limit), (30, shown[offset:offset + limit]), (offset, limit))
        changed = sorted({r["row_index"] for r in await self.many("select row_index from cleaning_changes where run_id=$1", run)}
                         | {f["row"] for f in (await self.one("select stats from cleaning_runs where id=$1", run))["flags"] if f["reason"] != "unknown_product"})
        self.assertGreater(len(changed), 5)
        self.assertLess(len(changed), 30)
        for offset, limit in ((0, 4), (4, 4), (0, 200), (100, 5), (2 ** 40, 5)):
            self.assertEqual(await self.page(run, only_changed=True, offset=offset, limit=limit),
                             (len(changed), [shown[i] for i in changed[offset:offset + limit]]))

    async def test_a_file_with_no_rows_left(self):
        run = await self.clean(await self.upload(H, SALES, F, "sales"))
        await self.many("delete from upload_data where org_id=$1 returning upload_id", self.org)
        self.assertEqual(await self.page(run), (0, []))


del Case
