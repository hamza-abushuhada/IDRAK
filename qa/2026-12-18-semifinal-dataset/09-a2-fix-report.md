# 09 — A2 fix: a sale line records what the goods cost on that sale

Branch: **`fix/a2-historical-unit-cost`**, cut from `fix/a1-discount-net-revenue` so the two
combine. Committed locally — **not pushed, not merged, not deployed.**
Scope: **A2 only.** The tax default and Money Leaks are untouched.

No production, semifinal or central database was touched. No file re-imported, no migration, no
database write. Verification is local tests plus independent `Decimal` arithmetic over the
synthetic CSVs.

---

## 1. The defect

`api/app/routers/data.py`, in the `product_id()` resolver:

```python
async def product_id(name, price, cost=None, barcode=None, sku=None, category=None):
    existing = find_product(name, barcode)
    if existing:
        ...
        return pid_e, existing["cost"]      # ← the `cost` argument is discarded
```

For a product the organization already knows — every one of the 240 here, created by
`02_products_stock.csv` — the cost read from the sales row was parsed, passed in, and thrown
away. The caller then wrote the product master's **current** cost into `sale_items.unit_cost`.

The asymmetry is the giveaway: for a **new** product the same function already used the row's
cost. Only a known product had its history overwritten.

### What it cost

| | JOD |
|---|---|
| Cost of goods sold, historical (correct) | 370,012.030 |
| Cost of goods sold, at catalogue cost (stored) | 372,190.142 |
| **Profit understated** | **2,178.112** |

Confined to the **19 SKUs whose cost moved** during the period; products with one cost contribute
exactly 0.000. Returns carry the same error in the opposite direction (3,959.495 historical vs
3,988.411 catalogue).

### Why it also made the numbers unstable

`sale_items.unit_cost` is frozen when the row is written, and the purchases import rewrites
`products.cost` on every piece-price change (`data.py:1343`). So the stored cost depended on
**when** the sales file happened to be imported relative to the purchases file. The same dataset,
imported in two valid orders, produced two different profits. That is now impossible for any row
whose file carries a cost.

---

## 2. Cost flow in every source

| Source | Where the line's cost comes from | Correct before this change? |
|---|---|---|
| **File import — sales** (`data.py:1215`) | `row_cost(r)` → the `cost` column, or derived from a `profit` column | ❌ **discarded for known products** |
| **File import — returns** (`data.py:1199`) | `abs(row_cost(r))` | ❌ same |
| **File import — purchases** (`data.py:1348`) | resolver's cost discarded (`pid, _ =`); the line uses `line_total / quantity` | ✅ unaffected |
| **File import — products** (`data.py:1460`) | resolver's cost discarded | ✅ unaffected |
| **POS — Loyverse** (`loyverse.py:139`) | `_d(li.get('cost'))` → `SaleLine.unit_cost` | ✅ already right |
| **POS — Demo / Lab** | `SaleLine.unit_cost` from the event | ✅ already right |
| **POS pipeline** (`pipeline.py:305`) | writes `line.unit_cost` straight through; the catalogue is used only when creating a product | ✅ already right |

**Only the file importer was wrong**, and only on its two sales paths. That is what makes this a
contained change.

### A known gap in POS, deliberately left alone

`SaleLine.unit_cost` defaults to `Decimal("0")`. A POS event that sends no cost books the whole
line as profit, with no fallback to the product's cost. Fixing that means changing POS behaviour
and POS profit figures, which is outside A2 and carries the same risk you flagged on A1. It is
pinned by a test that documents it rather than fixing it
(`test_a_source_that_sends_no_cost_still_records_zero`).

---

## 3. The cost contract

> **`sale_items.unit_cost` is what the goods cost on that sale.**
>
> 1. The cost on that row — the `cost` column, or worked out from a `profit` column — when it is
>    readable and not negative.
> 2. Otherwise the product's recorded cost. Unchanged from today.
> 3. A new product the file introduces keeps the existing rules: its row's cost, else that
>    product's cost on its other rows in the same file (median), else created at 0 and counted.
>
> `products.cost` stays the catalogue cost. A sales file reports history; it does not restate the
> product. An unreadable cost never costs us the sale.

---

## 4. The change

**One file, one branch, +10/−1 lines.** `api/app/routers/data.py`:

```python
            if existing:
                ...
                # The cost written on this row is what these goods cost on THIS sale.
                # The product's own cost is today's cost, and handing that back re-values
                # the whole history every time a purchase file moves it — so the row
                # wins, and the product is only the fallback.
                own = _money(cost) if cost is not None else None
                if own is None or own < 0:
                    if cost is not None:
                        stats["cost_unreadable"] = stats.get("cost_unreadable", 0) + 1
                    return pid_e, existing["cost"]
                return pid_e, own
```

`_money()` already parses and quantizes to three decimal places, so the stored cost is in fils
like every other money value. A row whose cost is unreadable or negative falls back and is
counted; `stats` flows into the import result, so `cost_unreadable` surfaces in the summary
instead of disappearing.

**Not touched:** the catalogue (`products.cost`), the purchases import, the POS pipeline, the
new-product paths, the skip rules, and every stored row.

---

## 5. Tests

