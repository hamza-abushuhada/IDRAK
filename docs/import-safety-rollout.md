# Import safety: migration 017, deploy order, rollback

Branch `fix/data-cleaning-import-safety`. Nothing here has been run on any live
environment yet.

## 1. What the migration does

`api/db/migrations/017_import_safety.sql`, in full:

```sql
alter table uploads add column if not exists content_hash text;
create index if not exists uploads_org_content_hash on uploads(org_id, content_hash)
  where content_hash is not null;
```

It adds a nullable column and a partial index. It runs no `update`, `delete` or
`drop`, touches no other table, and rewrites no row: on PostgreSQL 11+ adding a
nullable column with no default is a catalogue change only, so existing uploads
keep every value they have and `content_hash` reads as null for all of them. The
index covers only rows that have a hash, so it starts empty and grows with new
uploads. Both statements are `if not exists`, so a second run is a no-op.

Files imported before the migration therefore have no fingerprint. They are
still protected by the invoice-level guard (same number, day and branch is not
imported twice); only the "same file under a different name" check needs a hash
on both sides.

## 2. Running it on Supabase

The API reads `DATABASE_URL`; on Supabase that is the project's Postgres
connection string (Project settings → Database → Connection string → URI). Either
route applies the same file:

**a. The repository's runner** — applies every pending migration and records it:

```
cd api
$env:DATABASE_URL = "<the project's URI>"
python db/migrate.py
```

It prints `apply 017_import_safety.sql` and then `migrations up to date`. Through
the transaction pooler (port 6543) prepared statements are off by design; the
runner connects with `statement_cache_size=0`, so either port works.

**b. The SQL editor** — paste the two statements of §1 and run them. Then record
the file so the runner does not try again:

```sql
insert into schema_migrations(name) values ('017_import_safety.sql')
  on conflict do nothing;
```

Either way, verify:

```sql
select count(*) from information_schema.columns
 where table_name='uploads' and column_name='content_hash';   -- 1
select indexname from pg_indexes where indexname='uploads_org_content_hash';
```

It needs no table lock worth planning around: adding a nullable column with no
default rewrites nothing, and the partial index starts empty.

## 2b. Deploy order

The code does not depend on the order. `api/app/routers/data.py` asks once
whether `uploads.content_hash` exists (`uploads_have_hash()`); while it does
not, the insert leaves the column out and the duplicate-file guard stays off,
with a warning in the log. The run is read through `to_jsonb(u) ->> 'content_hash'`,
which works on both schemas. A missing column is re-checked after a minute, so
the guard starts working as soon as the migration lands, without a restart.

Recommended order, either way round:

1. Merge to `main` after review.
2. Run the migration on staging first, as above, and upload one synthetic file
   twice under two names: the second apply must come back `duplicate_file`.
3. Run it on production.
4. Deploy the API and the web app.
5. Check: the two queries above, and that the API log no longer carries
   "uploads.content_hash is missing".

## 2c. Compatibility with the production schema, checked without running it

- `uploads` is created in `001_core.sql` (public schema, one such table in the
  database) and holds no `content_hash` column and no index of that name: the
  only other `content_hash` in the schema belongs to `pos_source_records`, a
  different table, and the code's probe asks for `table_name='uploads'`.
- **This exact shape has already run on this exact table in production.**
  `004_import_batches.sql` does `alter table uploads add column if not exists
  batch_id …` followed by `create index if not exists uploads_batch_idx …`.
  017 is that same pair of statements.
- No view selects from `uploads`, so nothing has to be recreated; and the schema
  uses no column-level grants, so the new column inherits the table's privileges
  and needs no GRANT. RLS policies are row predicates and name no columns.
- The migration runner wraps the file in one transaction, and both statements are
  `if not exists`, so a partial or repeated run leaves the schema identical.
- Lock profile: `add column` with no default and no `not null` is a catalogue
  change and rewrites no row. `create index` (not CONCURRENTLY, because the
  runner holds a transaction) takes a SHARE lock on `uploads` while it builds —
  but the index is partial on `content_hash is not null`, which is true of no
  existing row, so it is built empty and the lock is held for an instant. The
  only wait is for writes to `uploads` already in flight; whole table size does
  not matter.

Not verified: the live schema itself was not read, as asked. Everything above is
from the migration chain in this repository, which is what produced that schema.

## 3. Rollback

- **Code only** (keep the column): deploy the previous build. The column is
  unused by it and harmless.
- **Code and schema**: deploy the previous build, then
  `drop index if exists uploads_org_content_hash;`
  `alter table uploads drop column if exists content_hash;`
  and `delete from schema_migrations where name='017_import_safety.sql';`
  This loses the fingerprints of files uploaded in between; it removes no upload,
  sale, product or customer.
- **The new build with the column dropped** also works: the guard turns itself
  off, as in §2.

Undo of an import is unchanged by the migration. Runs applied before this branch
did not record the stock they overwrote, so undoing one of those is refused with
`undo_unsafe` and an explanation, instead of putting a wrong quantity back.

## 4. What has been verified, and where

`.github/workflows/import-safety.yml` runs the whole suite on a PostgreSQL 16
service container that GitHub creates for the job and throws away with it:
synthetic data only, no secret, no Docker on anyone's machine. The last step
fails the job if the real-database tests were skipped, because a skipped test
proves nothing.

Latest run: **545 tests pass with no database (20 skipped there, the integration
ones), then 28 integration tests pass against real PostgreSQL — 0 failures,
0 errors, 0 skipped.**

What the real database proved that the fake connection could not:

- migration 017 applies to a database that already holds uploads, and every
  stored value is byte-identical afterwards;
- it adds a nullable text column and the partial index, and running it twice
  changes nothing;
- the app takes files before the migration and guards after it;
- the partial index serves the fingerprint predicate;
- and it found a real defect: every guarded restore in undo compared a numeric
  column with a float out of the run's stats, so `cost = $4` never matched and
  undo silently put nothing back. Fixed, and now proven by the undo scenarios.

To run the same suite anywhere else:

```
$env:IDRAK_TEST_DATABASE_URL = "postgresql://postgres:postgres@localhost:5432/postgres"
cd api; python -m unittest app.routers.test_import_integration -v
```

The suite identifies the server before any DDL: the address must be loopback, or
`IDRAK_TEST_ALLOW_REMOTE` must carry the exact consent sentence and the host must
not be one a managed provider serves production from; and the server is read
first, refusing one that already holds IDRAK's tables or a Supabase `auth.users`
with accounts. The only database it drops is the `idrak_test_<random>` one it
created. A database called `postgres` grants it nothing — production is called
that too.

## 5. Still open

Runs applied before this branch did not record the stock they overwrote, so
undoing one of those is refused with `undo_unsafe` and an explanation rather
than putting a wrong quantity back. The old values were never kept; there is
nothing to restore from.
