"""Every answer the API gives, saved once and compared after a change. usage: answers.py save <name> | compare <name> [part,part]"""
import asyncio
import gzip
import hashlib
import json
import sys

import httpx

import common as C

sys.stdout.reconfigure(encoding="utf-8")
YEAR, MONTH = "start=2025-12-28&end=2026-12-27", "start=2026-11-01&end=2026-11-30"


async def paths(get) -> list[str]:
    def items(body):
        return body["items"] if isinstance(body, dict) else body
    ids = {k: [r["id"] for r in items(await get(p))] for k, p in {
        "sale": "/ws/sales?limit=100&offset=3000", "product": "/ws/products?limit=100", "customer": "/ws/customers?limit=100",
        "supplier": "/ws/suppliers", "upload": "/data/uploads?limit=50", "branch": "/ws/branches"}.items()}
    returned = [r["id"] for r in items(await get("/ws/sales?status=returned&limit=5"))]
    runs = [u["last_run_id"] for u in items(await get("/data/uploads?limit=50"))]
    products = items(await get("/ws/products?limit=100"))
    category = next(p["category_id"] for p in products if p["category_id"])
    reports = [r["id"] for r in (await get("/reports/catalog"))["reports"]]
    b = ids["branch"][0]
    out = ["/org", "/goals", "/alerts", "/compliance", "/compliance?days=365", "/insights/leaks", "/insights/forecast", f"/insights/forecast?branch_id={b}",
           f"/insights/forecast?product_id={ids['product'][0]}", f"/insights/forecast?category_id={category}", "/insights/reorder", f"/insights/reorder?branch_id={b}",
           "/insights/customers", "/ws/suppliers", "/ws/employees", "/ws/employees?days=365", "/ws/branches", "/ws/purchases", "/ws/purchases?offset=600",
           "/data/uploads", "/data/rules", "/reports/catalog", "/insights/dashboard?days=7", "/insights/dashboard?days=30", "/insights/dashboard?start=2030-01-01&end=2030-01-31"]
    for period in (YEAR, MONTH):
        out += [f"/insights/dashboard?{period}", f"/insights/dashboard?{period}&branch_id={b}"]
    for q in ("", f"&branch_id={b}", "&status=returned", "&status=completed", "&payment=cash", f"&{MONTH}", "&q=SWF-2024", "&q=2026", f"&customer_id={ids['customer'][0]}", "&q=zzz"):
        out += [f"/ws/sales?limit=25{q}", f"/ws/sales?limit=100&offset=200{q}"]
    out += ["/ws/sales?offset=100000&limit=100", "/ws/sales?offset=125500&limit=100", "/ws/sales?offset=900000&limit=25"]
    for q in ("", "&filter=below_cost", "&filter=low_stock", "&filter=dead", "&filter=expiring", f"&category_id={category}", f"&supplier_id={ids['supplier'][0]}", "&q=a"):
        out.append(f"/ws/products?limit=100{q}")
    for q in ("", "&offset=4000", "&segment=champions", "&segment=lost", "&q=%D8%A7%D8%AD%D9%85%D8%AF", "&q=0791"):
        out.append(f"/ws/customers?limit=100{q}")
    for kind, many in (("sales", ids["sale"][:12] + returned), ("products", ids["product"][:15]), ("customers", ids["customer"][:10]), ("suppliers", ids["supplier"][:4])):
        out += [f"/ws/{kind}/{x}" for x in many]
    out += [f"/data/uploads/{u}" for u in ids["upload"]]
    for r in runs:
        out += [f"/data/runs/{r}", f"/data/runs/{r}/grid", f"/data/runs/{r}/grid?offset=150&limit=200", f"/data/runs/{r}/grid?only_changed=true", f"/data/runs/{r}/skipped.csv"]
    out += [f"/data/runs/{r}/grid?offset=60000" for r in runs]
    for r in reports:
        for q in ("period=last_30", f"period=custom&{YEAR}", f"period=custom&{MONTH}&branch_id={b}", f"period=custom&{MONTH}&compare=last_year"):
            out.append(f"/reports/view/{r}?{q}")
        out.append(f"/reports/export/{r}.csv?period=custom&{MONTH}")
    return out


def differ(a, b, at="") -> list[str]:
    if type(a) is not type(b) and not (isinstance(a, (int, float)) and isinstance(b, (int, float))):
        return [f"{at}: {str(a)[:60]} -> {str(b)[:60]}"]
    if isinstance(a, dict):
        extra = [f"{at}: keys {sorted(set(a) ^ set(b))}"] if set(a) != set(b) else []
        return extra + [x for k in a if k in b and k != "generated_at" for x in differ(a[k], b[k], f"{at}.{k}")]
    if isinstance(a, list):
        if len(a) != len(b):
            return [f"{at}: {len(a)} rows -> {len(b)}"]
        return [x for i, (p, q) in enumerate(zip(a, b)) for x in differ(p, q, f"{at}[{i}]")]
    if isinstance(a, str) and "\n" in a and len(a.splitlines()) == len(b.splitlines()):  # a CSV file: show the lines, leave out when it was made
        return [f"{at} line {i}: {p[:80]} -> {q[:80]}" for i, (p, q) in enumerate(zip(a.splitlines(), b.splitlines())) if p != q and not p.startswith("Generated")]
    return [] if a == b else [f"{at}: {str(a)[:60]} -> {str(b)[:60]}"]


async def main(do: str, name: str, part: str = ""):
    file = C.OUT / f"answers-{name}.json.gz"
    async with httpx.AsyncClient(base_url=C.BASE, headers={**C.headers(), "x-bench-cold": "1"}, timeout=300) as cx:
        async def get(p):
            return (await cx.get(p)).json()

        async def answer(p):
            r = await cx.get(p)
            return [r.status_code, r.json() if "json" in r.headers.get("content-type", "") else r.text]
        old = json.loads(gzip.decompress(file.read_bytes())) if do == "compare" else {}
        todo = [p for p in (old or await paths(get)) if any(x in p for x in part.split(","))]
        new, gate, wrong = {}, asyncio.Semaphore(2), 0

        async def one(p):
            async with gate:
                new[p] = await answer(p)
        await asyncio.gather(*(one(p) for p in todo))
    if do == "save":
        file.write_bytes(gzip.compress(json.dumps({p: new[p] for p in todo}, ensure_ascii=False).encode()))
        bad = [f"{p} {new[p][0]}" for p in todo if new[p][0] != 200]
        print("saved", len(todo), "answers", hashlib.sha256(json.dumps([new[p] for p in todo]).encode()).hexdigest()[:12], "not 200:", bad)
        return
    for p in todo:
        found = differ(old[p], new[p])
        if found:
            wrong += 1
            print(f"{p}\n    {len(found)} differences: " + "\n    ".join(found[:4]))
    print(f"{len(todo)} answers compared, {wrong} different")
    sys.exit(1 if wrong else 0)


asyncio.run(main(*sys.argv[1:]))