New file `api/app/routers/test_sales_cost.py` — **22 tests**, run with
`python -m unittest app.routers.test_sales_cost` from `api/`. They drive the real importer
(`data.apply_run`) against a fake connection seeded with a product catalogue, so the rows under
test are the rows the code actually writes.

| Group | What it proves |
|---|---|
| `RowCostWins` | catalogue says 4.545, the row says 4.058 → the line records **4.058**; the catalogue is not updated by a sales file |
| `CostChangesOverTime` | the same product sold at 4.058 and at 4.545 keeps **both**; COGS 8.603 not 9.090; profit 3.669 not 3.182 |
| `WhenTheRowHasNoCost` | falls back to the product's cost, sale kept — unchanged behaviour, pinned |
| `WhenTheRowCostIsUnreadable` | `n/a` and `-3.000` both fall back; **both sales kept**, nothing skipped |
| `NewProducts` | a new product still takes its row's cost; one with no cost anywhere is created at 0, counted, and its line books 0 |
| `Returns` | a return carries the cost on its own row; net COGS after the return is right |
| `ImportOrderNoLongerChangesTheNumbers` | the same rows imported against catalogue costs of 4.058, 4.545, 9.999 and 0.000 store **identical** line costs — the ordering bug cannot recur |
| `PosKeepsItsOwnCost` | the pipeline still writes the event's cost; a POS line carries its cost through the model; the no-cost gap is documented |
| `ResolverFollowsTheRule` | **AST guard**: the known-product branch must have more than one exit and at least one that returns a cost taken from the row |

Ten of these failed against the unfixed code and name the defect when they do.

**Full suite: `Ran 361 tests … OK`** — the 34 A1 tests included, so nothing in A1 regressed.

---

## 6. Before and after, in dinars

Independent `Decimal` computation over the dataset (24,000 invoices, 76,818 lines,
1 Sep 2025 – 16 Dec 2026). "Gap" is against the figure computed from the files themselves.

| State | GP before returns | GP net of returns | Gap | Margin |
|---|---|---|---|---|
| Today, neither fix | 118,199.786 | 116,909.559 | −438.456 | 24.18 % |
| A1 only | 116,489.046 | 115,198.819 | −2,149.196 | 23.83 % |
| **A1 + A2 (this branch)** | **118,667.158** | **117,348.015** | **0.000** | **24.28 %** |
| Truth | 118,667.158 | 117,348.015 | 0.000 | 24.28 % |

**The two fixes together land exactly on the independently computed figure, to the fils.** That is
the strongest evidence available that the diagnosis in report 07 was complete: two defects, both
now addressed, nothing left over.

It also confirms why A1 alone looked worse — it widened the gap to −2,149.196 by removing the
error that was masking this one.

---

## 7. Effect on existing data — read this

**This fix repairs nothing already stored.** `sale_items.unit_cost` is written at import time, so
every row already in semifinal keeps the catalogue cost it was given. The dashboard there will
still read 116,489 / 115,199 after A1+A2 are deployed, not 118,667 / 117,348.

| | Effect |
|---|---|
| **Existing rows** | Unchanged. No migration, no backfill |
| **To repair history** | Re-import the sales files. **Not done here** — re-importing is forbidden in this task, and doing it in a live org needs its own plan (an undo of the previous run, or a fresh org) |
| **New imports** | Correct from the first file |
| **Files with no cost column** | No change at all — the fallback is today's behaviour |
| **POS organizations** | No change. The pipeline never used the resolver's cost |
| **Purchases and product imports** | No change. Both discard the resolver's cost already |
| **Reversibility** | Revert the branch. Nothing persisted, nothing migrated |
| **Performance** | None. One parse and one comparison per line, replacing a dictionary read |

### A consequence worth deciding on separately

After this change, an organization's figures depend on whether its *historical* files carried a
cost column. Rows imported before the fix and rows imported after it will sit side by side with
different cost bases, and nothing in the UI says which is which. Repairing history by re-import is
the clean answer; a per-row provenance marker would be the honest alternative. **Neither is in
this branch.**

---

## 8. What is not done

1. **Not run against Postgres.** No local database; production is forbidden. This change is pure
   Python with no SQL, so the risk is lower than A1's — but the import path has not been executed
   against a real database on this branch.
2. **Not verified in the UI**, and it cannot be without a re-import.
3. **Existing rows not repaired** — see above. This is the main limitation.
4. **The POS no-cost gap** is documented, not fixed.
5. **`products.cost` is still overwritten by the purchases import** (`data.py:1343`). Harmless for
   sale lines now, but the catalogue still has no cost history, so `workspace.py:69`'s product
   margin is still the catalogue margin. That is A3 in report 07 and is **not** in this branch.
6. **Tax and Money Leaks untouched.**
7. **Not pushed, not merged, not deployed.**

## 9. Suggested review path

1. Read the ten lines in `data.py` — the whole change.
2. Read `ImportOrderNoLongerChangesTheNumbers` — it is the test that proves the instability is
   gone, not just the arithmetic.
3. Read `WhenTheRowCostIsUnreadable` — the fallback is where a careless version of this fix would
   start dropping sales.
4. Decide how to repair history: re-import into a fresh organization, or undo and re-run the
   existing uploads.
5. Then A3 (product margin), the tax default, and Money Leaks remain, in that order of cheapness.
