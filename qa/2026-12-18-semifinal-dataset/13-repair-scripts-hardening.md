# 13 · The repair scripts, hardened

**2026-12-19 · nothing has been run against any database.**

The review of `08`/`09` was right on every count. The scripts were rewritten, not
patched. This records what changed, what is verified, and what only a real
PostgreSQL can settle.

## The type bug was real, and no parser could have caught it

`jsonb` is indexed by `integer`. `WITH ORDINALITY` counts in `bigint`. So
`r.jr ->> (c.ord - 1)` asks for an operator that does not exist, and PostgreSQL
rejects it at run time — `operator does not exist: jsonb ->> bigint`. Every
position is now cast twice, at the `max()` and again on the column:

```sql
max(case when (up.mapping -> c.col) ->> 'field' = 'cost'
         then (c.ord - 1)::integer end)::integer as i_cost
```

This matters beyond the fix itself: **a syntax parser cannot see a type error.**
`pglast` parsed the broken version happily. That is why the rehearsal below
exists, and why "it parses" is never again offered as evidence that a script runs.

## What the scripts now enforce

Everything that matters is inside one `DO` block — one statement, so one
transaction. Backup, update and verification either all hold or none happened,
and every failure is a `RAISE EXCEPTION` that rolls the whole thing back.

| # | check | refuses when |
|---|---|---|
| — | organization identity | the name resolves to 0 or 2+ organizations, or ≠ the pinned UUID |
| — | organization **shape** | sales uploads ≠ 9, or file-imported sale lines ≠ 77,768 |
| — | already applied | the backup already holds rows for this organization |
| 10 | cleaning changes | any change not `rejected` — the raw rows are not what was imported |
| 11 | POS sales | any sale with a `pos_connection_id` |
| 12 | ambiguous sales | an invoice number naming two sales in one upload |
| 13 | ambiguous file keys | one SKU carrying two costs in one invoice |
| 14 | unmatched lines | a stored line with no file row behind it |
| 15 | ambiguous stored keys | the same product twice in one sale |
| — | row count | the repair set is not exactly **3,854** |
| — | scope, after the lock | any target row with `org_id` ≠ semifinal |
| — | concurrency | any target row whose cost moved while the script was preparing |
| — | backup count | fewer or more than 3,854 rows recorded |
| — | write count | fewer or more than 3,854 rows written |
| — | residue | any row still differing from its file cost |
| — | **net sales** | ≠ 483,400.550 — revenue must not move at all |
| — | gross profit before returns | ≠ 118,667.158 |
| — | gross profit net of returns | ≠ 117,348.015 |

The name is no longer trusted on its own: resolution is by slug **or** name
**and** the two shape invariants, which only this dataset satisfies. Pinning the
real UUID (one line, from the preflight) adds a third, independent check rather
than replacing them — a pinned UUID can be mistyped and still name a real
organization, so it is a check, not a substitute for one.

## Concurrency

The 3,854 rows are taken with `FOR UPDATE` and held for the rest of the
transaction. Only after the lock is each row re-checked against the value the
backup recorded, so anything written between preparing and updating is caught
rather than overwritten. The `UPDATE` itself matches on
`si.unit_cost = b.old_cost`, so a row that moved is not written at all — and
then the write count fails and everything rolls back.

## The backup

`repair_a2.sale_items_unit_cost_backup` — its own schema, outside PostgREST's
reach, RLS enabled with no policy, and `REVOKE ALL` from `public`, `anon` and
`authenticated`. It is permanent, dedicated to this operation, keyed by
`item_id`, stamped with a `run_id`, and never deleted by the rollback. A second
run of the backfill is refused because the backup already holds rows.

The repair reads **only** that table. It cannot write a cost that was not
recorded first — not by construction of the query, but because the query has no
other source.

## The rehearsal — how to verify on the real PostgreSQL without writing

`08a-rehearsal.sql` is `08-backfill.sql` statement for statement, ending in a
deliberate `RAISE EXCEPTION`. It performs the lock, the backup insert, the update
and all seventeen checks against the live database, then rolls everything back
and reports the measured numbers in its error message. Nothing is kept.

That is the only honest way to type-check these scripts here: there is no local
PostgreSQL, Docker will not start on this machine, and the production database is
not ours to write to. **Run the rehearsal first and read its message.** If it
says every check passed and the three figures are right, the backfill will do
exactly what the rehearsal just did and keep it.

## What is verified, and what is not

**Verified:** all 4 files parse under `libpg_query`, PostgreSQL's own grammar;
every `DO` body parses under its **PL/pgSQL** parser (55, 55 and 48 statements);
all 304 SQL statements embedded inside those bodies parse individually; no
organization UUID is embedded in any file; the money columns are all
`numeric(12,3)`, so the sums are exact decimals and the comparisons to three
places are safe; and `quantity × cost` needs no rounding, because every quantity
in the dataset is a whole number and no cost has more than three decimals, so the
`q3()` used in the independent calculation and the bare product used in SQL agree
exactly.

**Not verified, and only the rehearsal can settle it:** that every column exists
under the name used, that every type resolves (the `::integer` fix included), and
that the join plan is what it should be. A parser checks shape, not meaning.

A second limit worth stating plainly: the negative control found that
`libpg_query` **accepted** a malformed column-alias list that PostgreSQL itself
would reject. So the parser's clean bill is a floor, not a ceiling.

**One bug was found and fixed during this hardening**, after the scripts were
first written: `drop table if exists _a2_file` resolves through `search_path`,
which would have dropped a permanent table of that name had one existed. It is
now `drop table if exists pg_temp._a2_file`.

## Files

| file | writes? | |
|---|---|---|
| `repair/10-preflight-readonly.sql` | **no** | the organization UUID, the column types, the jsonb shapes |
| `repair/07-dry-run.sql` | **no** | the guards and the projected totals (unhardened; superseded by the rehearsal) |
| `repair/08a-rehearsal.sql` | **no** | the full run, rolled back, on the real database |
| `repair/08-backfill.sql` | yes | backup + update + verify, one transaction |
| `repair/09-rollback-backfill.sql` | yes | restores every recorded value, keeps the backup |

None of them contains an organization UUID, so none of them discloses anything
about semifinal. Once the preflight gives the UUID it goes into a copy that stays
off this repository, which is public.

## Order

1. `10-preflight-readonly.sql` — read only
2. `08a-rehearsal.sql` — writes nothing, proves the rest
3. `08-backfill.sql` — only if the rehearsal passed
4. the dashboard, over 2025-09-01 → 2026-12-16: **118,667.158** and **117,348.015**
5. `09-rollback-backfill.sql` — only if something is wrong

## Out of scope, unchanged

BUG-02 (tax), BUG-03, BUG-UNDO-001/002/003 and the POS missing-cost gap stay
open. A2's forward behaviour is already live and is not touched here.
