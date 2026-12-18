# 08 — A1 fix: the discount comes off revenue exactly once

Branch: **`fix/a1-discount-net-revenue`** — committed locally, **not pushed, not merged, not deployed**.
Scope: **A1 only.** A2 (historical cost), the tax default and Money Leaks are untouched.

Nothing was run against production, semifinal or central. No file re-imported, no migration, no
database write. All verification is local tests plus independent `Decimal` arithmetic over the
synthetic CSVs.

---

## 1. Why the obvious fix was wrong

The plan in report 07 was to add `- si.discount` to the eight profit sums. **That would have
corrupted POS revenue.** Your catch was right, and the audit found the problem is worse than two
conventions — there are three.

### What each writer actually stores

| | `si.line_total` | `si.discount` | `s.subtotal` | `s.discount` |
|---|---|---|---|---|
| **File import, % discount** (`data.py:1215`) | **gross** = qty × price | that line's own discount | Σ gross lines | Σ line discounts |
| **File import, amount discount** (`data.py:1254`) | **gross** | **the INVOICE discount, repeated on every line** | Σ gross lines | the invoice discount, once |
| **POS sync** (`pipeline.py:306` → `model.py` `SaleLine.line_total()`) | **net** = qty × price − discount | that line's discount, **already removed** | Σ **net** lines | any *further* invoice discount |

The amount-discount case is the landmine. A three-line invoice with one 1.500 JOD discount stores
`si.discount = 1.500` on **all three lines**. Subtracting that column would have taken **4.500**
instead of 1.500 — and on a POS sale it would have taken the discount a second time, after
`line_total` had already had it removed. Loyverse makes this explicit in its own adapter:

> `discount = line total_discount; receipt-level discounts are already inside the line discounts,
> so the sale-level discount stays 0 (never counted twice)` — `pos/loyverse.py:20`

**Conclusion: `sale_items.discount` has no single meaning across sources and must never be summed
or subtracted in analytics.** The fix does not touch it.

### Refunds and voids

| Case | Behaviour | Verified |
|---|---|---|
| File return (negative line) | becomes its own `status='returned'` document; `discount = 0`, so both conventions agree | ✅ test |
| POS full refund | separate `returned` document carrying the same lines; nets to exactly 0.000 | ✅ test |
| POS partial refund | separate `returned` document with only the refunded lines, valued on its own line discounts | ✅ test |
| Void | `SIGN = 0` drops it from every total; the contract is not involved | ✅ test |
| Legacy Lab whole-order refund | `LAB_FLIP` — counts once in gross and once in refunds, net zero | unchanged |

---

## 2. The contract

Added to `api/app/services/salesnet.py`, where the net-of-returns rules already live.

> **Net revenue of a sale, before tax = `sales.subtotal − sales.discount`.**
> This identity holds in every source and every tax mode. A line's revenue is an *allocation* of
> it, proportional to that line's stored `line_total`, so the discount comes off exactly once
> however many lines the sale has and whichever writer produced them.

```python
NET_SALE    = "(s.subtotal - s.discount)"
SALE_COGS   = "(select coalesce(sum(si.unit_cost*si.quantity),0) from sale_items si where si.sale_id=s.id)"
SALE_PROFIT = f"({NET_SALE} - {SALE_COGS})"

def line_gross(org="$1"):                      # join as `lg` on lg.sale_id
    return f"(select si2.sale_id, sum(si2.line_total) g from sale_items si2 where si2.org_id={org} group by 1)"

NET_LINE    = f"(si.line_total * {NET_SALE} / nullif(lg.g,0))"
LINE_PROFIT = f"({NET_LINE} - si.unit_cost*si.quantity)"
```

**On a POS sale the allocation is a no-op.** Line discounts are already inside `line_total` and
`s.discount` is 0, so the ratio is exactly 1 and every POS figure is unchanged to the fils. That
is the property that makes this safe to apply to all sources at once, and it has its own test.

### Why proportional allocation, and what it costs

For file imports the alternative was to use each line's own percentage. Measured on the full
dataset:

