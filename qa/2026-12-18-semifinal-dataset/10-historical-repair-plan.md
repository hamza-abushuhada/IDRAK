# 10 — Historical data repair plan for A1 and A2

Branch: **`fix/a2-historical-unit-cost`** (no new branch created, as instructed).
Status: **plan only, now measured.** Nothing executed. No record modified, no re-import, no
destructive SQL, no migration, no merge, no deploy. A3, the POS missing-cost gap, tax and Money
Leaks are untouched.

**Phase A ran against the production database on 18 December 2026** (read-only, one SELECT). The
measured results are in [`11-phase-a-assessment.md`](11-phase-a-assessment.md) and are folded into
§2.5 and §5.2 below. **The headline: A2's historical damage is confined to `semifinal`, the
synthetic QA organization.** No real merchant data needs the A2 repair.

I have **no database credentials and did not connect to any database.** Every finding below comes
from reading the code and schema in this repository and from independent `Decimal` arithmetic over
the synthetic source files. The read-only SQL in [`repair/`](repair/) is written for *you* to run;
its output is what turns this plan's estimates into measured facts.

---

## 1. The headline: only half of this needs a data repair

**A1 requires no historical repair at all.**

A1 was a read-side defect. The importer always stored `sales.subtotal` and `sales.discount`
correctly — the queries simply failed to use them. Verified in report 08 against the real writer:
a 10.000 invoice with 1.000 off is stored as `subtotal 10.000, discount 1.000, total 9.000`, which
is right. **Deploying the A1 branch closes A1 for all history, in every organization, with no data
change.** That is already proven by the 34 tests in `test_sales_money.py`.

**A2 is the only one that needs stored data to move.** `sale_items.unit_cost` was written at import
time from the product catalogue instead of the row, and no code path revisits it.

This halves the problem and removes the riskiest part of it.

---

## 2. What is affected, precisely

### 2.1 The conditions, all of which must hold

A stored `sale_items` row is wrong only when **every** one of these is true:

1. its sale came from a **file import** (`sales.upload_id is not null`), and
2. the file **carried a cost** for that line (a `cost` column, or a `profit` column the importer
   derives cost from), and
3. the product **already existed** when that file was imported, and
4. the product's catalogue cost at that moment **differed** from the row's cost.

### 2.2 What is categorically not affected

| | Why |
|---|---|
| **POS sales** (Loyverse, Lab, Demo) | `pipeline.py:305` writes `line.unit_cost` from the event. The resolver's cost was never used. Also naturally out of scope: POS sales have `upload_id is null`, so the repair cannot reach them |
| **Purchases** | `data.py:1348` discards the resolver's cost (`pid, _ =`); purchase lines use `line_total / quantity` |
| **Product and price-list imports** | `data.py:1460` also discards it |
| **Files with no cost or profit column** | Condition 2 fails. Those lines *legitimately* hold the product cost, and **must not be touched** |
| **Products whose cost never moved** | Condition 4 fails. Measured on the dataset: these contribute exactly 0.000 |
| **Revenue, discounts, tax, quantities, totals** | A2 touches `unit_cost` only |

### 2.3 Measured size on the semifinal dataset

From the source files (`repair/`-equivalent arithmetic, script `match.py` logic):

| | |
|---|---|
| Invoices | 24,950 |
| Sale item lines | 77,768 |
| **Lines whose stored cost is wrong** | **3,854 (4.96 %)** |
| Lines already correct | 73,914 |
| Lines with no cost in the file | **0** |
| Affected files | `03` (900), `04` (928), `05` (784), `06` (774), `07` (407), `11_returns` (61) |
| Financial effect | COGS 372,190.142 → **370,012.030**; gross profit +2,178.112 |

**Fewer than 5 % of lines need to change.** That ratio is the single most important input to the
re-import-versus-backfill decision.

### 2.4 Line matching is unambiguous here

The repair must map a raw file row back to its stored line. Measured across all 24,950 invoices:

| | |
|---|---|
| Invoices containing the same product twice | **0** |
| Invoices ambiguous on (product, quantity, unit_price) | **0** |

