# 07 — Root cause analysis: profit gap, lost tax, and the million-dinar leak

Date: 2026-12-18 · Org under test: **semifinal** · Dataset: `IDRAK_Full_Synthetic_Dataset_2026`
Method: read the current code in this repository, re-derive each platform figure from the source
CSVs with `Decimal`, and accept a cause **only when the reproduction matches the number IDRAK
displayed**.

**Read-only.** No code changed, no migration written, no database write, no deploy, no commit.
Nothing in semifinal or any other organization was touched during this analysis.

Reproduction scripts added to this folder: [`rca.py`](rca.py) (profit) and [`leak.py`](leak.py)
(shrinkage). Both take the dataset directory as their one argument and print the tables below.

---

## 0. Summary — all three defects fully reproduced

| # | Issue | Expected | Actual | Difference | Status |
|---|---|---|---|---|---|
| A | Gross profit before returns | 118,667.158 | **118,200** | **−467.372** | ✅ **100 % explained** |
| A | Gross profit net of returns | 117,348.015 | **116,910** | **−438.456** | ✅ **100 % explained** |
| B | Tax on sales | 27,430.489 | **0.000** | **−27,430.489** | ✅ **explained** |
| C | "Missing stock" leak | 0 measurable | **997,079** | **+997,079** | ✅ **reproduced to the dinar** |

My model of IDRAK's own arithmetic predicts **118,199.786** and **116,909.559**.
The UI displays **118,200** and **116,910**. That is an exact match at display rounding — the
profit gap is not approximately diagnosed, it is reconstructed.

> **Correction to report 02.** That report put gross profit net of returns at 117,347.890. The
> correct figure is **117,348.015**; the 0.125 was my own per-line rounding of the returns cost,
> not IDRAK's. The platform's error is **−438.456**, not −437.890. Nothing else changes.

---

# A. The gross profit gap — two independent defects, partly cancelling

## A.1 How each side computes profit

**IDRAK**, in `api/app/services/insights.py:101`:

```sql
sum(si.line_total - si.unit_cost * si.quantity)
```

**The dataset / my baseline:**

```
(quantity × unit_price − line_discount) − (quantity × cost_on_that_invoice_line)
```

The two formulas differ in **both** terms. That is why no single-variable hypothesis matched in
the first pass: holding discounts fixed and varying only the cost rule can never land on the
observed number, because two errors are moving at once in opposite directions.

## A.2 Defect A1 — `line_total` excludes the discount (analytics layer)

The importer writes, at `api/app/routers/data.py:1215` and `:1292`:

```python
lt = (Decimal(str(q)) * price).quantize(Decimal("0.001"), ROUND_HALF_UP)   # gross, no discount
...
d_amt = (lt * pct / Decimal("100")).quantize(...)                          # the discount
items.append((pid, q, price, cost, lt, d_amt))
...
copy_records_to_table("sale_items", columns=[..., "unit_cost", "discount", "line_total"])
```

So `sale_items.line_total` is the **gross** line value and `sale_items.discount` holds the
discount in its own column. The storage is correct and lossless.

**The analytics layer never reads that column.** Searching the whole API:

```
grep -rn "si.discount" api/app/services/ api/app/routers/
→ only api/app/services/pos/pipeline.py:306  (the INSERT statement)
```

`sale_items.discount` is written by two code paths and read by **none**. It is a dead column.
Every profit figure in the product therefore adds the discount back into profit.

Effect on the period: **+1,710.740 JOD**.

This is the same defect as the invoice drawer's inflated gross profit (report 04, BUG-04) — not a
separate bug. One formula, two symptoms.

**Why the invoice total is still right:** the invoice header carries its own `discount` column and
`total = subtotal − discount` (line 1273), so the money shown to the customer is correct. Only
profit is computed from the line table.

## A.3 Defect A2 — `unit_cost` is the catalogue cost, not the invoice-line cost (import layer)

`api/app/routers/data.py:1066-1085`, in the `product_id()` resolver:

