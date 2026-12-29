"""Every read the app makes: with an empty cache, with a warm one, then eight readers at once. usage: pages.py [name part,name part]"""
import asyncio
import json
import os
import statistics as st
import sys
import time

import httpx

sys.stdout.reconfigure(encoding="utf-8")

import common as C

COLD, WARM = int(os.getenv("BENCH_COLD_N", "5")), int(os.getenv("BENCH_WARM_N", "20"))


def reads(ids: dict, reports: list[str]) -> list[str]:
    day = "start=2026-11-01&end=2026-11-30"
    return ["/me", "/org", "/team", "/notifications?limit=1", "/notifications", "/audit", "/goals", "/alerts", "/compliance",
            "/insights/dashboard?days=30", f"/insights/dashboard?{day}", "/insights/dashboard?start=2025-12-28&end=2026-12-27", "/insights/leaks", "/insights/forecast",
            "/insights/reorder", "/insights/customers", "/ws/sales?limit=25", f"/ws/sales?{day}&limit=25", "/ws/sales?q=" + "SWF-2024" + "&limit=25", "/ws/sales?offset=100000&limit=25",
            f"/ws/sales/{ids['sale']}", "/ws/products?limit=25", f"/ws/products/{ids['product']}", "/ws/customers?limit=25", "/ws/customers?q=%D8%A7%D8%AD%D9%85%D8%AF&limit=25",
            f"/ws/customers/{ids['customer']}", "/ws/suppliers", f"/ws/suppliers/{ids['supplier']}", "/ws/employees", "/ws/branches", "/ws/purchases",
            "/data/uploads", f"/data/uploads/{ids['upload']}", f"/data/runs/{ids['run']}", f"/data/runs/{ids['run']}/grid", f"/data/runs/{ids['run']}/grid?offset=50000", "/data/rules",
            "/integrations/connections", "/integrations/status", "/integrations/conflicts/summary", "/whatsapp/orders", "/assistant/sessions", "/reports/catalog",
            *(f"/reports/view/{r}" for r in reports), "/reports/export/sales_performance.pdf", "/reports/export/sales_performance.xlsx", "/reports/export/inventory.csv"]


def pick(times: list[float], share: float) -> float:
    return sorted(times)[min(len(times) - 1, int(share * len(times)))]


async def main(part: str):
    async with httpx.AsyncClient(base_url=C.BASE, headers=C.headers(), timeout=180) as cx:
        async def get(path, cold=False):
            t = time.perf_counter()
            r = await cx.get(path, headers={"x-bench-cold": "1"} if cold else {})
            return (time.perf_counter() - t) * 1000, r

        def first(r):
            body = r.json()
            return (body["items"] if isinstance(body, dict) else body)[0]["id"]
        ids = {"sale": first((await get("/ws/sales?limit=1"))[1]), "product": first((await get("/ws/products?limit=1"))[1]),
               "customer": first((await get("/ws/customers?limit=1"))[1]), "supplier": first((await get("/ws/suppliers"))[1])}
        ups = (await get("/data/uploads?limit=50"))[1].json()
        ups = ups["items"] if isinstance(ups, dict) else ups
        big = max(ups, key=lambda u: u.get("row_count") or 0)
        full = (await get(f"/data/uploads/{big['id']}"))[1].json()
        ids |= {"upload": big["id"], "run": big.get("last_run_id") or (full.get("runs") or [{}])[0].get("id") or full.get("run_id") or (full.get("run") or {}).get("id")}
        reports = [r["id"] for r in (await get("/reports/catalog"))[1].json()["reports"]]
        paths = [p for p in reads(ids, reports) if any(x in p for x in part.split(','))]
        out = {}
        print(f"{'read':64}{'cold p50':>9}{'cold max':>9}{'warm p50':>9}{'p95':>8}{'p99':>8}{'KB':>8}")
        for p in paths:
            cold = [await get(p, True) for _ in range(COLD)]
            slow = st.median(t for t, _ in cold) > 1500
            warm = [(await get(p))[0] for _ in range(6 if slow else WARM)]
            r = cold[-1][1]
            name = p
            for k, v in ids.items():
                name = name.replace(str(v), "{" + k + "}")
            out[name] = {"status": r.status_code, "cold_p50": st.median(t for t, _ in cold), "cold_max": max(t for t, _ in cold),
                         "warm_p50": st.median(warm), "warm_p95": pick(warm, .95), "warm_p99": pick(warm, .99), "kb": len(r.content) / 1024}
            o = out[name]
            print(f"{name[:63]:64}{o['cold_p50']:9.0f}{o['cold_max']:9.0f}{o['warm_p50']:9.1f}{o['warm_p95']:8.1f}{o['warm_p99']:8.1f}{o['kb']:8.1f}{'' if r.status_code == 200 else '  ' + str(r.status_code) + ' ' + r.text[:90]}", flush=True)
        if not part or "mix" in part:
            mix = ["/me", "/notifications?limit=1", "/org", "/insights/dashboard?days=30", "/ws/sales?limit=25", "/ws/products?limit=25", "/ws/customers?limit=25", "/insights/leaks"]
            for path in mix:
                await get(path)
            times, stop = [], time.perf_counter() + 10

            async def reader(n):
                while time.perf_counter() < stop:
                    t, r = await get(mix[n % len(mix)])
                    n += 1
                    times.append(t if r.status_code == 200 else 1e9)
            await asyncio.gather(*(reader(i) for i in range(8)))
            out["mix, 8 readers"] = {"per_second": len(times) / 10, "warm_p50": pick(times, .5), "warm_p95": pick(times, .95), "warm_p99": pick(times, .99)}
            print("8 readers:", {k: round(v, 1) for k, v in out["mix, 8 readers"].items()})
    (C.OUT / os.getenv("BENCH_PAGES", "pages.json")).write_text(json.dumps(out, indent=1))


asyncio.run(main(sys.argv[1] if len(sys.argv) > 1 else ""))
