"""A copy of a bench database, so each version starts from the same data. usage: copydb.py <from> <to>"""
import asyncio
import sys

import asyncpg

import common as C


async def main(a, b):
    c = await asyncpg.connect(C.SERVER + "postgres")
    await c.execute(f'create database "{b}" template "{a}" strategy file_copy')
    (C.OUT / f"{b}.org").write_text((C.OUT / f"{a}.org").read_text())
    print("copied", a, "to", b)


asyncio.run(main(*sys.argv[1:3]))