```python
async def product_id(name, price, cost=None, barcode=None, sku=None, category=None):
    k = match_key(name)
    existing = find_product(name, barcode)
    if existing:
        ...
        return pid_e, existing["cost"]      # ← line 1085
```

When the product already exists — which is every one of the 240 products here, created by
`02_products_stock.csv` — **the `cost` argument read from the CSV row is discarded** and the
product master's current cost is returned instead. The caller then writes that value into
`sale_items.unit_cost`.

The historical cost arrives in the file, is parsed, is passed into the function, and is thrown
away. It is never stored anywhere. **The data loss happens at import, and it is irreversible
without re-importing.**

Effect on the period: COGS 372,190.142 instead of 370,012.030 → **−2,178.112 JOD of profit**.

**Confined to 19 SKUs**, the ones whose cost changed during the period. Products with a single
cost contribute exactly 0.000, which is why the defect is invisible on most of the catalogue.

| SKU | Profit impact | | SKU | Profit impact |
|---|---|---|---|---|
| SKU-00022 | −374.990 | | SKU-00088 | −65.258 |
| SKU-00033 | −237.728 | | SKU-00154 | −54.362 |
| SKU-00066 | −195.786 | | SKU-00011 | −53.352 |
| SKU-00044 | −192.280 | | SKU-00143 | −49.350 |
| SKU-00055 | −190.476 | | SKU-00099 | −46.332 |
| SKU-00077 | −187.530 | | SKU-00198 | −45.073 |
| SKU-00187 | −114.204 | | SKU-00110 | −42.757 |
| SKU-00165 | −100.005 | | SKU-00132 | −33.915 |
| SKU-00176 | −92.554 | | SKU-00121 | −22.594 |
| SKU-00209 | −79.566 | | **Total** | **−2,178.112** |

## A.4 The reconstruction — every fil accounted for

| Component | JOD |
|---|---|
| Correct gross profit before returns | **118,667.158** |
| A1 — discount added back into profit | **+1,710.740** |
| A2 — catalogue cost instead of line cost (sales) | **−2,178.112** |
| **Model prediction** | **118,199.786** |
| **IDRAK displays** | **118,200** ✅ |
| | |
| Correct gross profit net of returns | **117,348.015** |
| A1 | +1,710.740 |
| A2 on sale lines | −2,178.112 |
| A2 on return lines (opposite sign: returns reduce profit less) | +28.916 |
| **Model prediction** | **116,909.559** |
| **IDRAK displays** | **116,910** ✅ |

Residual: **0.000**. Run `rca.py` to reproduce.

## A.5 Definitions do match

| | IDRAK | Baseline |
|---|---|---|
| Gross profit | revenue − cost of goods sold, no opex | same |
| Net of returns | returns subtracted at their own line value and cost | same |
| Returns sign | `SIGN = -1` for `status='returned'` (`salesnet.py:26`) | same |
| Voids | excluded (`COUNTED = status in ('completed','returned')`) | n/a — dataset has none |
| Margin | profit ÷ net sales | same |

No definitional mismatch exists. The dashboard also correctly labels the figure
*"Sales and profit are net of returns"*. The discrepancy is purely arithmetic.

## A.6 Which layer — two layers, not one

| Layer | Verdict |
|---|---|
| CSV → cleaning | **Clean.** Zero rows altered, zero merges, zero exclusions; `cost` and `tax` both mapped |
| Cleaning → import | **Faulty.** `product_id()` drops the per-line cost (A2). Historical cost destroyed here |
| Import → PostgreSQL | **Clean for discounts.** `sale_items.discount` is stored intact and correctly |
| PostgreSQL → analytics | **Faulty.** No query reads `sale_items.discount` (A1) |

A1 is fixable by changing queries alone — the data is already there. **A2 is not**: the
historical cost was never written to the database, so fixing the resolver requires re-importing
the sales files. That ordering matters for any repair plan.

