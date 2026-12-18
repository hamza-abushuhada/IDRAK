# 12 · Historical cost repair — dry run

**2026-12-19 · semifinal only · nothing has been written.**

The deployed A2 fix corrects imports from now on. It does not rewrite stored rows,
so semifinal's own history still carries the catalogue cost and its dashboard reads
116,489.046 instead of 118,667.158. This closes that gap.

## What is wrong with the stored rows, exactly

Every one of semifinal's 240 products was created by `02_products_stock.csv`, and the
sales files were imported before `12_purchases.csv`. So throughout the sales imports
`products.cost` held the catalogue seed value, unchanged — and the defective
`product_id()` returned it for every known product, discarding the cost each file row
carried.

That makes the damage exactly computable without guessing: **a stored `unit_cost`
equals its SKU's cost in `02_products_stock.csv`**, and the row needs repair precisely
where the sale file's own cost differs from it. (`12_purchases.csv` later rewrote
`products.cost` again, which is why the product margin was wrong — but it never
touched `sale_items`.)

## The repair set, computed from the source files

| | lines | |
|---|---|---|
| sale lines in the 8 sales files | 76,818 | |
| cost already equals the catalogue | 73,025 | no change |
| **cost differs** | **3,793** | **repair** |
| return lines in `11_returns.csv` | 950 | |
| cost already equals the catalogue | 889 | no change |
| **cost differs** | **61** | **repair** |
| **total rows to write** | **3,854** | 4.95% of 77,768 |

Checks that make the match safe, all measured, all clean:

- **0** SKUs in the sales files are absent from the catalogue
- **0** invoices repeat a SKU on two lines — so (upload, invoice, SKU) names one cost
- **0** return invoices repeat a SKU

## The arithmetic, end to end

```
COGS overstatement on completed lines     2,178.112
COGS overstatement on returned lines         28.916
```

| | now (live, verified) | after repair | target |
|---|---|---|---|
| net sales | 483,400.550 | **483,400.550** | 483,400.550 ✅ |
| gross profit before returns | 116,489.046 | 116,489.046 + 2,178.112 = **118,667.158** | 118,667.158 ✅ |
| gross profit net of returns | 115,198.819 | 115,198.819 + 2,178.112 − 28.916 = **117,348.015** | 117,348.015 ✅ |

**Net sales cannot move**: the repair writes `unit_cost` only, and no revenue
expression reads it. That is the first thing step 3 verifies — any movement means
something unintended was written, and is cause to roll back.

The "now" column is not a prediction: it is what idrak.online displayed after the
2026-12-19 deployment, over 2025-09-01 → 2026-12-16.

## How the scripts find the true cost

Not from the CSVs on anyone's laptop — from `upload_data.raw_rows`, the copy of the
original file IDRAK stored at upload time. Each upload's `mapping` says which column
is the cost, which is the SKU and which is the invoice number; the row is matched to
its stored sale line through `sales.upload_id` + `invoice_number` and
`products.sku`. A2's own rule decides the value: a readable, non-negative row cost
wins, and anything else leaves the stored value alone.

## Guards — the backfill is only safe if all of these are 0

`07-dry-run.sql` reports them as metrics 10–14:

| metric | why it blocks |
|---|---|
| `GUARD_cleaning_changes` | an accepted cleaning edit means raw rows ≠ what was imported |
| `GUARD_pos_sales` | a POS line's cost does not come from a file |
| `GUARD_ambiguous_sales` | one invoice number naming two sales in one upload |
| `GUARD_sku_two_costs` | one SKU carrying two different costs in one invoice |
| `GUARD_items_unmatched` | a stored line with no file row behind it |

Expected 0 for all five, from the source files. If any is non-zero, **stop**: the
match is not safe and the plan in `10-historical-repair-plan.md` must be revisited.

## Files

| file | writes? | what it does |
|---|---|---|
| `repair/07-dry-run.sql` | **no** | guards, repair-set size, current and projected totals |
| `repair/08-backfill.sql` | yes | step 1 backup, step 2 the update, step 3 re-verify |
| `repair/09-rollback-backfill.sql` | yes | restores every previous value exactly |

All four statements were parsed with `pglast` (libpg_query — PostgreSQL's own
grammar). **None has been executed.**

## Why the rollback is exact

Step 1 records `item_id, old_cost, new_cost` for every row that will change, and
step 2 reads *only that table* — it cannot write a value that was not recorded first.
So the rollback is a straight restore, not a recomputation. And because no stored
number is derived from `unit_cost` (the analytics compute profit at read time),
putting the column back puts every report back with it.

## Scope

`sale_items.unit_cost`, on 3,854 rows, inside semifinal. No sale is deleted, no file
re-imported, no customer, product, inventory, branch or supplier row touched, and no
other organization is in scope — every statement is filtered through the `scope` CTE.
Record identifiers, relationships and audit history are untouched.

## Not in this repair

A2 forward behaviour is already live and is not changed here. BUG-02 (tax), BUG-03,
BUG-UNDO-001/002/003 and the POS missing-cost gap stay open, as agreed.