So `(sale, product)` identifies a line uniquely in this data. The plan still treats ambiguity as
possible elsewhere and **refuses** rather than guesses (§5.3).

### 2.5 Other organizations — measured, 18 December 2026

Phase A answered this. The database holds **14 organizations**, of which **4 have file-imported
sales** and **1 also has POS**. The sales table partitions exactly:

| Provenance | Sales | Note |
|---|---|---|
| File imports (`upload_id` set) | 35,036 | the only rows A2 can touch |
| POS (`pos_connection_id` set) | 43 | never affected |
| **Neither** | **107,049** | seeded demo data — see §2.6 |
| **Total** | **142,128** | 35,036 + 43 + 107,049 balances to the row |

**Only 9 sales uploads map a cost or profit column (metric 27), and they account for exactly
77,768 lines (metric 40).** `semifinal` has exactly 9 sales uploads, and 77,768 is precisely the
line count computed independently from its source files. The two figures agreeing on both counts
places the whole cost-mapping set in `semifinal`.

**So condition 2 of §2.1 fails for every other organization.** The other three file-import orgs
never supplied a historical cost, so their 10,152 lines legitimately hold the product cost and
**must not be touched**. A2's repair scope is one synthetic organization.

### 2.6 The 107,049 sales with no provenance — expected, and out of scope

Three-quarters of the sales table has neither marker. **This is the demo seeder, not data loss.**

Only two code paths write `sales`: the file importer (`data.py:1298`, always sets `upload_id`) and
the POS pipeline (`pipeline.py:293`, always sets `pos_connection_id`). Neither can produce a row
with neither. The third writer is outside the application — `api/seed/seed.py:473`:

```python
await copy(conn, "sales", ["id","org_id","branch_id","employee_id","customer_id",
                           "invoice_number","sold_at","subtotal","discount","tax",
                           "total","payment_method","status"], sales)
```

The column list contains **neither** marker. The seeder builds the `al-nashama` demo store
(`seed.py:555`, `slug='al-nashama'`, `is_demo`) that `/me/join_demo` attaches trial users to, plus
further `is_demo` organizations at `seed.py:651`, and wipes them on re-run (`seed.py:611`).

**Consequence for the repair:** these rows have no upload, so no `raw_rows`, so **they can never be
repaired by either method** — but they also never had the defect, because the seeder writes its own
costs and never went through `product_id()`. They are correct as they stand. They are excluded from
the repair by the same `upload_id is not null` filter that excludes POS.

**One check is still worth running** (§8.1, follow-up query): confirm every one of the 107,049 sits
in an `is_demo` organization. If any sits in a real one, that row's provenance is unexplained and
this classification does not hold for it.

---

## 3. Are the source files available and reliable?

**Yes, and better than files on a disk: the rows are in the database.**

`upload_data.raw_rows` stores the complete original rows as JSONB at upload time
(`data.py:224`), and **nothing ever purges it.** It is deleted only with the upload itself
(`on delete cascade`). `cleaning_changes` stores every accepted correction for a run.

Together with `_materialize(headers, raw_rows, changes)` — the same function the importer calls at
`data.py:847` — the exact row set the import saw can be reproduced byte for byte, from the
database, with no reliance on anyone still having the CSV.

This is a strong result: it means a backfill reads from the same evidence a re-import would, and
the two differ only in how they apply it.

**Caveat to verify before relying on it:** `01-assess.sql` query 3 reports `has_rows` per upload.
Any upload where that is false cannot be repaired by either method and must be reported, not
guessed at.

---

## 4. The import lifecycle, inspected

I did not assume re-import was safe. Here is what the code actually does.

### 4.1 Undo (`POST /runs/{run_id}/undo`, `data.py:1535`)

```python
delete from sales     where upload_id=$1 and org_id=$2
delete from customers where upload_id=$1 and org_id=$2
<restore products.cost from stats.old_costs>
<restore products.price from stats.old_prices>
delete from products p where p.upload_id=$1 and not exists (select 1 from sale_items si where si.product_id=p.id)
_remove_imported_purchases(...)
update cleaning_runs set status='reverted', reverted_at=now()
```

