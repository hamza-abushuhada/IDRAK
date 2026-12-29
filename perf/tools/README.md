# Measuring tools

Local only. They never touch the live site or its database.

1. A throwaway PostgreSQL on this computer, for example `postgresql://postgres@127.0.0.1:55461/`.
2. `python setup.py` makes an empty `idrak_bench` database from the real migrations, with one shop and one owner.
3. `python server.py` runs the real API on `127.0.0.1:8099` with the pool size it has on Vercel, and writes one line per request to `requests.jsonl`: time, database queries, database time, longest freeze of the server, answer size and memory.
4. `python load.py <folder of files>` imports files the way the browser does for a cashier folder.
5. `python pages.py` measures the read endpoints one by one and with eight readers at once.
6. `python uploads.py 1 10 100 many` measures uploads by size, the memory they need and what everybody else waits meanwhile. Use its own `BENCH_DB`.
7. `python totals.py` prints the figures and fingerprints an import must end with.

`BENCH_DB` and `BENCH_API` change the database and the copy of the API that is measured, so two versions can be compared on the same data.
