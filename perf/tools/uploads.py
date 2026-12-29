"""Uploads by size, and ten at once. usage: uploads.py 1 10 100 | many
While a file is handled, another reader asks for /me every 50 ms: that is what everybody else in the shop feels."""
import asyncio
import gzip
import random
import statistics as st
import sys
import threading
import time
import uuid

import httpx
import psutil

import common as C

PART = int(3.5 * 1024 * 1024)
MB = 1024 * 1024


def csv_of(mb: float, seed: int) -> bytes:
    """Sales lines like the test shop's. Past the row limit, a note column makes the file bigger instead."""
    rnd = random.Random(seed)
    rows = min(140_000, int(mb * MB / 95))
    pad = max(0, int(mb * MB / rows) - 95)
    out = ["invoice,date,sku,product,qty,unit price,total,payment,note"]
    words = [str(rnd.randrange(10**9)) for _ in range(4000)]
    for i in range(rows):
        q, p = rnd.randint(1, 4), rnd.randint(2, 90)
        out.append(f"UP{seed}-{i // 2:07d},{rnd.randint(1, 28):02d}/{rnd.randint(1, 12):02d}/2025 {rnd.randint(9, 21):02d}:15,SKU{rnd.randint(1, 900):05d},"
                   f"Shirt model {rnd.randint(1, 900)},{q},{p}.000,{q * p}.000,cash," + " ".join(rnd.choices(words, k=pad // 10)))
    return "\n".join(out).encode()


class Memory:
    def __init__(self):
        pid = next(c.pid for c in psutil.net_connections("tcp") if c.status == "LISTEN" and c.laddr.port == C.PORT)
        self.p, self.peak, self.on = psutil.Process(pid), 0, True
        self.start = self.p.memory_info().rss
        self.t = threading.Thread(target=self.look, daemon=True)
        self.t.start()

    def look(self):
        while self.on:
            self.peak = max(self.peak, self.p.memory_info().rss)
            time.sleep(0.02)

    def stop(self):
        self.on = False
        self.t.join()
        return self.start / MB, self.peak / MB


async def upload(cx, name, body):
    tid, n = uuid.uuid4(), -(-len(body) // PART)
    t = time.perf_counter()
    for i in range(n):
        (await cx.post(f"/data/transfers/{tid}/parts/{i}", content=body[i * PART:(i + 1) * PART])).raise_for_status()
    sent = time.perf_counter() - t
    r = await cx.post(f"/data/transfers/{tid}/finish", json={"file_name": name, "parts": n})
    if r.status_code != 200:
        print(name, r.status_code, r.text[:200])
    return sent, time.perf_counter() - t - sent


async def others(cx, waits, stop):
    while not stop.is_set():
        t = time.perf_counter()
        await cx.get("/me")
        waits.append((time.perf_counter() - t) * 1000)
        await asyncio.sleep(0.05)


async def measured(label, jobs):
    waits, stop, mem = [], asyncio.Event(), Memory()
    async with httpx.AsyncClient(base_url=C.BASE, headers=C.headers(), timeout=300, limits=httpx.Limits(max_connections=40)) as cx:
        other = asyncio.create_task(others(cx, waits, stop))
        t = time.perf_counter()
        times = await asyncio.gather(*(upload(cx, n, b) for n, b in jobs))
        wall = time.perf_counter() - t
        stop.set()
        await other
    a, b = mem.stop()
    print(f"{label:14} sent {sum(len(j[1]) for j in jobs) / MB:6.1f} MB  parts {st.mean(x[0] for x in times):6.2f}s  finish {st.mean(x[1] for x in times):6.2f}s  "
          f"all {wall:6.2f}s  memory {a:5.0f} -> {b:5.0f} MB  others wait p50 {st.median(waits):6.0f} ms, worst {max(waits):6.0f} ms", flush=True)


async def main(what):
    for w in what:
        if w == "many":
            await measured("ten of 2 MB", [(f"many{i}.csv", gzip.compress(csv_of(2, 100 + i), 6)) for i in range(10)])
        else:
            await measured(f"{w} MB", [(f"size{w}.csv", gzip.compress(csv_of(float(w), int(float(w))), 6))])


asyncio.run(main(sys.argv[1:] or ["1", "10", "100", "many"]))