### 4.2 Relationships that decide what undo destroys

| Foreign key | On delete | Consequence |
|---|---|---|
| `sale_items.sale_id → sales` | **cascade** | deleting a sale removes its lines. Clean |
| `sales.customer_id → customers` | **set null** | **deleting a customer does not delete its sales — it silently unlinks them** |
| `sale_items.product_id → products` | set null | a deleted product leaves orphan lines; undo avoids this by keeping products still in use |
| `sales.upload_id → uploads` | set null | deleting an upload orphans its sales rather than removing them |
| `upload_data.upload_id → uploads` | cascade | deleting an upload destroys the only copy of the source rows |

**The dangerous one is `customers`.** Undoing the *customers* upload would unlink all 24,000
invoices from their customers without deleting anything, and re-importing customers mints new ids —
the sales would stay unlinked, because sales bind to customers by phone **at import time only**.
Customer history, RFM segments and Customer Insights would be permanently wrong.

A sales-only re-import does not hit this, because the sales uploads are undone, not the customers
upload, and re-imported sales re-bind by phone against the preloaded `custs` map. But it is one
mis-click away, and the UI offers undo per file with no warning about this.

### 4.3 Idempotency and duplicate protection

| | |
|---|---|
| `sales.invoice_number` unique constraint | **none** |
| Any unique index preventing duplicate sales | **none found in `db/migrations/`** |
| Only guard against double import | `data.py:836` — `if run["imported_at"] and not run["reverted_at"]: 409 Already imported` |
| Undo re-entrancy | `undo_run` checks `imported_at` but **not** `reverted_at`, so it can run twice; the second pass deletes nothing and re-applies the same `old_costs`, so it is harmless but not guarded |

**The database will not stop a duplicate import.** Protection is a single application-level check.
If an undo deletes fewer rows than expected — for instance because an upload was deleted earlier and
its sales had `upload_id` set to null — a re-import creates a second copy of those invoices with
nothing to catch it. That is the central risk of the re-import route.

### 4.4 Other side effects of a re-import

- **Every `sales.id` and `sale_items.id` changes.** Nothing holds a foreign key to them besides
  `sale_items`, so integrity survives, but any external reference or saved link does not.
- `sales.created_at` is reset to now, losing the original import ordering.
- Branches, employees and categories are re-resolved; existing ones are reused, but newly created
  names are re-recorded in a new run's stats.
- The audit log gains `cleaning.undone` and a fresh import entry per file — the original import
  events remain, so history is added to rather than lost.
- Inventory is **not** touched by sales imports at all (`inventory_levels` is written only by
  `save_stock()`, `data.py:1422`), so neither route disturbs stock.

---

## 5. Controlled re-import versus targeted backfill

### 5.1 Comparison

| | Controlled re-import | **Targeted backfill** |
|---|---|---|
| Rows deleted | 24,950 sales + 77,768 lines | **0** |
| Rows written | 102,718 | **3,854 updates** |
| Columns changed | all | **`unit_cost` only** |
| `sales.id` / `sale_items.id` | **all new** | **preserved** |
| Customer links | re-bound by phone; correct if and only if the customers upload is left alone | **untouched** |
| Employee / branch links | re-resolved | **untouched** |
| `created_at` | reset | **preserved** |
| Duplicate-invoice risk | **real** — no DB constraint, one app-level guard | **none** — no insert happens |
| Partial-failure state | an undo that half-succeeds leaves the org missing sales | a transaction that aborts leaves everything as it was |
| Depends on | `raw_rows` + `cleaning_changes` + the whole import path re-running | `raw_rows` + `cleaning_changes` + one arithmetic rule |
| Rollback | re-run undo and import again — slow, and itself risky | **one UPDATE from a backup table** |
| Also fixes other latent import bugs | yes, in principle | no — by design |
| Blast radius | the organization's entire sales history | 4.96 % of one column |

### 5.2 Recommendation — targeted backfill, and it can wait

**Recommended: targeted backfill of `sale_items.unit_cost`. Phase A also shows it is not urgent.**

