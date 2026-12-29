"""Import files the way web/src/lib/folder/watch.ts does: gzip, 3.5 MB parts, finish, then one step per request."""
import asyncio
import datetime as dt
import gzip
import os
import sys
import time
import uuid
from pathlib import Path

import httpx

import common as C

PART = int(3.5 * 1024 * 1024)
ORDER = ["products", "supplier_prices", "purchases", "customers", "sales"]


def ready(path: Path) -> bytes:
    raw = path.read_bytes()
    return raw if raw[:4] == b"PK\x03\x04" else gzip.compress(raw, 6)


async def ok(call):
    r = await call
    if r.status_code >= 400:
        raise SystemExit(f"{r.request.method} {r.request.url.path} -> {r.status_code} {r.text[:400]}")
    return r.json()


async def send(cx, path: Path) -> dict:
    body = ready(path)
    n, tid = max(1, -(-len(body) // PART)), uuid.uuid4()
    t = time.perf_counter()
    for i in range(n):
        await ok(cx.post(f"/data/transfers/{tid}/parts/{i}", content=body[i * PART:(i + 1) * PART], headers={"Content-Type": "application/octet-stream"}))
    parts = time.perf_counter() - t
    out = await ok(cx.post(f"/data/transfers/{tid}/finish", json={"file_name": path.name, "parts": n, "batch_id": None}))
    out["times"] = {"mb": path.stat().st_size / 1048576, "parts": parts, "finish": time.perf_counter() - t - parts}
    return out


async def watch(waits: list):
    """BENCH_WATCH=1: somebody else opens a page every 50 ms while the files are worked on."""
    async with httpx.AsyncClient(base_url=C.BASE, headers=C.headers(), timeout=600) as cx:
        while True:
            t = time.perf_counter()
            await cx.get("/me")
            waits.append((time.perf_counter() - t) * 1000)
            await asyncio.sleep(0.05)


async def main(folder: Path, only: list[str]):
    files = [p for p in sorted(folder.iterdir()) if p.suffix in (".csv", ".xlsx") and (not only or any(p.name.startswith(o) for o in only))]
    async with httpx.AsyncClient(base_url=C.BASE, headers=C.headers(), timeout=600) as cx:
        org = await ok(cx.get("/org"))
        conn = (await ok(cx.post("/integrations/folder", json={"folder": "bench", "branch_id": org["branches"][0]["id"]})))["connection_id"]
        began, waiting = time.perf_counter(), []
        for p in files:
            up = await send(cx, p)
            about = {"name": p.name, "size": p.stat().st_size, "modified": dt.datetime.fromtimestamp(p.stat().st_mtime, dt.timezone.utc).isoformat()}
            await ok(cx.post(f"/integrations/folder/{conn}/imports", json={**about, "upload_id": up["id"]}))
            waiting.append((ORDER.index(up["entity"]) if up["entity"] in ORDER else -1, p.name, up))
        print(f"{'file':44}{'MB':>6}{'send':>8}{'read':>8}{'clean':>8}{'import':>8}{'total':>8}  result")
        waits: list = []
        other = asyncio.create_task(watch(waits)) if os.getenv("BENCH_WATCH") else None
        for _, name, up in sorted(waiting, key=lambda w: w[:2]):
            steps, status = [], "more"
            while status == "more":
                t = time.perf_counter()
                status = (await ok(cx.post(f"/integrations/folder/{conn}/imports/{up['id']}")))["status"]
                steps.append(time.perf_counter() - t)
            s = up["times"]
            clean, rest = steps[0], sum(steps[1:])
            print(f"{name:44}{s['mb']:6.1f}{s['parts']:8.2f}{s['finish']:8.2f}{clean:8.2f}{rest:8.2f}{s['parts'] + s['finish'] + clean + rest:8.2f}  {status}", flush=True)
            if waits:
                w = sorted(waits)
                print(f"   others waited: middle {w[len(w) // 2]:.0f} ms, 95 in 100 under {w[int(len(w) * .95)]:.0f}, worst {w[-1]:.0f} ({len(w)} asked)")
                waits.clear()
        if other:
            other.cancel()
        print(f"all files: {time.perf_counter() - began:.1f} s")


if __name__ == "__main__":
    asyncio.run(main(Path(sys.argv[1]), sys.argv[2:]))
