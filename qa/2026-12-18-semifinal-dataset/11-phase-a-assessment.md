# 11 — Phase A assessment (complete)

**Phase A ran against the production database on 18 December 2026**, read-only, one SELECT, executed
by the project owner in the Supabase SQL editor. Raw output:
`Supabase Snippet Untitled query.csv`, 43 metrics.

Nothing was written. No UPDATE, INSERT, DELETE, DDL, migration, backfill, re-import, merge or
deploy. A3, the POS missing-cost gap, tax and Money Leaks remain untouched.

> **Headline: A2's historical damage is confined to `semifinal`, the synthetic QA organization.**
> No real merchant data needs the A2 repair. That one result reframes everything below.

---

## 1. Scope, measured

| | Measured |
|---|---|
| Organizations in the database | **14** |
| With file-imported sales | **4** |
| With POS sales | **1** |
| With both | **1** |

The sales table partitions exactly, with nothing unaccounted for:

| Provenance | Sales | Sale items |
|---|---|---|
| File imports (`upload_id` set) | 35,036 | 87,920 |
| POS (`pos_connection_id` set) | 43 | — |
| Neither | **107,049** | — |
| **Total** | **142,128** | 372,827 |

35,036 + 43 + 107,049 = 142,128. **The partition balances to the row**, so no sale falls outside
these three categories and none is double-counted.

### 1.1 The cost-mapping set — the number that matters

| Metric | Value |
|---|---|
| 27 — sales uploads whose mapping carries `cost` or `profit` | **9** |
| 40 — file lines belonging to those uploads | **77,768** |

`semifinal` has **exactly 9** sales uploads (03–11, confirmed in the Data hub). And **77,768** is
precisely the sale-item line count I computed independently from its source files, before any of this.

Two independent counts agreeing exactly places the entire cost-mapping set inside `semifinal`.

**Therefore condition 2 of the A2 affected set fails for every other organization.** The other three
file-import organizations never supplied a historical cost, so their remaining 10,152 lines
legitimately hold the product's cost and **must not be touched by any repair**.

---

## 2. Catalogue-cost equality is not evidence of A2 damage

This is the most important analytical point in Phase A, and it cuts against reading the numbers the
obvious way.

| Metric | Value |
|---|---|
| 41 — file lines where `unit_cost` = current `products.cost` | 86,540 |
| 42 — file lines where `unit_cost` ≠ current `products.cost` | 1,380 |
| 45 — catalogue cost overwrites recorded by live runs | 1,176 |

86,540 + 1,380 = 87,920 = every file line, so no line has a null catalogue cost.

**Neither number identifies the affected rows.** A line is A2-wrong when the row's cost differed
from the catalogue **at import time** — and that row cost was never stored. Every wrong line was
written *with* the catalogue cost of that moment, so it reads as "equal" today unless the catalogue
has since moved for that product.

So metric 42 measures something else entirely: **products whose cost changed after their sales were
imported.** In `semifinal` that is the `12_purchases.csv` import rewriting costs after files 03–11
had already landed. It overlaps the affected set by coincidence and matches it nowhere.

Read plainly:

- **86,540 "equal" does not mean 86,540 correct.** It includes every wrong line whose product's cost
  never moved again.
- **1,380 "differ" does not mean 1,380 wrong.** A line that differs may be perfectly correct — it
  differs because the catalogue moved, which is exactly what a catalogue is supposed to do.

**The 3,854-line prediction is therefore unverifiable by SQL, by construction.** It came from
comparing each row's own cost against the master cost in the source files, and only re-parsing
`upload_data.raw_rows` can reproduce that. The backfill's dry run (plan §11, step E3) is the
measurement; no query is.

I am recording this as a limit on the method, not as a doubt about the figure. The 3,854 arithmetic
is reproducible from the files today. What Phase A cannot do is confirm the *stored* rows match it.

---

## 3. Every finding, classified

### Expected behaviour — no action