Phase A changed the priority, not the method. The affected data is **one synthetic QA organization**
(§2.5). There is no merchant looking at wrong profit because of A2, so the repair is housekeeping on
test data rather than a correction owed to a customer. The method below still stands and should
still be followed when it is done.

**A caveat Phase A also exposed:** catalogue-cost equality is **not** evidence of A2 damage, in
either direction. Metric 41 found 86,540 lines where `unit_cost` equals the current `products.cost`
and metric 42 found 1,380 where it differs — but neither number identifies the affected rows. A line
is A2-wrong when the row's cost differed from the catalogue **at import time**, and that row cost was
never stored. Every wrong line was written *with* the catalogue cost, so it reads as "equal" unless
the catalogue later moved for that product. Metric 42 therefore measures "products whose cost changed
after their sales were imported" (1,176 such overwrites recorded, metric 45), which overlaps the
affected set by accident and matches it nowhere.

**The 3,854-line prediction is unverifiable by SQL, by construction.** Only re-parsing
`upload_data.raw_rows` can confirm it — which is precisely what the backfill's dry run (step E3) does.
Treat E3's report, not any query, as the measurement.

The reasoning is proportionality. A2 is a one-column defect affecting under 5 % of rows, with a
known correct value available in the database. A re-import destroys and recreates 100 % of the
sales history — including 95 % of rows that are already correct — to fix it, in a schema with no
unique constraint to catch a duplicate, through an undo path whose neighbouring button would
silently sever every customer link. The risk is not proportionate to the defect.

The re-import route also has a subtler problem: it would re-run the *current* import code over
*old* files, so any other behaviour that changed between then and now would quietly rewrite history
too. That is a larger change than A2, and it would not be visible in the diff.

**Re-import stays the right answer in two cases**, both of which `01-assess.sql` identifies:

- an upload whose `raw_rows` are gone (nothing to backfill from, and nothing to re-import from
  either — such data cannot be repaired at all, only reported);
- an organization where invoices are ambiguous (§2.4) and the backfill refuses them. There,
  re-import is the only mechanical route, and it should be done per file, with the customers upload
  explicitly left alone.

### 5.3 How the backfill works

Per organization, per sales upload that is imported and not reverted:

1. Read `uploads.columns`, `uploads.mapping`, `upload_data.raw_rows`, and the run's
   `cleaning_changes`.
2. `rows = data._materialize(headers, raw_rows, changes)` — the importer's own function, so the
   rows are exactly what was imported.
3. For each row compute the cost by the **same rule the fixed importer uses**: the `cost` column,
   else derived from a `profit` column, parsed with `data._money`. Reuse `data._num` and the
   documented `row_cost` logic.
4. Group rows by invoice number; split by sign of quantity (positive → the `completed` sale,
   negative → the `returned` document), matching how the importer builds them.
5. Load the stored lines for that invoice via `sales.upload_id` + `invoice_number` + `status`.
6. **Match the whole invoice or none of it.** Require a 1:1 correspondence between raw lines and
   stored lines on `(product, quantity, unit_price)`. If the correspondence is not exact and
   unique, **skip the invoice and record it** — never guess which line is which.
7. Stage an update only where the computed cost is readable, non-negative, and differs from the
   stored one.
8. Write the backup rows, then the updates, in one transaction per upload.

**Nothing else is written.** Not `products.cost`, not `sales`, not inventory, not customers.

### 5.4 The script does not exist yet — deliberately

This is a plan for approval. The backfill script is the execution tool and I have not written it,
so there is nothing that could be run by accident. Writing it is step E1 of the checklist, after
approval. The read-only SQL in `repair/` exists because you need it to *produce* the assessment this
approval depends on.

---

## 6. Missing, unreadable or unavailable historical costs

**Rule: the source files are the financial reference. Where they do not give a reliable historical
cost, nothing is invented — and specifically, no cost is ever reconstructed from today's catalogue.**