## A.7 Why the earlier QA found profit too HIGH and this run finds it too LOW

Both reports are consistent with the same two defects. Only the balance between them changed.

- **A1 always pushes profit up**, by the discount total. It is unconditional.
- **A2 pushes profit in whichever direction the catalogue cost sits relative to the costs
  actually realised.** Its sign is a property of the data, not of the code.

In this dataset the 19 affected SKUs have **rising** costs, and `02_products_stock.csv` carries
the **latest, highest** cost. So A2 overstates COGS by 2,178, which outweighs A1's 1,711, and the
net lands **below** the truth.

In the earlier run the data had little or no historical cost movement, so A2 was near zero and
A1 stood alone — profit came out **above** the truth.

Two consequences worth stating plainly:

1. **The 437 JOD is not a measure of severity.** It is the residue of a 1,711 error and a 2,178
   error that happen to nearly cancel. On a merchant whose costs fell, the two would *add*, and a
   comparable shop would see a gap near 3,900 JOD in the other direction.
2. **The visible gap depends on import order.** `sale_items.unit_cost` is frozen at write time,
   and the purchases import rewrites `products.cost` (`data.py:1343`). Importing
   `12_purchases.csv` **before** the sales files — the order `README_AR.md` actually prescribes —
   would have stamped a different cost onto every sale line and produced a different profit for
   identical data. **The same dataset imported in two valid orders yields two different profits.**
   That property is worth more attention than the 437 itself.

## A.8 Surfaces affected

The formula `line_total − unit_cost*quantity` appears at **8 call sites**:

| File & line | Surface | A1 | A2 |
|---|---|---|---|
| `services/insights.py:101` | Dashboard — gross profit KPI | ✗ | ✗ |
| `services/insights.py:102` | Dashboard — profit net of returns, margin | ✗ | ✗ |
| `services/insights.py:117` | Dashboard — daily sales/profit trend chart | ✗ | ✗ |
| `services/insights.py:122` | Dashboard — top 10 products by profit | ✗ | ✗ |
| `services/insights.py:127` | Dashboard — profit by category | ✗ | ✗ |
| `services/insights.py:139` | Dashboard — profit by channel | ✗ | ✗ |
| `routers/workspace.py:62` | **Products & stock — 30-day GP and margin** | ✗ | ✗ |
| `routers/workspace.py:199` | **Branches — profit per branch** | ✗ | ✗ |

Plus two surfaces with a *different* and more severe cost defect:

| File & line | Surface | Defect |
|---|---|---|
| `routers/workspace.py:69` | Products & stock — **"margin" column** | `(p.price − p.cost)/p.price` — pure catalogue margin; never touches `sale_items` at all |
| `services/insights.py:210` | Money leaks — "sold below cost" | compares `si.unit_cost > si.unit_price`, i.e. stale cost vs **undiscounted** price |

**Reports** inherits the dashboard figures (no formula of its own). **Price simulator**,
**Forecast** and **Reorder planner** use `p.cost` and are exposed to A2's stale cost but not to A1.

Note on *"3 products sold below cost"*: that figure was independently verified as correct — but
it is right by luck. The query uses the catalogue cost and the undiscounted price; on this data
both errors fall outside the 3 SKUs' margins. A merchant with thinner margins would get a wrong
list.

## A.9 Proposed fix

| Defect | Fix | Risk |
|---|---|---|
| **A1** | Subtract `si.discount` in all 8 call sites: `si.line_total - si.discount - si.unit_cost*si.quantity`. Better: add a generated column or a view so the formula exists once | Low. Data already present; no migration of values needed |
| **A2** | At `data.py:1085` return the row's `cost` when the caller supplied one, falling back to `existing["cost"]` only when it is absent. Signature already carries it | Medium. **Historical sales must be re-imported** to repair existing rows; new imports fix themselves |
| **Product margin** | `workspace.py:69` should report realised margin from `sale_items` over the selected window, keeping catalogue margin as a clearly separate "list margin" | Low |
| **Invoice drawer** | Falls out of the A1 fix automatically — same formula | Low |
| **Ordering** | Record `products.cost` history (an effective-dated cost table) instead of overwriting at `data.py:1343`, so import order stops changing the numbers | Higher — design work |

