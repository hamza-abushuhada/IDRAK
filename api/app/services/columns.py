import logging

from .. import db
from ..auth import Ctx
from ..cleaning import learning, referee
from ..cleaning import sector as SEC
from ..cleaning.fields import ENTITY_KEY, FIELDS, auto_map, remembered_entity
from . import ai

log = logging.getLogger(__name__)


async def ask_referee(ctx: Ctx, headers: list[str], rows: list[list], mapping: dict[str, dict],
                      skip: set[str]) -> dict[str, dict]:
    if not ai.available() or not referee.candidates(headers, mapping, skip):
        return mapping
    if not await ai.budget_reserve(ctx.org_id):
        return mapping
    try:
        return await referee.arbitrate(
            headers, rows, mapping,
            lambda judge, decided: ai.map_columns(judge, decided, ctx.org_id, ctx.user.id), skip=skip)
    finally:
        await ai.budget_release(ctx.org_id)


SHARED_TTL = 600
SHARED_SQL = """select header_key, field, orgs, voters, total from (
                   select v.header_key, v.field, count(*) orgs, count(distinct v.voted_by) voters,
                          sum(count(*)) over (partition by v.header_key) total
                     from mapping_votes v join organizations o on o.id = v.org_id
                    where not o.is_demo
                    group by v.header_key, v.field) t
                  where orgs >= $1"""


async def shared_synonyms() -> dict[str, str]:
    hit = db.cache_get(("shared_synonyms",), SHARED_TTL)
    if hit is not None:
        return hit
    try:
        shared = learning.promote(await db.fetch(SHARED_SQL, learning.MIN_ORGS))
    except Exception:
        log.warning("shared synonyms unavailable", exc_info=True)
        shared = {}
    return db.cache_set(("shared_synonyms",), shared)


async def record_votes(ctx: Ctx, votes: list[tuple[str, str]]) -> None:
    if not votes:
        return
    try:
        async with db.transaction() as c:
            await c.executemany("""insert into mapping_votes(org_id,header_key,field,voted_by) values($1,$2,$3,$4)
                                   on conflict (org_id,header_key) do update
                                   set field=excluded.field, voted_by=excluded.voted_by, updated_at=now()""",
                                [(ctx.org_id, k, f, ctx.user.id) for k, f in votes])
    except Exception:
        log.warning("mapping votes not saved", exc_info=True)


async def load_memory(org_id: str, headers: list[str]) -> dict | None:
    fp = learning.fingerprint(headers)
    if fp is None:
        return None
    try:
        return await db.fetchrow("select columns, entity, signature, confirmed_by from mapping_fingerprints"
                                 " where org_id=$1 and fingerprint=$2", org_id, fp)
    except Exception:
        log.warning("file memory unavailable", exc_info=True)
        return None


async def forget_memory(org_id: str, column_lists: list[list[str]]) -> None:
    try:
        gone = {fp for cols in column_lists if (fp := learning.fingerprint(cols or []))}
        if not gone:
            return
        for r in await db.fetch("select columns from uploads where org_id=$1", org_id):
            gone.discard(learning.fingerprint(r["columns"] or []))
        if gone:
            await db.execute("delete from mapping_fingerprints where org_id=$1 and fingerprint = any($2::text[])",
                             org_id, list(gone))
    except Exception:
        log.warning("file memory not forgotten", exc_info=True)


async def remember(ctx: Ctx, headers: list[str], rows: list[list], mapping: dict, state: dict) -> None:
    try:
        rec = learning.file_memory(headers, rows, mapping, state)
        if rec is None:
            return
        fp, saved = rec
        await db.execute("""insert into mapping_fingerprints(org_id,fingerprint,columns,entity,signature,confirmed_by)
                            values($1,$2,$3,$4,$5,$6)
                            on conflict (org_id,fingerprint) do update
                            set columns=excluded.columns, entity=excluded.entity, signature=excluded.signature,
                                confirmed_by=excluded.confirmed_by, updated_at=now()""",
                         ctx.org_id, fp, saved["columns"], saved["entity"], saved["signature"],
                         ctx.user.id if saved["entity"] else None)
    except Exception:
        log.warning("file memory not saved", exc_info=True)


async def industry(org_id: str) -> str | None:
    try:
        return SEC.from_industry(await db.fetchval("select industry from organizations where id=$1", org_id))
    except Exception:
        log.warning("industry unavailable for sector detection", exc_info=True)
        return None


async def read(ctx: Ctx, headers: list[str], rows: list[list]) -> dict:
    saved = await load_memory(ctx.org_id, headers)
    from_file = learning.apply_file_memory(headers, rows, saved) if saved else None
    if from_file:
        mapping, explicit_unused = from_file
    else:
        mapping = auto_map(headers, rows, shared=await shared_synonyms())
        remembered = {r["match_value"]: (r["replace_value"] or "")
                      for r in await db.fetch(
                          "select match_value, replace_value from cleaning_rules"
                          " where org_id=$1 and column_kind='column'", ctx.org_id)}
        explicit_unused = set()
        used_rules = [h for h in headers if h in remembered]
        if used_rules:
            await db.execute("update cleaning_rules set times_applied = times_applied + 1"
                             " where org_id=$1 and column_kind='column' and match_value = any($2::text[])",
                             ctx.org_id, used_rules)
        for h in headers:
            if h not in remembered:
                continue
            want = remembered[h]
            if want == "":
                mapping[h] = {"field": None, "confidence": 1.0, "source": "memory"}
                explicit_unused.add(h)
            elif want in FIELDS:
                mapping[h] = {"field": want, "confidence": 1.0, "source": "memory"}
        held = {m.get("field") for m in mapping.values()}
        for h in used_rules:
            if learning.stock_read_as_sold(h, mapping[h]["field"], held):
                mapping[h] = {"field": "stock", "confidence": 0.8, "source": "memory", "review": True}
        seen_fields: set[str] = set()
        for h in headers:
            f = mapping[h]["field"]
            if f and f in seen_fields:
                mapping[h] = {"field": None, "confidence": 0.0, "source": None}
            elif f:
                seen_fields.add(f)
    mapping = await ask_referee(ctx, headers, rows, mapping, explicit_unused)
    if from_file and (carried := learning.carried_entity(headers, mapping, saved)):
        mapping[ENTITY_KEY] = remembered_entity(headers, mapping, carried)
    return mapping