| Situation | Action | Why |
|---|---|---|
| Row has a readable, non-negative cost | Write it | This is the repair |
| Row has no cost, and the file has no cost column | **Leave the stored value** | The product cost is the honest fallback and is what the fixed importer would store for the same row |
| Row's cost is unreadable (`n/a`) or negative | **Leave the stored value**, count and report it | Matches `WhenTheRowCostIsUnreadable` in the A2 tests; a bad value must never cost us the line |
| Row's cost is `0` | Write `0` only if the column is genuinely present and zero; otherwise treat as missing | A real zero cost is data; an empty cell is not |
| Upload's `raw_rows` are gone | **Repair nothing. Report the upload as unrepairable** | There is no reliable source. Neither backfill nor re-import can help, and the catalogue cost is not an acceptable substitute |
| Invoice is ambiguous | **Skip the whole invoice, report it** | Guessing which line is which would corrupt correct rows |
| Product was created with cost 0 because the file never gave one | Leave at 0 | Already flagged at import as `products_no_cost`; inventing a cost would fabricate profit |

Every skipped row, invoice and upload is counted and listed in the dry-run report, and the counts
must be reviewed **before** the apply pass. A repair that silently fixes 95 % and says nothing about
the rest is not acceptable.

---

## 7. Backup and rollback

### 7.1 Three layers

1. **Database snapshot** before anything. A provider point-in-time backup or
   `pg_dump` of the organization's tables. This is the only protection against an unforeseen
   failure and is **mandatory** — the repair is not approved to start without a verified,
   restorable snapshot.
2. **Row-level backup table**, written by the script in the same transaction as the updates:

   ```sql
   create table if not exists sale_items_unit_cost_backup (
     sale_item_id   uuid primary key,
     org_id         uuid not null,
     old_unit_cost  numeric(12,3) not null,
     backed_up_at   timestamptz not null default now(),
     repair_batch   text not null
   );
   ```

   This is additive — a new table, no change to an existing one — and is what makes rollback cheap
   and exact.
3. **Dry run first.** The script's default mode writes nothing and produces the full report of what
   it would change. The apply pass runs only after that report is read and signed off.

### 7.2 Rollback

[`repair/04-rollback.sql`](repair/04-rollback.sql) restores every changed cost from the backup
table and then reports zero still differing. Run it inside an explicit transaction and check the
count before committing.

Rollback is complete because the repair writes exactly one column and records its previous value
for every row it touches. There is no second-order effect to unwind: no stored figure derives from
`unit_cost`, so reverting the column reverts the analytics with it.

### 7.3 Order of operations

Per organization, one upload at a time, in its own transaction. A failure mid-way leaves earlier
uploads repaired and later ones untouched — both states internally consistent, and the backup table
covers whatever was done.

---

## 8. Verification

### 8.1 Before (read-only)

| Script | Purpose |
|---|---|
| [`repair/00-phase-a-one-query.sql`](repair/00-phase-a-one-query.sql) | **Run, 18 Dec 2026.** Scope across all organizations, in one SELECT. Results in report 11 |
| [`repair/05-phase-a-followups.sql`](repair/05-phase-a-followups.sql) | The four questions Phase A raised but could not answer: the reverted run, the 4,125 customerless sales, the 350 zero-cost lines, and whether all 107,049 unprovenanced sales sit in demo orgs |
| [`repair/01-assess.sql`](repair/01-assess.sql) | Per-organization detail, if the one-query form is not enough |
| [`repair/02-reconcile-before.sql`](repair/02-reconcile-before.sql) | The financial baseline and the relationship counts that must survive unchanged |

Run `02` on a build that **includes the A1 branch**, so the baseline is already on the A1 contract
and the only thing A2 can move is cost.

### 8.2 After

[`repair/03-validate-after.sql`](repair/03-validate-after.sql) checks, in order:

- **A** — every relationship count identical to `02` (sales, lines, customer/employee/branch links,
  products, inventory, purchases);
- **B** — revenue, discounts and returns **unchanged**; if any moved, the repair did something it
  should not have, so stop and roll back;
- **C** — what actually changed, read from the backup table, with the COGS reduction;
- **D** — no negative costs, and no line newly zeroed;
- **E** — **no POS line appears in the backup table** (must be 0);
- **F** — the net sales, COGS and gross profit the dashboard will now show;
- **G** — no duplicate invoices.