**Recommended sequence:** A1 first (cheap, self-contained, no re-import), then A2 with a
re-import of the sales files into a scratch organization to confirm the figure lands on
118,667.158 before touching anything real.

---

# B. Why 27,430.489 JOD of tax vanished

## B.1 Root cause

`api/app/routers/data.py:1255-1273`:

```python
tax_mode = (org_tax["tax_mode"] if org_tax else None) or "none"
...
if tax_mode == "from_file":
    tax = _money(g(r0, "tax"))          # ← the ONLY branch that reads the file's tax column
    ...
elif tax_mode == "excluded":  ...        # computes from org tax_rate
elif tax_mode == "included":  ...        # derives from the gross
else:
    net_subtotal, tax, total = subtotal, Decimal("0"), subtotal - discount   # ← tax forced to 0
```

`api/db/migrations/012_org_tax_settings.sql:4` sets the column default:

```sql
add column if not exists tax_mode text not null default 'none'
```

**semifinal was never given a tax mode, so it is `'none'`, and the `else` branch hard-assigns
`tax = Decimal("0")` for all 24,000 invoices.** The CSV's `tax` column is mapped, parsed into the
row dictionary, and then never referenced, because `g(r0, "tax")` is only called inside the
`from_file` branch.

This is not a parsing failure and not a mapping failure. It is a configuration default silently
overriding supplied data.

## B.2 Evidence

| | Expected | Actual | Difference |
|---|---|---|---|
| Tax across 16,188 invoices | 27,430.489 | 0.000 | −27,430.489 |
| SALE-009759 | 0.579 | 0.000 | −0.579 |
| SALE-001301 | 1.061 | 0.000 | −1.061 |

Invoice totals remained correct because with `tax_mode='none'` the total is defined as
`subtotal − discount`, which is exactly what my baseline computes. The books balance; the tax
line is simply absent.

## B.3 Why this is worse than a dropped column

Three things compound it:

1. **The mapping screen showed `tax` mapped**, with sample values `0.000 / 0.000 / 2.711 / 2.264`.
   The user is shown the column being recognised and then it is discarded without a word.
2. **No warning anywhere.** Not in the cleaning report, not in the import summary, not on the
   invoice. The only "Needs your eye" item on the whole run was the returns flag.
3. **E-invoice readiness certifies it as correct** — `"Sales tax calculated correctly per line —
   Done"` — while the field is uniformly zero (report 04, BUG-03).

## B.4 Proposed fix

| Element | Fix |
|---|---|
| **Detection** | When the uploaded file has a `tax` column with non-zero values and `tax_mode = 'none'`, do not silently zero it. Raise it in the review step: *"This file carries JD 27,430 of tax. Your organization is set to 'no tax'. Import it as the tax on these invoices?"* |
| **Default** | Consider defaulting to `from_file` when a tax column is present and populated. A value in the file is a stronger signal than an unset preference |
| **Compliance page** | `insights.py` checklist must report "No tax recorded on any invoice" instead of "Done" when the tax sum is zero |
| **Repair for semifinal** | Set `tax_mode='from_file'` in Settings and re-import the sales files. **Not done — out of scope for this read-only analysis** |

---

# C. The million-dinar leak — real defect, inflated by real data problems

## C.1 The query

`api/app/services/insights.py:249-258`:

