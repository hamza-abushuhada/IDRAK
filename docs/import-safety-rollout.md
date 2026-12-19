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

## 2. Deploy order

The code does not depend on the order. `api/app/routers/data.py` asks once
whether `uploads.content_hash` exists (`uploads_have_hash()`); while it does
not, the insert leaves the column out and the duplicate-file guard stays off,
with a warning in the log. The run is read through `to_jsonb(u) ->> 'content_hash'`,
which works on both schemas. A missing column is re-checked after a minute, so
the guard starts working as soon as the migration lands, without a restart.

Recommended order, either way round:

1. Merge to `main` after review.
2. Run the migration:
   `cd api; python db/migrate.py` with `DATABASE_URL` pointing at the target
   database. It applies every pending file and records it in `schema_migrations`.
3. Deploy the API and the web app.
4. Check: `select count(*) from information_schema.columns where table_name='uploads'
   and column_name='content_hash';` returns 1, and the API log no longer carries
   "uploads.content_hash is missing".

Staging first, with a synthetic file uploaded twice under two names: the second
apply must come back `duplicate_file`.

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

## 4. Not verified yet

`api/app/routers/test_import_integration.py` covers the migration and the twelve
scenarios against a real PostgreSQL. It skips unless `IDRAK_TEST_DATABASE_URL`
is set, and no such server was available here, so those twenty tests have not
run anywhere yet. To run them on any throwaway server:

```
$env:IDRAK_TEST_DATABASE_URL = "postgresql://postgres:postgres@localhost:5432/postgres"
cd api; python -m unittest app.routers.test_import_integration -v
```

It creates its own `idrak_test_<random>` database, applies the migrations to it,
runs on synthetic data, and drops it. It refuses to run if the URL's database is
not `postgres`, `template1` or `idrak_test*`.