| | Per-line discount | Pro-rata allocation |
|---|---|---|
| Total net revenue | 488,679.188 | **488,679.188** (identical) |
| Invoices where the rate varies between lines of one invoice | **0 of 2,222** | — |
| SKUs whose net revenue differs at all | — | 173 of 236, **all by rounding** |
| Largest difference on any SKU | — | **0.029 JOD** |
| Sum of all absolute differences | — | **0.565 JOD** |

Pro-rata is exact at every total and differs from per-line only by sub-fils rounding, while being
the only method that is safe for all three conventions. It is also the standard accounting
treatment for an invoice-level discount.

### Precision

A test found that rounding each allocated share to 3 dp and then adding **drifts** — 100.000 over
seven lines comes back as 93.002 instead of 93.000. So the Python reference returns the exact
ratio and only the aggregate is rounded, which is what the SQL already does (`sum()` adds exact
numerics; the report rounds once). `line_net_revenue(..., places=3)` is available for showing a
single line. All money that reaches a report carries three decimal places.

---

## 3. What changed in the code

Three files, 120 insertions, 12 deletions. No migration, no schema change, no stored value altered.

### `api/app/services/salesnet.py` — new, +101 lines
The contract: the comment block above, the five SQL fragments, and the two Python reference
functions used by the tests.

### `api/app/services/insights.py` — 6 sites

| Line | Surface | Change |
|---|---|---|
| 101 | Dashboard — gross profit | `sum(line_total − cost)` → `sum(subtotal − discount)` − `sum(cost)` |
| 102 | Dashboard — profit net of returns, margin | same, signed |
| 117 | Dashboard — daily sales/profit trend | → `SALE_PROFIT` |
| 122 | Dashboard — top 10 products | → `NET_LINE` / `LINE_PROFIT` + `lg` join |
| 127 | Dashboard — profit by category | → `NET_LINE` / `LINE_PROFIT` + `lg` join |
| 139 | Dashboard — profit by channel | → `SALE_PROFIT` |

Sites 101, 102, 117 and 139 walk `sales s`, so they use the sale-level identity directly and need
**no allocation at all** — the simplest possible correct form.

### `api/app/routers/workspace.py` — 2 sites

| Line | Surface | Change |
|---|---|---|
| 62 | Products & stock — `rev30`, `gp30` | → `NET_LINE` / `LINE_PROFIT` + `lg` join |
| 199 | Branches — margin per branch | → `LINE_PROFIT` / `NET_LINE` + `lg` join; `ctx.org_id` passed as `$3` so the allocation scan stays inside one organization (this query is keyed on `branch_id`, not org) |

### Not touched
`workspace.py:69` (product catalogue margin — that is A2/A3), the tax branches, Money Leaks,
`services/pos/pipeline.py`, `routers/data.py`, and every stored row.

---

## 4. Tests

New file `api/app/services/test_sales_money.py` — **34 tests**, run with
`python -m unittest app.services.test_sales_money` from `api/`.

They drive the **real** writers: `data.apply_run` against a fake connection for file imports, and
`pos.model.Sale` / `SaleLine` for POS — so the conventions under test are the ones the code
actually produces, not hand-written fixtures.

| Group | What it proves |
|---|---|
| `FilePercentDiscount` | gross storage; discount on the sale once; contract gives 9.000 not 10.000; profit 2.500 not 3.500 |
| `FileAmountDiscount` | `si.discount` = 1.500 on each of 3 lines, summing to 4.500 ≠ the sale's 1.500; **the naive fix would have returned 10.500 instead of 13.500** |
| `PosLineDiscount` | net storage; the contract changes nothing for POS; the naive fix would have taken the discount twice (8.000 instead of 9.000); the same basket yields the same profit from both sources |
| `PosInvoiceDiscountOnTop` | an extra invoice discount is split by line value and comes off once |
| `RefundsAndVoids` | file return, POS full refund (nets to 0.000), POS partial refund, void |
| `Contract` | allocation sums back to the header for 1, 2, 3, 5, 7, 11 and 23 lines; per-line rounding drifts; no divide-by-zero; 3 dp on reported money |
| `QueriesFollowTheContract` | **no analytics file may reintroduce `line_total − si.unit_cost` or read `si.discount`**, and the allocation denominator must be org-scoped |
| `AffectedQueriesRender` | captures the SQL each changed endpoint builds and checks it is balanced and that `NET_LINE` always has its `lg` join |