```sql
with recv as (select pu.branch_id, pi.product_id, sum(pi.quantity) q
              from purchase_items pi join purchases pu on pu.id = pi.purchase_id
              where pu.org_id = $1 and pu.status = 'received'      -- no date filter
              group by 1,2),
     sold as (select s.branch_id, si.product_id, sum(si.quantity * SIGN) q
              from sale_items si join sales s on s.id = si.sale_id
              where s.org_id = $1 and COUNTED                       -- no date filter
              group by 1,2)
select ..., (r.q - coalesce(sd.q,0)) expected,
            il.quantity actual,
            ((r.q - coalesce(sd.q,0)) - il.quantity) * p.cost loss
from recv r join inventory_levels il on ...
where (r.q - coalesce(sd.q,0)) - il.quantity >= 2
```

## C.2 Reproduction — exact

`leak.py` applies that formula to the CSVs:

| Branch | leak.py | IDRAK UI |
|---|---|---|
| عمان - خلدا | 262,596 | **262,596** ✅ |
| الزرقاء - السوق | 253,649 | **253,649** ✅ |
| عمان - وسط البلد | 243,628 | **243,628** ✅ |
| إربد - الحي الشرقي | 237,206 | **237,206** ✅ |
| **Total** | **997,079** | **997,079** ✅ |
| Monthly (`loss / 12`) | 83,090 | **83,090** ✅ |

863 product-branch rows flagged. The match also settles a secondary question: the figure
reproduces with the **post-purchase** `products.cost`, not the catalogue cost (which would give
1,000,779) — confirming that `12_purchases.csv` rewrote `products.cost` as described in A.7.

## C.3 Four distinct faults

**1. The opening balance is dropped.**
The correct identity is `opening + received − sold = expected closing`. The query uses
`received − sold`. Across the org that silently discards **63,477 units** of opening stock.

**2. `inventory_levels` is never moved by sales or purchases.**
`grep -n "inventory_levels" api/app/routers/data.py` returns exactly **one** write, at line
1422, inside `save_stock()` — reached only by the products/stock import. So `il.quantity` is
permanently the `02_products_stock.csv` snapshot.

The query therefore compares a cumulative flow against **the very snapshot that was the opening
balance**, and labels the difference theft. With one stock count and no stock movement,
**shrinkage is not measurable at all** — there is no second count to compare against.

**3. No date window.** Neither `recv` nor `sold` is bounded. Every purchase ever recorded counts
as "should still be on the shelf".

**4. The annualisation is circular.**
`insights.py:273` passes `loss / 12` as the monthly amount; `leaks/page.tsx:97` renders
`total_monthly * 12` as *"That's about JD 1,001,944 a year"*. The headline annual figure **is the
cumulative all-time number**, divided by 12 and multiplied by 12. The `/12` is a hard-coded
constant with no relation to the 15.5 months of data present.

## C.4 Is the number "real"?

**No — but part of the gap is the dataset's, and honesty requires saying so.**

| Units across all branches | |
|---|---|
| Opening stock (file 02) | 63,477 |
| Received (file 12) | 452,570 |
| Sold, net of returns | 117,107 |
| **Correct expected closing** | **398,940** |
| IDRAK's "expected" | 335,463 |

Even with a perfect formula, expected closing stock would be 398,940 units against a recorded
63,477 — because the synthetic data has purchases running ~3.9× sales, and the stock snapshot was
taken once and never updated.

So: **the 997,079 is not evidence of theft, and it is not evidence of an arithmetic bug alone.**
It is what happens when this formula meets stock data that does not reconcile. The product defect
is not that it computed a large number — it is that it **converts unreconcilable stock data into
a confident, "High" severity accusation of staff theft**, with no check that the result is even
physically possible. A finding of 997,079 JOD against 483,401 JOD of lifetime revenue should
never have reached a screen.

## C.5 Proposed fix

