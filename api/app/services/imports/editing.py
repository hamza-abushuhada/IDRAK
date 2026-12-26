from collections import Counter, defaultdict

from fastapi import HTTPException

from ... import db
from ...auth import Ctx
from ...cleaning import engine
from ...cleaning.context import load_context
from ...cleaning.fields import kind_of
from ...cleaning.result import blocks
from .values import IMPORTED, rowcount

_SAME_EVERYWHERE = {"branch", "payment", "city", "area", "category", "company"}


def _after_edit(stats: dict, row: int, column: str, old: str, before: list[dict], after: list[dict],
                field_of, everywhere: bool, taxed_rows: set[int]) -> dict:
    def answered(f: dict) -> bool:
        if f["row"] == row and (f["column"] == column or f["reason"] in engine.ROW_FLAGS):
            return True
        if f["reason"] == "missing_tax" and f["row"] in taxed_rows:
            return True
        return everywhere and f["column"] == column and f.get("value") == old

    kept, gone = [], []
    for f in stats.get("flags", []):
        (gone if answered(f) else kept).append(f)
    now = [{**f, "row": row} for f in after if f["reason"] in engine.ROW_FLAGS or f["column"] == column]
    flags = now + kept
    if stats.get("flag_count", 0) <= len(stats.get("flags", [])):
        count = Counter(f["reason"] for f in flags)
    else:
        count = Counter({i["key"]: i["count"] for i in stats.get("issues", []) if i["kind"] == "flag"})
        count.subtract(f["reason"] for f in before if f["reason"] in engine.ROW_FLAGS)
        count.subtract(f["reason"] for f in gone if f["reason"] not in engine.ROW_FLAGS)
        count.update(f["reason"] for f in now)
    shown = defaultdict(list)
    for f in flags:
        shown[f["reason"]].append(f)
    cards = {i["key"]: i for i in stats.get("issues", []) if i["kind"] == "flag"}
    issues = [i for i in stats.get("issues", []) if i["kind"] != "flag"]
    for reason, n in count.items():
        if n > 0:
            card = engine.flag_issue(reason, n, shown[reason])
            issues.append(card if shown[reason] else {**cards[reason], "count": n})
    out = {**stats, "flags": flags[:500], "flag_count": max(sum(n for n in count.values() if n > 0), 0),
           "issues": engine.by_weight(issues)}
    if "blocking_all" in stats:
        held = [x for x in stats["blocking_all"]
                if not (x[0] == row and (x[1] == column or x[2] in engine.ROW_FLAGS))]
        held += [[row, f["column"], f["reason"]] for f in now if blocks(f, field_of)]
        out["blocking_all"], out["blocking_flag_count"] = held, len(held)
        out["blocking_flags"] = [f for f in flags if blocks(f, field_of)][:500]
    return out


async def edit_cell(run_id: str, row: int, column: str, value: str, remember: bool, ctx: Ctx):
    r = await db.fetchrow("""select r.upload_id, r.imported_at, r.reverted_at, r.stats->>'entity' entity, r.stats->>'sector' sector,
                                    u.columns, u.mapping
                             from cleaning_runs r join uploads u on u.id=r.upload_id where r.id=$1 and r.org_id=$2""", run_id, ctx.org_id)
    if not r:
        raise HTTPException(404)
    if r["imported_at"] and not r["reverted_at"]:
        raise HTTPException(409, IMPORTED)
    d = await db.fetchrow("select raw_rows from upload_data where upload_id=$1", r["upload_id"])
    if column not in r["columns"] or not 0 <= row < len(d["raw_rows"]):
        raise HTTPException(404, "No such cell")
    ci = r["columns"].index(column)
    old = d["raw_rows"][row][ci]
    old = "" if old is None else str(old)
    fields = {h: ((r["mapping"] or {}).get(h) or {}).get("field") for h in r["columns"]}
    known = await load_context(ctx.org_id)

    async def row_flags():
        cells = ["" if v is None else str(v) for v in d["raw_rows"][row]]
        for ch in await db.fetch("""select column_name, new_value from cleaning_changes where run_id=$1 and row_index=$2
                                    and column_name<>'*' and status<>'rejected'""", run_id, row):
            cells[r["columns"].index(ch["column_name"])] = ch["new_value"] or ""
        return engine.run(r["columns"], [cells], fields, known, entity=r["entity"], sector=r["sector"])["flags"]

    before = await row_flags()
    await db.execute("delete from cleaning_changes where run_id=$1 and row_index=$2 and column_name=$3", run_id, row, column)
    await db.execute("""insert into cleaning_changes(org_id,run_id,row_index,column_name,old_value,new_value,rule,category,confidence,status)
                        values($1,$2,$3,$4,$5,$6,'memory','memory',1,'approved')""", ctx.org_id, run_id, row, column, old, value)
    learned, also = False, 0
    field = fields[column]
    kind = kind_of(field)
    if remember and kind in engine.CATEGORICAL and old:
        await db.execute("""insert into cleaning_rules(org_id,column_kind,match_value,replace_value,created_by) values($1,$2,$3,$4,$5)
                            on conflict (org_id,column_kind,match_value) do update set replace_value=excluded.replace_value""", ctx.org_id, kind, old, value, ctx.user.id)
        learned = True
        also = rowcount(await db.execute("""update cleaning_changes set new_value=$3, rule='memory', status='approved'
                                             where run_id=$1 and column_name=$2 and old_value=$4 and row_index<>$5""",
                                          run_id, column, value, old, row))
        if kind in _SAME_EVERYWHERE:
            also += rowcount(await db.execute(
                """insert into cleaning_changes(org_id,run_id,row_index,column_name,old_value,new_value,rule,category,confidence,status)
                   select $1,$2,(t.ord-1)::int,$3,$4,$5,'memory','memory',1,'approved'
                   from upload_data d, jsonb_array_elements(d.raw_rows) with ordinality t(e, ord)
                   where d.upload_id=$6 and t.e->>$7::int = $4
                     and not exists (select 1 from cleaning_changes c where c.run_id=$2 and c.column_name=$3 and c.row_index=t.ord-1)""",
                ctx.org_id, run_id, column, old, value, r["upload_id"], ci))
    after = await row_flags()
    taxed_rows: set[int] = set()
    inv = next((i for i, h in enumerate(r["columns"]) if fields[h] == "invoice_number"), None)
    if field == "tax" and value.strip() and inv is not None:
        number = d["raw_rows"][row][inv]
        taxed_rows = {i for i, x in enumerate(d["raw_rows"]) if number and x[inv] == number}
    async with db.transaction() as c:
        stats = await c.fetchval("select stats from cleaning_runs where id=$1 for update", run_id)
        if stats:
            await c.execute("update cleaning_runs set stats=$2 where id=$1", run_id, _after_edit(
                stats, row, column, old, before, after, fields.get, learned and kind in _SAME_EVERYWHERE, taxed_rows))
    return {"ok": True, "learned": learned, "also": also}
