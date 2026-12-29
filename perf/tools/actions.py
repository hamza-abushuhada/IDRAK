"""The other things people do with a file: edit a cell, import it again, undo it, clear everything. It changes the data: run it on a copy."""
import asyncio
import sys
import time
from pathlib import Path

import httpx

import common as C
import load

sys.stdout.reconfigure(encoding="utf-8")


async def main(folder: Path):
    async with httpx.AsyncClient(base_url=C.BASE, headers=C.headers(), timeout=600) as cx:
        async def step(label, call):
            t = time.perf_counter()
            r = await call
            print(f"{label:44}{time.perf_counter() - t:8.2f} s  {r.status_code} {r.text[:110] if r.status_code >= 400 else ''}", flush=True)
            return r
        ups = (await cx.get("/data/uploads?limit=50")).json()["items"]
        big = next(u for u in ups if u["file_name"].startswith("5_"))
        r = await step("read a run", cx.get(f"/data/runs/{big['last_run_id']}"))
        again = await load.send(cx, next(folder.glob("5_*.csv")))
        run = (await step("clean the 2024 file a second time", cx.post(f"/data/uploads/{again['id']}/clean"))).json()["id"]
        column = next(h for h, m in r.json()["mapping"].items() if (m or {}).get("field") == "product")
        await step("edit one cell", cx.post(f"/data/runs/{run}/edit", json={"row": 10, "column": column, "value": "Test product", "remember": False}))
        await step("import the 2024 file a second time", cx.post(f"/data/runs/{run}/apply"))
        await step("undo the first 2024 import", cx.delete(f"/data/uploads/{big['id']}"))
        await step("clear all data", cx.post("/data/clear-all"))


asyncio.run(main(Path(sys.argv[1])))