| Element | Fix |
|---|---|
| **Formula** | `opening + received − sold − counted = loss`, over an explicit window bounded by two stock counts |
| **Prerequisite** | A `stock_counts` concept with an as-of date. Without two counts, the feature must say *"a second stock count is needed to measure shrinkage"* and show nothing |
| **Stock movement** | Sales and purchases should move `inventory_levels` (or shrinkage can never be computed from imports at all) |
| **Sanity ceiling** | Suppress or downgrade any finding above a few percent of same-period revenue. Re-label it *"your stock data doesn't reconcile"*, not theft |
| **Annualisation** | Replace the hard-coded `/12` with the actual span of the data, and stop rendering a cumulative figure as a forward-looking annual rate |
| **Copy** | Missing-data causes before theft. Accusing staff should be the last explanation offered, not the first |
| **Interim** | **Hide the "missing stock" finding until an opening balance and a stock-count date exist.** It is the headline of Money leaks and of Reports |

---

# D. Consolidated table

| Issue | Expected | Actual | Difference | Root cause | File & function | Fix |
|---|---|---|---|---|---|---|
| **A1** Discount in profit | — | — | **+1,710.740** | `sale_items.discount` written but read by no query | `services/insights.py:101,102,117,122,127,139`; `routers/workspace.py:62,199` | Subtract `si.discount` in all 8 sites; data already stored |
| **A2** Historical cost lost | — | — | **−2,178.112** | `product_id()` returns `existing["cost"]`, discarding the row's cost | `routers/data.py:1085` (`product_id`) | Prefer the supplied `cost`; **requires re-import** to repair existing rows |
| **A2′** Returns cost | — | — | **+28.916** | same resolver, return lines | `routers/data.py:1085` | same |
| **A** GP before returns | 118,667.158 | 118,200 | **−467.372** | A1 + A2 | — | — |
| **A** GP net of returns | 117,348.015 | 116,910 | **−438.456** | A1 + A2 + A2′ | — | — |
| **A3** Product margin | realised 30.53 % (SKU-00022) | 25.9 % | −4.6 pp | `(p.price − p.cost)/p.price` — catalogue only | `routers/workspace.py:69` | Compute realised margin from `sale_items` |
| **A4** Order sensitivity | order-independent | order-dependent | — | purchases import overwrites `products.cost`; `sale_items.unit_cost` frozen at write | `routers/data.py:1343` | Effective-dated cost history |
| **B** Tax | 27,430.489 | 0.000 | **−27,430.489** | `tax_mode` defaults to `'none'`; the file's tax column is read only under `'from_file'` | `routers/data.py:1255-1273`; `db/migrations/012_org_tax_settings.sql:4` | Warn and prompt when a populated tax column meets `tax_mode='none'` |
| **B2** False compliance pass | "no tax recorded" | "Done" | — | checklist does not test the tax sum | `services/insights.py` (compliance) | Fail the check when tax totals zero |
| **C** Missing stock | not measurable | 997,079 | **+997,079** | `received − sold` vs an un-updated opening snapshot; no date window | `services/insights.py:249-274`; `routers/data.py:1422` | Opening balance + stock-count date + sanity ceiling; hide meanwhile |
| **C2** Annual projection | — | "1,001,944 a year" | — | `loss/12` × 12 — circular, hard-coded | `services/insights.py:273`; `leaks/page.tsx:97` | Use the data's real span; stop annualising a cumulative figure |

---

## E. What this analysis did not establish

Stated plainly, as the brief requires:

1. **No database was queried.** Every platform figure is the one read from the UI on 2026-12-18;
   every expected figure is computed from the CSVs. The causal chain is established by reading the
   code and reproducing the output exactly, not by inspecting rows in PostgreSQL.
2. **No fix was tested.** The proposed repairs are derived from the code, not validated by
   running a patched import.
3. **The A2 repair's blast radius is unmeasured.** Re-importing sales to restore historical cost
   would change every profit figure in every existing organization. That needs its own plan.
4. **Other organizations were not examined.** Whether `central` or any live org has
   `tax_mode='none'` with tax in its files is unknown and worth checking before the tax fix ships.
5. **The POS pipeline** (`services/pos/pipeline.py:306`) writes `sale_items` with the same column
   set and so is likely to carry defect A1, and possibly A2. It was not analysed — no POS data
   exists in semifinal.
