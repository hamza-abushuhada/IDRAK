"""Review legacy product links on a disposable local copy after migration 019.

From api/, run python db/backfill_connect_identity.py --database idrak_copy_demo
--port 5432 --user postgres --org <uuid>. Inspect the proposed source-record and
product IDs, then repeat with --apply-reviewed <digest> to insert only the
eligible links. Products inferred from receipt names have no product event to
prove their identity. These stay unlinked for manual review.
"""

import argparse
import asyncio
import hashlib
import json
import re
from collections import Counter
from uuid import UUID

import asyncpg


_COPY_NAME = re.compile(r"idrak_(?:copy|test)_[a-z0-9_]+")

# A source row alone is insufficient. A product must belong to the same
# connection, and two external IDs on one product may indicate an old name merge.
_REPORT = """
with sources as (
    select id, org_id, connection_id, provider_code, account_ref, event_type,
           external_id, internal_id,
           count(*) over (partition by connection_id, internal_id) as source_count
      from pos_source_records
     where org_id=$1 and entity='products'
), owned as (
    select id, org_id, pos_connection_id, upload_id
      from products where org_id=$1 and pos_connection_id is not null
)
select s.id as source_record_id, s.external_id, p.id as product_id, c.id as connection_id,
       case
         when s.id is null then 'no_product_event'
         when c.id is null or s.provider_code<>c.provider_code or s.account_ref<>c.account_ref
              or s.event_type<>'product' or s.external_id=''
              or s.external_id ~ '^[[:space:]]|[[:space:]]$' then 'invalid_source'
         when p.id is null or p.pos_connection_id<>c.id or p.upload_id is not null then 'wrong_owner'
         when m.internal_id=p.id then 'already_linked'
         when m.internal_id is not null then 'conflicting_link'
         when s.source_count>1 or exists (
            select 1 from pos_entity_map other
             where other.org_id=$1 and other.connection_id=c.id
               and other.kind='product' and other.internal_id=p.id
         ) then 'ambiguous'
         else 'eligible'
       end as decision
  from sources s full join owned p on p.id=s.internal_id
  left join pos_connections c on c.org_id=$1 and c.id=coalesce(s.connection_id, p.pos_connection_id)
  left join pos_entity_map m on m.org_id=$1 and m.connection_id=c.id
       and m.kind='product' and m.external_id=s.external_id
 order by s.id, p.id
"""


async def backfill(conn, org_id: UUID, apply_reviewed: str | None = None) -> dict:
    """Recompute the exact proposal under lock before any reviewed insert."""
    apply = apply_reviewed is not None
    async with conn.transaction(readonly=not apply):
        # The client connects to loopback. PostgreSQL's own address can be a
        # private container IP when the local port is forwarded by the CI service.
        database = await conn.fetchval("select current_database()")
        if not _COPY_NAME.fullmatch(database):
            raise ValueError("A local idrak_copy_* or idrak_test_* database is required")
        if apply:
            # This is an offline copy. Refuse concurrent writes instead of waiting.
            await conn.execute("""lock table pos_connections, pos_source_records, products,
                                  pos_entity_map in share row exclusive mode nowait""")
        rows = await conn.fetch(_REPORT, org_id)
        proposal = [database, org_id, [list(row) for row in rows]]
        digest = hashlib.sha256(json.dumps(proposal, default=str).encode()).hexdigest()
        eligible = [row for row in rows if row["decision"] == "eligible"]
        if apply:
            if apply_reviewed != digest:
                raise ValueError("The proposal differs from the reviewed digest. Run the dry run again.")
            await conn.executemany(
                """insert into pos_entity_map(org_id,connection_id,kind,external_id,internal_id)
                   values ($1,$2,'product',$3,$4)""",
                [(org_id, r["connection_id"], r["external_id"], r["product_id"]) for r in eligible])
        # Only local UUIDs are printed. External identifiers stay in the database.
        return {"org_id": org_id, "digest": digest, "inserted": len(eligible) if apply else 0,
                "counts": Counter(r["decision"] for r in rows),
                "rows": [{k: v for k, v in row.items() if k != "external_id"} for row in rows]}


async def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--database", required=True)
    parser.add_argument("--port", required=True, type=int)
    parser.add_argument("--user", required=True)
    parser.add_argument("--org", required=True, type=UUID)
    parser.add_argument("--apply-reviewed", metavar="DIGEST")
    args = parser.parse_args()
    if not _COPY_NAME.fullmatch(args.database):
        parser.error("Use a disposable local idrak_copy_* or idrak_test_* database")
    conn = await asyncpg.connect(host="127.0.0.1", port=args.port, user=args.user, database=args.database)
    try:
        report = await backfill(conn, args.org, args.apply_reviewed)
        print(json.dumps(report, default=str, indent=2))
    finally:
        await conn.close()


if __name__ == "__main__":
    asyncio.run(main())
