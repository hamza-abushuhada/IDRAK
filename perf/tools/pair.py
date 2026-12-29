"""Two versions of the API at once, asked in turns, so a computer that changes speed can't favour one.
pair.py <old api folder> <new api folder> <paths, separated by commas> [rounds]"""
import asyncio
import os
import subprocess
import sys
import time
from statistics import median

import httpx

import common as C


async def main(paths: list[str], rounds: int, ports: list[int]):
    old, new = (httpx.AsyncClient(base_url=f"http://127.0.0.1:{p}", headers=C.headers(), timeout=300) for p in ports)
    for c in (old, new):
        for _ in range(100):
            try:
                await c.get("/health")
                break
            except httpx.HTTPError:
                await asyncio.sleep(0.3)
    print(f"{'first load, ms':64}{'old':>8}{'new':>8}{'new/old':>9}")
    for path in paths:
        times = {old: [], new: []}
        for turn in range(rounds + 1):
            for c in ((old, new) if turn % 2 else (new, old)):
                t = time.perf_counter()
                r = await c.get(path, headers={"x-bench-cold": "1"})
                if r.status_code != 200:
                    raise SystemExit(f"{path}: {r.status_code} {r.text[:200]}")
                if turn:
                    times[c].append((time.perf_counter() - t) * 1000)
        share = median(b / a for a, b in zip(times[old], times[new]))
        print(f"{path[:63]:64}{median(times[old]):8.0f}{median(times[new]):8.0f}{share:9.2f}", flush=True)


if __name__ == "__main__":
    here, ports = os.path.dirname(os.path.abspath(__file__)), [8097, 8098]
    servers = [subprocess.Popen([sys.executable, "server.py"], cwd=here, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                                env={**os.environ, "BENCH_PORT": str(p), "BENCH_API": api, "BENCH_CORE": "2", "BENCH_LOG": f"pair{p}.jsonl"})
               for p, api in zip(ports, sys.argv[1:3])]
    try:
        asyncio.run(main(sys.argv[3].split(","), int(sys.argv[4]) if len(sys.argv) > 4 else 9, ports))
    finally:
        for s in servers:
            s.terminate()