### 8.3 The number to land on

For semifinal, with A1 and A2 both deployed and the backfill applied, the independently computed
figures are:

| | JOD |
|---|---|
| Net sales | **483,400.550** |
| COGS (net of returns) | 366,052.535 |
| **Gross profit before returns** | **118,667.158** |
| **Gross profit net of returns** | **117,348.015** |
| Margin | 24.28 % |

These come from the source files, not from IDRAK. **Query F must reproduce them.**

---

## 9. Acceptance criteria

### A1 — closed when

1. The A1 branch is merged and deployed.
2. No analytics query computes profit from the raw `line_total`, and none reads `si.discount` —
   enforced by `QueriesFollowTheContract`, which fails the build otherwise.
3. On a repaired organization, product and category revenue **sums to net sales** (they differed by
   the discount total before).
4. The 34 tests in `test_sales_money.py` pass in CI.
5. **No data change is required or performed.**

### A2 — closed when

1. The A2 branch is merged and deployed, so new imports are correct at the source.
2. `03-validate-after.sql` **A** shows every relationship count identical to the pre-repair baseline.
3. `03-validate-after.sql` **B** shows revenue, discounts and returns unchanged.
4. `03-validate-after.sql` **E** shows **zero** POS lines touched.
5. `03-validate-after.sql` **G** shows no duplicate invoices.
6. `03-validate-after.sql` **F** reproduces 118,667.158 / 117,348.015 for semifinal, and for any
   other repaired org matches that org's independently computed figure.
7. The dry-run report's skipped counts (unreadable costs, ambiguous invoices, uploads without rows)
   are **reviewed and accepted in writing**, not merely produced.
8. Every upload that could not be repaired is listed in the final report with its reason.
9. The backup table exists and `04-rollback.sql` has been **tested** on a non-production copy.

### Both

10. A dated note in `qa/` records the before and after figures per organization.
11. Tax, Money Leaks, A3 and the POS missing-cost gap remain untouched and still open.

---

## 10. Risks

| # | Risk | Likelihood | Impact | Mitigation |
|---|---|---|---|---|
| R1 | Someone undoes the **customers** upload while doing this | Low | **Severe** — every invoice permanently unlinked from its customer | The backfill never calls undo. If re-import is used for an exception, undo sales uploads only; §4.2 is the warning |
| R2 | Duplicate invoices from a partial undo + re-import | Low with backfill, **real with re-import** | Severe — inflated revenue with no constraint to catch it | Backfill inserts nothing. `02` and `03` query **G** bracket the duplicate count |
| R3 | A row is matched to the wrong line | Very low (0 ambiguous invoices measured) | Moderate — a correct cost replaced by another | Invoice-level all-or-nothing matching on (product, quantity, unit_price); refuse and report otherwise |
| R4 | An upload's `raw_rows` are gone | Unknown until `01` is run | That upload is unrepairable | Detected by `01` query 3; reported, never guessed |
| R5 | The script's cost rule drifts from the importer's | Low | Moderate — history repaired to a different rule than new imports | Reuse `data._materialize`, `data._money`, `data._num`; add a test asserting the script and the importer agree on the same rows |
| R6 | Mixed cost bases: old rows repaired, others not | **Certain** for unrepairable uploads | Moderate — two bases side by side, invisible in the UI | List them explicitly in the final report. A per-row provenance marker is a separate decision, not in this plan |
| R7 | Transaction too large on a big org | Medium | Low — a lock or a timeout | One transaction per upload, not per org; 3,854 updates is small |
| R8 | A1 deployed without A2 | Medium | Moderate — profit *drops* by the discount total and the gap looks worse (report 08 §5) | Deploy both together, or brief whoever reads the dashboard first |
| R9 | Repair run before the A2 code fix is deployed | Medium | Moderate — the next import re-introduces wrong costs | Checklist orders code first, data second |
| R10 | No verified snapshot before starting | Low | **Severe** | Mandatory gate in the checklist, with a restore test |

---

## 11. Execution checklist

