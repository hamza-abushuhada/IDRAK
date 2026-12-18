# 04 — Bugs and issues

Found in org **semifinal** on 2026-12-18 after importing the full synthetic dataset.
Every figure below was verified against an independent `Decimal` computation from the source CSVs.
**Fix status (2026-12-18, branch `fix/financial-accuracy`, rebuilt on `origin/main`):**

| Bug | Status | Commit |
|---|---|---|
| BUG-01 missing stock invents ~JD 1,000,000 | **fixed** — finding gated off, query no longer runs, circular ×12 removed | `953d6cc` |
| BUG-02 sales tax imported then discarded | **deferred, not fixed** — see the note under the bug | — |
| BUG-03 e-invoice certifies tax while tax is zero | open | — |
| BUG-04 invoice gross profit ignores the line discount | **fixed** (A1) | `c5e189e` |
| BUG-05 aggregate gross profit JD 437.89 short | **fixed** (A1 + A2 together land on 0.000) | `c5e189e`, `9599ab2` |
| BUG-06 product margin uses catalogue cost | **fixed** (A3) — see the measured impact note under that bug | `ac46e7b` |
| BUG-07 … BUG-15, BUG-UNDO-001/002/003 | open | — |

**BUG-15 is closed upstream, not here:** `origin/main` added
`web/src/app/[locale]/app/products/[id]/page.tsx`, so a product detail page now
exists. Its margin is the planned one by design — it sits in the price/cost
editor, next to a preview of the margin a new price would give — so A3 does not
apply to it.