| # | Finding | Why it is expected |
|---|---|---|
| 1 | **107,049 sales with neither `upload_id` nor `pos_connection_id`** (75 % of the table) | **The demo seeder.** Only two code paths write `sales` — the importer (`data.py:1298`, always sets `upload_id`) and the POS pipeline (`pipeline.py:293`, always sets `pos_connection_id`). Neither can produce such a row. The third writer is outside the app: `seed/seed.py:473` copies into `sales` with a column list containing **neither** marker, building the `al-nashama` demo store (`seed.py:555`, `is_demo`) that `/me/join_demo` attaches trial users to, plus more at `seed.py:651`. These rows never passed through `product_id()`, so they never had the A2 defect, and they are excluded from any repair by the same `upload_id is not null` filter that excludes POS. **One residual check in §5.** |
| 2 | **8 duplicate `(upload, invoice, status)` groups**, 8 extra rows | **My own metric was too coarse — this is not duplicate importing.** The importer groups rows into invoices by **`(invoice_number, date[:10], branch)`** (`data.py:1141`), so the same number on another day or at another branch is deliberately a separate sale. Metric 60 omitted date and branch. Metric 62 confirms **0** invoice numbers repeated across uploads in one org, which is what a genuine double import would look like. **Confirm with the §5 follow-up before closing.** |
| 3 | **1 organization with both file imports and POS** | Supported by design, and already handled: the backfill scopes by `upload_id`, which excludes POS rows structurally. It does mean validation query **E** ("zero POS lines in the backup table") is a live check rather than a formality. |
| 4 | **4 of 16 sales uploads not live** (12 imported and not reverted) | Uploads may sit cleaned-but-not-imported. Normal. |
| 5 | **0 orphaned `sale_items`** (metric 75) | No product deletion has damaged any line anywhere in the database. Good news, measured. |
| 6 | **20 sales with no branch, 24 with no employee** | 0.014 % of sales. Files without those columns. |
| 7 | **1 import batch, 0 imported** (metrics 20–21) | The batch feature is barely used. Not a defect. |

### Confirmed — already registered, now measured

| # | Finding | Status |
|---|---|---|
| 8 | **No unique constraint prevents duplicate invoices** | **BUG-UNDO-002, confirmed — and Phase A corrected my proposed fix.** My first suggestion, a unique index on `(org_id, upload_id, invoice_number, status)`, **would have failed on the existing data**: metric 60's 8 groups already violate it. The constraint must match the importer's own grouping key, including date and branch. `04-bugs-and-issues.md` is updated with the corrected index. **This is exactly why the plan gated the constraint behind Phase A.** |
| 9 | **1 cleaning run has been reverted** (metric 29) | An undo **has** been used in this database. If that run was a customers upload, BUG-UNDO-001 has already fired and some invoices are permanently unlinked. **Needs the §5 follow-up to settle.** |

### Needs investigation — four questions, one query

| # | Finding | Question |
|---|---|---|
| 10 | **4,125 file sales with no customer** (metric 73) | `semifinal` contributes **0** — all 24,950 of its invoices are linked, verified in the UI (1,250 of 1,250 customers segmented with real spend). So all 4,125 are in the other three organizations. Benign if those files had no customer column; **BUG-UNDO-001 damage if they did**. Finding 9 makes this worth settling rather than assuming. |
| 11 | **350 file lines with `unit_cost` = 0** (metric 43) | Not `semifinal` — zero of its rows lacked a cost. So 350 lines in another organization book their full price as profit. Likely the documented `products_no_cost` path (a product created with no cost anywhere), which is *expected* importer behaviour, but it silently overstates that merchant's profit. **Worth quantifying, not fixing here.** |
| 12 | **1 sales upload with no `raw_rows`** (metric 26) | All 9 of `semifinal`'s uploads retain theirs, so this one is elsewhere and **maps no cost**, making it irrelevant to A2. But an upload that exists while its `upload_data` row does not is itself odd — `raw_rows` are written at upload time and destroyed only with the upload. Low priority, worth understanding. |
| 13 | **Are all 107,049 unprovenanced sales in demo orgs?** | The seeder explains them, but "explains" is not "accounts for". If even one sits in a real organization, its provenance is unexplained and classification 1 does not hold for it. |

[`repair/05-phase-a-followups.sql`](repair/05-phase-a-followups.sql) answers all four in one
read-only SELECT.

---

## 4. Measured against the estimates