The guard test was written **before** the change and failed against the old code, naming the
offending file. It passes now and will fail again if anyone writes a profit sum the old way.

**Full suite: `Ran 339 tests … OK`** — nothing else regressed.

---

## 5. Before and after, in dinars

Computed independently from the CSVs (`beforeafter.py` logic; the dataset is 24,000 invoices,
76,818 lines, 1 Sep 2025 – 16 Dec 2026).

| Figure | Before the fix | **After A1** | Truth |
|---|---|---|---|
| Net sales | 483,400.550 | **483,400.550** | 483,400.550 |
| Discounts | 1,710.740 | **1,710.740** | 1,710.740 |
| Gross profit, before returns | 118,199.786 | **116,489.046** | 118,667.158 |
| Gross profit, net of returns | 116,909.559 | **115,198.819** | 117,348.015 |
| Margin (net) | 24.18 % | **23.83 %** | 24.28 % |
| Product & category revenue (summed) | 485,111.290 | **483,400.550** | 483,400.550 |

### Read this before you look at the dashboard

**Gross profit will drop by 1,710.740 JOD, and the gap against the truth gets bigger, not
smaller — from −467.372 to −2,178.112.**

That is correct and expected. The two defects were cancelling: A1 was inflating profit by the
discount total (+1,710.740) while A2 deflates it by the stale-cost error (−2,178.112). Removing
one leaves the other exposed at full size. **The fix did not break anything; it stopped one error
from hiding another.** The remaining −2,178.112 is now exactly A2, which this branch deliberately
does not touch.

### One cross-page inconsistency closed as a side effect

Product and category revenue was being summed from gross line totals, so it added up to
**485,111.290** against a dashboard net sales of **483,400.550** — a 1,710.740 JOD discrepancy
between two pages. After the fix both are **483,400.550**. Products and categories now reconcile
to the dashboard exactly.

---

## 6. Effect on existing data

| | Effect |
|---|---|
| **Stored rows** | None. No migration, no backfill, no re-import. The change is read-side only |
| **File-imported orgs with discounts** | Profit figures drop by their discount total; product and category revenue becomes net. Correct, and visible |
| **File-imported orgs with no discounts** | No change at all — `s.discount` is 0, ratio is 1 |
| **POS orgs (Loyverse / Lab / Demo)** | **No change.** `s.discount` is 0 and `line_total` is already net, so the ratio is 1 by construction. Covered by `test_the_contract_changes_nothing_for_pos` |
| **Reversibility** | Revert the branch. Nothing persisted |
| **Performance** | Four queries gain one aggregate over `sale_items` scoped to the org. The dashboard is cached 180 s, the products list 0 s. **Not measured against a real database** |

---

## 7. What is not done

1. **Not run against Postgres.** There is no local database and connecting to production is
   forbidden. The SQL is checked for balance, join integrity and absence of the old expressions,
   but **a syntax or planner error could still surface on first real execution.** This is the main
   residual risk and should be the first thing checked in a scratch organization.
2. **Not verified in the UI.** The predicted figures above should be confirmed on a test org.
3. **Performance not measured.** The `lg` aggregate's cost on 76,818 lines is unknown in practice.
4. **A2 is still live** — product margins still use catalogue cost, and the dashboard is still
   −2,178.112 short. By instruction.
5. **Tax and Money Leaks untouched.** By instruction.
6. **`services/pos/pipeline.py` writes `si.discount`** and keeps doing so. It is now dead for
   analytics but still correct as a record of the source's data; no reason to change it.
7. **Not pushed, not merged, not deployed.**

## 8. Suggested review path

1. Read `salesnet.py` — the contract is the whole design; the rest follows from it.
2. Read `test_sales_money.py` `FileAmountDiscount` and `PosLineDiscount` — the two cases that
   rule out the naive fix.
3. Apply the branch to a scratch organization, import the dataset, and check the dashboard reads
   **116,489** gross profit before returns and **115,199** net, and that products and categories
   sum to **483,400.550**.
4. Then decide on A2, which is what the remaining 2,178.112 is.