**Nothing in this section has been done.** Each step needs its own go-ahead.

### Stage A — assess (read-only) — **DONE, 18 December 2026**

- [x] A1. Ran [`repair/00-phase-a-one-query.sql`](repair/00-phase-a-one-query.sql) in the Supabase
      SQL editor. Results in [`11-phase-a-assessment.md`](11-phase-a-assessment.md).
- [x] A2. Scope confirmed: **`semifinal` only** (§2.5). All 9 of its sales uploads retain their raw
      rows. One sales upload elsewhere has none (metric 26) and is **out of scope** — it maps no cost.
- [x] A3. **Zero ambiguous invoices across the entire database** (metric 80). Invoice-level matching
      is safe everywhere, not just in semifinal.
- [x] A4. Order decided: semifinal is the only organization to repair.

### Stage B — code first

- [ ] B1. Review and merge `fix/a1-discount-net-revenue`.
- [ ] B2. Review and merge `fix/a2-historical-unit-cost`.
- [ ] B3. Deploy both. **Neither has been run against a real PostgreSQL database** — this is the
      first real execution of the A1 SQL, so watch for query errors on the dashboard, products and
      branches pages.
- [ ] B4. Confirm the pages render and that figures move as report 08 §5 predicts.

### Stage C — baseline

- [ ] C1. Take a verified database snapshot. **Test that it restores.**
- [ ] C2. Run [`repair/02-reconcile-before.sql`](repair/02-reconcile-before.sql) per organization.
      Save the output; this is the comparison basis.

### Stage D — rehearse

- [ ] D1. Restore the snapshot into a scratch database.
- [ ] D2. Run the full repair there, end to end.
- [ ] D3. Run [`repair/03-validate-after.sql`](repair/03-validate-after.sql). Confirm criteria §9
      A2.2 – A2.6.
- [ ] D4. Run [`repair/04-rollback.sql`](repair/04-rollback.sql) and confirm the figures return to
      the C2 baseline exactly. **This is the step that proves rollback works.**

### Stage E — repair

- [ ] E1. Write the backfill script per §5.3, with the agreement test from R5. Review it.
- [ ] E2. Create the backup table (additive DDL, §7.1).
- [ ] E3. **Dry run** on the real database. Read the report: lines to change, lines skipped and why,
      uploads unrepairable.
- [ ] E4. **Approval gate** — sign off on the skipped counts before applying.
- [ ] E5. Apply, one upload at a time, in its own transaction.
- [ ] E6. Run `03-validate-after.sql`. If **B**, **E** or **G** is wrong, roll back immediately.
- [ ] E7. Clear the API cache (`db.cache_clear()` runs on import; a repair outside the app does not
      trigger it, so the dashboard's 180-second cache may hold stale figures briefly).

### Stage F — close

- [ ] F1. Confirm query **F** reproduces the independently computed figures.
- [ ] F2. Write the dated before/after note in `qa/` per organization (§9.10).
- [ ] F3. List every unrepairable upload and the decision taken on it (§9.8, R6).
- [ ] F4. Declare A1 and A2 closed against §9.
- [ ] F5. Keep the backup table for an agreed period before dropping it.

### Then, and only then

- [ ] Tax (`tax_mode` default silently discarding a populated tax column).
- [ ] A3 (product margin from the catalogue instead of realised cost).
- [ ] Money Leaks.
- [ ] POS missing-cost handling.

---

## 12. What this plan does not establish

1. ~~No database was queried.~~ **Settled 18 December 2026.** Phase A ran read-only against
   production; scope is measured, not estimated (§2.5).
2. **The A1 SQL has still never executed against PostgreSQL.** Stage B3 is its first real run.
3. **The backfill script is not written**, so its correctness is argued, not demonstrated.
4. **Rollback is designed, not tested.** Stage D4 is where it becomes a fact.
5. **Other organizations' data quality is unknown** — ambiguous invoices and missing `raw_rows` are
   possible and are exactly what Stage A looks for.
6. **A3 remains open**, so product margins will still use the catalogue cost after this repair.
   `products.cost` still has no history, which is the same root as A2 at the catalogue level.