| Question | Report 10 estimate | Measured | Verdict |
|---|---|---|---|
| Affected organizations | unknown | **1 (`semifinal`)** | **far narrower than feared** |
| Sales uploads in semifinal | 9 | 9 | ✅ |
| Sales files carry a cost column | assumed | **9 uploads, 77,768 lines** | ✅ exact |
| Sale item lines in scope | 77,768 from the files | **77,768** (metric 40) | ✅ **to the row** |
| Lines needing repair | 3,854 | **not measurable by SQL** (§2) | method limit, not a miss |
| Lines with no cost in the file | 0 | semifinal 0; 350 elsewhere, out of scope | ✅ |
| Ambiguous invoices | 0 | **0 across all 14 organizations** (metric 80) | ✅ **stronger than claimed** |
| Duplicate invoices | none expected | 8 groups, explained by the grouping key | ⚠️ estimate was right, my metric was wrong |
| Missing customer relationships | none expected | 0 in semifinal; **4,125 elsewhere, unexplained** | ⚠️ needs §5 |
| Uploads without raw rows | unknown | **1, out of scope** | ✅ |
| Raw rows retained | expected | **15 of 16** | ✅ |

**No estimate was contradicted. Two were improved on:** the ambiguity result holds database-wide
rather than for one organization, and the scope is one synthetic org rather than an unknown number
of real ones. **One of my own instruments was wrong** — metric 60's duplicate test omitted date and
branch and produced a false signal, which then corrected the BUG-UNDO-002 fix. That is the
assessment working as intended.

---

## 5. Can A3 and the remaining financial fixes proceed while the repair waits?

**Yes — and Phase A makes that the right order rather than merely an acceptable one.**

The reasoning rests on one measured fact: **the only data needing historical repair is a synthetic
test organization.** There is no merchant seeing wrong profit from A2, so the repair is housekeeping
on QA data. Meanwhile every remaining fix is read-side or forward-only:

| Fix | Nature | Needs historical repair first? |
|---|---|---|
| **A1** (discount) | Read-side. Stored data was always correct | **No — never did.** Deploying closes it for all 14 organizations at once |
| **A2** (cost) | Code fix is forward-only; new imports correct from the first file | **No.** Repair only backdates the benefit |
| **A3** (product margin from catalogue) | Read-side — a query reading `products.cost` instead of realised cost | **No** |
| **Tax** (`tax_mode='none'` discarding a populated column) | A warning plus a forward-only import change | **No** |
| **Money Leaks** (the ~1,000,000 JOD figure) | Read-side — a formula with no opening balance and a circular annualisation | **No** |

None of them reads `sale_items.unit_cost` in a way the repair would change the *correctness* of.
They change how stored data is interpreted; the repair changes what is stored. They are independent.

**Three conditions on proceeding:**

1. **Deploy A1 and A2 together.** A1 alone drops reported profit by the discount total and widens
   the visible gap (report 08 §5), because the two defects were cancelling. Shipping A1 by itself
   would look like a regression to anyone watching the dashboard.
2. **Hide the Money Leaks "missing stock" indicator before anything else.** It is the one finding
   that actively misleads a real merchant — it accuses them of losing 1,001,944 JOD a year against
   483,401 JOD of lifetime sales. Unlike the others it is not a wrong number, it is a wrong
   accusation, and it is the top of the Reports page.
3. **Run the §5 follow-up query first.** Not because A3 depends on it, but because finding 9 (an undo
   has been used) plus finding 10 (4,125 customerless sales) together raise a real possibility that
   BUG-UNDO-001 has already damaged a live organization. If it has, that is more urgent than any
   calculation fix, and it is one query away from being known.

**And one thing to accept going in:** A2's repair will only ever reach the file-imported minority. Of
142,128 sales, 107,049 are seeded demo rows with no upload to repair from and 43 are POS. That is
fine — those rows never had the defect — but it means "A2 closed" will always mean *correct going
forward, and repaired where repairable*, never *every stored row re-derived*. The acceptance criteria
in plan §9 should be read with that in mind.

**Recommended order:** Money Leaks indicator hidden → follow-up query → merge and deploy A1 + A2
together → A3 → tax → the repair, whenever it suits.

---

## 6. What this assessment does not establish

1. **The 3,854 figure is still unverified against stored rows**, and cannot be verified by query
   (§2). The dry run is the measurement.
2. **Findings 10–13 are unresolved.** One query settles them.
3. **No per-organization breakdown was taken.** Scope rests on two aggregates agreeing exactly
   (metric 27 = 9 uploads, metric 40 = 77,768 lines) rather than on a direct per-org listing. The
   agreement is strong but it is inference.
4. **The A1 SQL has still never run against PostgreSQL.** Phase A exercised my assessment query, not
   the application's changed queries.
5. **Nothing was tested on a restored copy.** Plan stages C and D are untouched.