**Why BUG-02 is deferred and not fixed.** The fix written for it on 2026-12-18
read `organizations.tax_mode`. `origin/main` commit `4ec3e18` (2026-12-12,
PR #48) removed the tax mode and rate from Settings and from `PATCH /org`
altogether: `tax_mode` appears nowhere in the application, and the importer now
hard-assigns `total = lines - discount`. The fix's remedy — "set tax from file
in Settings and import again" — names a control that no longer exists, so it was
dropped from this branch rather than merged. The tax column is still mappable in
`cleaning/fields.py`, but nothing reads it, not even the line attributes blob.

What this does and does not cost, measured from the dataset rather than assumed:
the QA files price tax-exclusively (`total = qty × price`, with tax at 16% of
that on taxable lines and 0% on exempt food, blending to 5.61%), so
`sales.subtotal` never contained the 27,430.489 and **revenue and gross profit
are unaffected**. The loss is the tax figure itself, which is what BUG-03 needs.
A file whose prices are tax-INCLUSIVE is the case that still mis-states money:
subtotal then carries the tax while `unit_cost` does not, so revenue reads high
and gross profit high by the whole tax amount. The deleted `included` mode was
the only mechanism that stripped it, and the same hole has always existed for
Loyverse taxes of type INCLUDED (`services/pos/loyverse.py` keeps those inside
the line money by design). Detecting tax-inclusive pricing and warning —
analytics, not billing — is the shape a future fix should take.

Stored rows are untouched by all of it: A1 and A3 are read paths, A2 applies to
imports from here on. semifinal's own history still carries the old `unit_cost`,
so the repair in `10-historical-repair-plan.md` is still owed.

Severity: **Critical** = destroys trust in the product's core claim · **High** = wrong money
figure a merchant would act on · **Medium** = wrong or inconsistent, recoverable · **Low** = polish.

---

## BUG-01 · Critical · Money Leaks invents ~JD 1,000,000 of "missing stock"

**Where:** Money leaks (`/app/insights/leaks`), and the headline of Reports (`/app/reports`).

**What happens:** IDRAK reports

> ≈ **JD 83,495 / month** leaking · "That's about **JD 1,001,944 a year** if nothing changes."

of which JD 83,090/month comes from four "missing stock" findings:

| Branch | "Missing" |
|---|---|
| عمان - خلدا | JD 262,596 |
| الزرقاء - السوق | JD 253,649 |
| عمان - وسط البلد | JD 243,628 |
| إربد - الحي الشرقي | JD 237,206 |
| **Total** | **JD 997,079** |

**Why it is wrong:** the whole business made **JD 483,401** of net sales across the entire
472-day period — about JD 31,000 a month. IDRAK claims the shop is losing **2.7× its monthly
revenue** every month to theft, and more than **double its lifetime sales** per year. It also
labels this "High" severity and tells the owner to suspect staff theft: *"Typical causes: theft of
small high-value items…"*

**Root cause (from the data):** the finding is defined as `counted stock < (received − sold)`.
The import gave IDRAK **JD 1,548,865 of purchase history** (4,100 invoices going back to 2025) and
a **point-in-time stock count** from `02_products_stock.csv`. Cost of goods actually sold was
JD 370,012. So `received − sold` ≈ JD 1.18M against a stock snapshot worth ~JD 222K — and the gap
is reported as theft. There is no opening-balance concept and no "stock count as of" date, so all
historical purchases are treated as still-expected-on-shelf.

**Reproduce:** import `02_products_stock.csv` then `12_purchases.csv` into a clean org, open
Money leaks.

**Impact:** this is the product's flagship feature and its headline number. Any merchant importing
real purchase history alongside a current stock count gets an accusation of large-scale theft
against their staff. It is the most damaging defect found.

**Evidence:** `evidence/30-money-leaks-false-missing-stock.txt` (page capture), Reports page text.

---

## BUG-02 · High · Sales tax is imported and then discarded

**Where:** everywhere — invoice drawer, Sales list, Dashboard, Reports.

**What happens:** the source carries **JD 27,430.489 of tax across 16,188 of 24,000 invoices**.
The `tax` column is detected and mapped (visible on the mapping screen, with sample values
`0.000 / 0.000 / 2.711 / 2.264`). After import, every invoice shows `Tax (incl.) JD 0.000` and no
page in the product displays a tax total.

| Invoice | Source tax (JOD) | IDRAK shows |
|---|---|---|
| SALE-009759 | 0.579 | JD 0.000 |
| SALE-001301 | 1.061 | JD 0.000 |

**Reproduce:** Sales → open SALE-001301 → read "Tax (incl.)".

**Impact:** the merchant cannot hand IDRAK's figures to an accountant or to JoFotara. Combined
with BUG-03 this is actively misleading.

**Evidence:** `evidence/20-BUG-invoice-SALE-009759-tax0-gp-ignores-discount.jpg`,
`evidence/21-BUG-invoice-SALE-001301-tax0-gp1810-should-be-1461.jpg`

---

## BUG-03 · High · E-invoice readiness certifies tax as correct while tax is zero

**Where:** E-invoice readiness (`/app/compliance`).

**What happens:** the checklist shows

> ✔ Sales tax calculated correctly per line — **Done**

and scores the business **75/100**, with the only problem listed as a missing tax number. But
every line's tax is JD 0.000 (BUG-02). The one item on this page that is genuinely broken is the
one it marks as passing.

**Impact:** a merchant could go live on e-invoicing believing their tax lines are sound. The page
already carries a disclaimer that it is not an official ISTD validation, which is good — but
"Done" against a field that was silently zeroed is worse than no check.

---

## BUG-04 · High · Invoice gross profit ignores the line discount

**Where:** Sales → invoice drawer → "Gross profit on this invoice".

**What happens:** the figure is computed as `gross before discount − cost`. The discount is
subtracted from revenue (Total is right) but not from profit.

| Invoice | Correct GP | IDRAK | Error |
|---|---|---|---|
| SALE-009759 | 6.166 | **9.341** | +3.175 = exactly the discount |
| SALE-001301 | 1.461 | **1.810** | +0.349 = exactly the discount |

The error equals the invoice discount to the fil in both cases.

**Note:** the Dashboard aggregate *does* subtract discounts. So the drawer and the dashboard use
two different profit formulas — whichever is right, they cannot both be.

**Impact:** every discounted invoice overstates profit. 7,091 of 76,818 lines carry a discount.

---

## BUG-05 · High · Aggregate gross profit is JD 437.89 short, and no cost rule explains it

**Where:** Dashboard and Reports.

| Measure | Independent | IDRAK | Δ |
|---|---|---|---|
| Gross profit before returns | 118,667.158 | 118,200 | **−467.158** |
| Gross profit net of returns | 117,347.890 | **116,910** | **−437.890** |

The gap sits entirely in the **19 SKUs whose unit cost changed** during the period; SKUs with a
single cost contribute exactly 0.000. But no consistent cost rule reproduces IDRAK's number:

| Rule | Implied COGS delta |
|---|---|
| Historical line cost (correct) | 0.000 |
| Current / catalogue cost | +2,178.112 |
| Quantity-weighted average | 0.000 |
| Simple average of distinct costs | +366.053 |
| Min / earliest cost | −1,446.006 |
| Max cost | +2,178.112 |
| **IDRAK observed** | **+467.158** |

**RESOLVED** — see [07-root-cause-analysis.md](07-root-cause-analysis.md). No single rule matched
because **two** defects act at once and partly cancel:

| Component | JOD |
|---|---|
| Correct GP before returns | 118,667.158 |
| Discount added back into profit (`sale_items.discount` read by no query) | +1,710.740 |
| Catalogue cost instead of line cost (`data.py:1085` discards the row's cost) | −2,178.112 |
| **Predicted** | **118,199.786** |
| **IDRAK displays** | **118,200** ✅ |

Residual 0.000. Correct net-of-returns figure is **117,348.015**; IDRAK's error is **−438.456**.

---

## BUG-06 · High · Product margin uses catalogue cost, not realised cost

**Where:** Products & stock, Dashboard "Best sellers", Reports.

**What happens:** margin is `(price − current cost) / price`, ignoring what the goods actually cost
when they sold.

**SKU-00022 لبن زبادي 500 غ - الواحة** (a top-10 seller): 1,279 units sold — **770 at cost 4.058**,
509 at cost 4.545. Net revenue 7,827.880.

| | Margin |
|---|---|
| **True realised** | **30.53 %** |
| Using current cost 4.545 | 25.74 % |
| **IDRAK shows** | **25.9 %** |

A **4.6 percentage-point** understatement on this product. 19 SKUs are affected. Where a supplier
cost *fell*, the error would run the other way and flatter the margin.

**Evidence:** `evidence/22-product-SKU-00022-margin-259-should-be-305.jpg`

**Measured effect of the A3 fix (`ac46e7b`), re-checked from the CSVs on 2026-12-18.**
Two windows, and they do not say the same thing:

* **Whole history** — the figures above stand: SKU-00022 realised 30.71 % gross / 30.53 % net of
  discounts, against a catalogue 25.93 %. A 4.6 pp understatement, 19 SKUs affected.
* **The 30 days the column actually covers** — the gap on this dataset is small and runs the
  *other* way: 172 of 220 products differ, by 0.2–2.1 pp, with the catalogue **overstating**,
  because it uses list price and ignores the discounts actually given. SKU-00022 reads realised
  25.7 % against catalogue 25.9 %. The dataset's purchases are contemporaneous with its sales, so
  a cost rewritten *after* a sales window — the case that produces the 4.6 pp gap — barely occurs
  inside any 30-day slice of it.

So the fix is right for the same reason A1 and A2 were (realised, not catalogue), and the column is
now consistent with the revenue and profit beside it — but on this dataset it moves the displayed
number by about a percentage point, not five. A merchant whose supplier costs move between a sales
period and an import is the one it protects.

---

## BUG-07 · Medium · "Low stock" on Products always shows 0

**Where:** Products & stock → Low stock filter.

**What happens:** the filter reads **0** while, for the same organization and the same moment:

- **Alerts** rule "Items at or below reorder level" reports **"Now: 50"**
- **Reorder planner** lists **40 items to order, 8 critical** (items with 0 or 1 in stock against
  a reorder point, e.g. `جبنة بيضاء 500 غ - الواحة, عمان - وسط البلد, in stock 0`)

Three features, one condition, three answers — and the one the merchant looks at first says
"nothing to worry about". This was also observed before the sales import and is unchanged.

**Impact:** the owner misses stock-outs on the page most likely to be checked.

---

## BUG-08 · Medium · "Last 30 days" means four different things

| Page | Revenue shown | Window it actually used |
|---|---|---|
| Dashboard | gross JD 28,208 | 19 Nov → 16 Dec (anchored to today, 18 Dec) |
| Branches | JD 27,861 total | same |
| Employees | JD 30.1K | **17 Nov** → 16 Dec (anchored to the last data date) |
| Forecast | JD 30.1K | same as Employees |
| Price simulator | JD 29,943 | a third variant |

Independently: 19 Nov → 16 Dec = **28,207.955**; 17 Nov → 16 Dec = **30,113.577**. Both IDRAK
figures are arithmetically right for their own window — but the windows differ while the label
does not. Transaction counts diverge the same way: **Branches 1,392 vs Employees 1,491**.

**Impact:** two pages open side by side disagree by ~JD 2,000 and ~100 receipts with no explanation.

---

## BUG-09 · Medium · "Lost" customers show JD 0 spend over a 6-month window

**Where:** Customers and Customer insights.

**What happens:** the Lost segment (96 customers, **count verified exactly correct**) is shown as
`JD 0.000 · spend, last 6 months` / `JD 0 · 0% of known-customer sales`, under a heading that
states the window is the **last 180 days**.

Independently, **64 of those 96 customers spent JD 4,475.875 within the last 180 days** — e.g.
محمد حمزة 664 (last visit 10 Sep 2026, JD 192.163) and سارة العبادي 707 (7 Sep 2026, JD 152.559).

The spend appears to be computed over a 90-day window, where "Lost" is zero by definition, while
labelled 180 days.

**Impact:** the owner is told the lapsed segment is worth nothing. It is worth JD 4,476 — exactly
the people a win-back campaign should target.

---

## BUG-10 · Low-Medium · Business-type detection is inconsistent across identical files

**Where:** Data hub → step 1.

Six of the eight sales files (03, 04, 05, 07, 09, 10) were detected as **Supermarket / grocery
(74 %)**. Files **06 and 08** — same 18 columns, same schema, same products, same org — fell back
to **"General trade · couldn't tell — pick yours if you like"**.

I corrected both to Supermarket / grocery before cleaning. The scan result was identical either
way (0 fixes), so no data harm occurred here — but business type drives the cleaning rules
("Amounts written in fils are found by comparing each product's rows. Missing expiry dates are
flagged"), so on a messier file this would silently apply different cleaning to one chunk of the
same dataset.

**Evidence:** `evidence/06a-BUG-business-type-detected-general-trade.jpg`,
`evidence/08a-BUG-business-type-general-trade-again.jpg`

---

## BUG-11 · Low · Purchases import reports "436 products updated" against a 240-product catalogue

**Where:** Data hub → `12_purchases.csv` result panel.

The confirmation reads *"436 products updated · 4,100 purchase invoices · 10,046 purchase lines"*.
The catalogue holds **240** products. Verified afterwards: Products & stock still shows exactly
**240** — so no duplicates were created and no data was harmed. The counter is simply counting
something other than products (most likely product-branch rows or cost-update operations) while
labelling them "products".

**Impact:** alarming for a moment; makes the user doubt a correct import.

---

## BUG-12 · Low · Returns warning contradicts the import outcome

**Where:** Data hub → `11_returns.csv` → "Needs your eye (950)".

Before and *after* a successful import the panel still says:

> ⚠ Negative quantities (returns?) · 950 — **Idrak won't guess these.** Fix them in the
> before/after grid or at the source.

Yet the same screen also reports *"950 return invoices imported as returns (5278.638 JD) — Rows
with a negative quantity are returns."* IDRAK did guess, and guessed exactly right. The warning
tells the user to go fix 950 rows that need no fixing.

---

## BUG-13 · Low · Validity scored 99/100 with nothing flagged

Files 03, 09 and 10 scored Validity **99 → 99** while "Needs your eye" listed **0** items and
"Fixes" listed 0. Nothing in the UI explains the missing point, so it cannot be acted on.

---

## BUG-14 · Low · "Today" is anchored inconsistently

- Customers shows *"today · 16 Dec 2026"* and *"2d ago · 14 Dec 2026"* → today = 16 Dec (the last
  data date).
- Reports prints *"Prepared by Idrak on 18 Dec 2026"* and the Dashboard default range is
  *19 Nov – 18 Dec 2026* → today = 18 Dec (the real date).
- The December goal reported *"14 days left"*, which matches neither (13 from 18 Dec, 15 from 16 Dec).

---

## BUG-15 · Low · No product detail page

Products & stock rows are not clickable and there is no `/app/products/<id>` view. A merchant
cannot drill into one product's sales history, cost changes, branch split or returns. By contrast
invoices *do* open a detail drawer. This blocked part of the brief's "check product detail pages".

---

## Not reproduced

| Earlier observation | Status |
|---|---|
| Product categories render as an empty dash | **Not reproducing** — all 12 categories render correctly everywhere |
| Dead stock lists all 240 items | **Resolved** — now 20, which is exactly correct (16 unsold in 30 days + 4 never sold) |
| Merged-values rejection state lost on tab change | **Not re-testable** — zero merges were proposed on files 03–12 |

---

# Import-undo defects (registered 18 Dec 2026, not fixed)

Found by reading the import lifecycle while planning the A1/A2 historical repair
(`10-historical-repair-plan.md` §4). **None of these was reproduced against a live database** —
each is read from the code and the schema. Registered for remediation, deliberately left unfixed.

They share a theme: the undo path trusts `upload_id` to describe a file's blast radius, but
`upload_id` does not capture what *other* files came to depend on.

## BUG-UNDO-001 — undoing a customer import silently unlinks existing invoices

**Severity: high.** Data loss that reports success.

`sales.customer_id` references `customers(id)` **`on delete set null`**
(`001_core.sql:172`). `undo_run` deletes customers by upload
(`data.py:1542`: `delete from customers where upload_id=$1 and org_id=$2`) without checking
whether any sale points at them.

So undoing the customers file deletes nothing visible — it **nulls `customer_id` on every sale
that referenced those customers**, including sales imported from entirely different files. The
endpoint returns `{"ok": true, "customers_removed": N}` and says nothing about the sales.

The damage is not undone by re-importing the customers: the importer binds a sale to a customer
**only at import time**, by phone, while building the sale. Re-importing customers mints new ids
and no existing sale is re-bound. The link is gone for good unless the *sales* are also
re-imported.

**On semifinal this would detach up to 24,000 invoices from 1,250 customers.** Customer history,
RFM segments, "stopped buying", loyalty and Customer Insights would all be wrong, with no error
anywhere.

**Reproduce:** import customers, then sales, then undo the customers upload. Query
`select count(*) from sales where customer_id is null` before and after.

**Where:** `api/app/routers/data.py:1535-1554`; FK at `api/db/migrations/001_core.sql:172`.

**Suggested fix:** refuse to delete a customer that a sale still references — the same pattern
already used one line below for products
(`delete from products p where ... and not exists (select 1 from sale_items si where si.product_id=p.id)`).
Keep the referenced customers, report how many were kept and why.

## BUG-UNDO-002 — nothing in the database prevents a duplicate invoice

**Severity: high.** Silent revenue inflation.

There is **no unique constraint or unique index on `sales.invoice_number`** anywhere in
`db/migrations/`, in any scope. The only protection against importing the same file twice is one
application check, `data.py:836`:

```python
if run["imported_at"] and not run["reverted_at"]:
    raise HTTPException(409, "Already imported")
```

Any path that does not pass through that check — a re-import after an undo that deleted fewer rows
than it should, a second cleaning run on the same upload, a direct write, a future code path —
creates a second copy of the invoices with nothing to catch it. Revenue, COGS and every analytic
simply double for the affected rows, and the counts still look plausible.

Related: `undo_run` checks `imported_at` but **not `reverted_at`**, so it can run twice. The second
pass is harmless today (it deletes nothing and rewrites the same `old_costs`), but it is unguarded.

**Reproduce:** not safely reproducible without writing to a database, which this task forbids. The
absence of the constraint is verifiable statically: search `db/migrations/` for a unique index on
`sales`. There is none.

**Where:** `api/db/migrations/001_core.sql:167-183` (no constraint); guard at
`api/app/routers/data.py:836`; undo re-entrancy at `api/app/routers/data.py:1537`.

**Suggested fix — scope corrected 18 Dec 2026 after Phase A measured it.** My first suggestion,
a unique index on `(org_id, upload_id, invoice_number, status)`, **would fail on the existing data**:
Phase A metric 60 found **8 groups already violating it**.

The reason is that the importer does not treat an invoice number as unique. It groups rows into
invoices by **`(invoice_number, date[:10], branch)`** (`data.py:1141`), so the same number on another
day or at another branch is deliberately a separate sale. Any constraint must match that key:

```sql
create unique index concurrently sales_file_invoice_uniq
  on sales (org_id, upload_id, invoice_number, (amman_date(sold_at)), branch_id, status)
  where upload_id is not null;
```

POS is covered separately by its own identity map, so it stays out of this index. **Verify the 8
groups are explained by date or branch before creating it** — a residual violation would mean a real
duplicate, which is the bug this index is meant to prevent and must be resolved first.

## BUG-UNDO-003 — the undo screen does not warn what else depends on the file

**Severity: medium.** A destructive action presented as reversible.

Undo and "delete upload" are offered per file with no statement of dependent records. The user
cannot see, before clicking, that:

- undoing the customers file will unlink invoices from other files (BUG-UNDO-001);
- deleting an upload **permanently destroys `upload_data.raw_rows`** — the only stored copy of the
  original file (`upload_data.upload_id references uploads(id) on delete cascade`,
  `001_core.sql:242`). After that the data cannot be repaired or re-imported from inside IDRAK at
  all. This is precisely what makes an upload unrepairable in the A2 plan;
- products created by the file survive if used, but branches, employees and categories it created
  are removed by name;
- purchases are removed by ids kept in the run's stats, so a run whose stats are missing leaves its
  purchases behind.

The Arabic docstring on `delete_upload` says "هذا الحذف لا يُتراجع عنه" in the code. **The user never
sees it.**

**Where:** `api/app/routers/data.py:1535` (undo), `:1589` (delete upload); UI under
`web/app/[locale]/app/data/`.

**Suggested fix:** before undo or delete, show counts of what will be removed, unlinked and lost —
in particular "N invoices will lose their customer" and "the original file rows will be deleted and
cannot be recovered" — and require confirmation naming the file.

## Why these are registered rather than fixed

BUG-UNDO-001 and 002 are both *integrity* changes: one refuses a delete that currently succeeds,
the other adds a constraint that existing data may already violate. Either could fail at deploy
time against real data, so both need the Phase A measurements first — metrics 60–62 for the
constraint, 70–78 for the customer links. That is the same gate the A1/A2 repair waits on.
