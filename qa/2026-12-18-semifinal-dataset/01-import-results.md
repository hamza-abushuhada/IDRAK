# 01 — Import results

Organization: **semifinal** · https://idrak.online · dataset `IDRAK_Full_Synthetic_Dataset_2026`
Run date: 2026-12-18 · browser: Claude in-app browser pane, real UI, one file at a time

## Safety preconditions verified before any import

| Check | Result | Evidence |
|---|---|---|
| Signed in to the right org | `semifinal` · Owner · 4 branches, shown in the sidebar | — |
| No real POS integration | IDRAK Connect → **"No systems connected yet"** | `evidence/00a-pos-isolation-no-systems-connected.jpg` |
| Org isolated from `central` | never navigated to another org; org switcher untouched | — |
| Files 01/02 already imported, not repeated | Upload history shows both as **Imported** | `evidence/00b-upload-history-files-01-02-imported.jpg` |

Nothing was imported into any other organization. No code, env var, API key, migration or deploy
was touched. No email, WhatsApp or payment was sent.

## Previously imported — verified, not repeated

| File | Type | Rows | Health | Status |
|---|---|---|---|---|
| `01_customers.csv` | Customers | 1,250 | 97 → 97 | Imported |
| `02_products_stock.csv` | Products | 960 | 97 → 97 | Imported |

Carried-over observations re-checked after the sales import:

| Earlier observation | Status now |
|---|---|
| Product categories render as an empty dash | **No longer reproducing** — all 12 categories render correctly on Products, Dashboard and Forecast |
| Dead stock showed all 240 items | **Resolved and correct** — now 20, which equals 16 SKUs unsold in 30 days + 4 never sold |
| Low stock showed 0 | **Still 0 — confirmed bug**, see BUG-07 |
| Merged-values rejection state may not persist across tabs | Not re-testable: no merge proposals arose on any of files 03–12 (0 merges throughout) |

## Per-file import log

Every file: detected type, 1:1 column mapping, business type, clean scan, review, apply.
**Expected** = independently computed with `compute_expected.py` from the CSV, before importing.

| # | File | Detected type | Rows detected | Business type | Fixes | Merges | Dup/empty | Needs eye | Imported | Expected | Verdict |
|---|---|---|---|---|---|---|---|---|---|---|---|
| 03 | `03_sales_part_01.csv` | Sales transactions | 10,290 | Supermarket (74%) | 0 | 0 | 0 | 0 | 3,213 sales / 10,290 lines | 3,213 / 10,290 | ✅ exact |
| 04 | `04_sales_part_02.csv` | Sales transactions | 10,323 | Supermarket (74%) | 0 | 0 | 0 | 0 | 3,196 / 10,323 | 3,196 / 10,323 | ✅ exact |
| 05 | `05_sales_part_03.csv` | Sales transactions | 9,662 | Supermarket (74%) | 0 | 0 | 0 | 0 | 3,028 / 9,662 | 3,028 / 9,662 | ✅ exact |
| 06 | `06_sales_part_04.csv` | Sales transactions | 9,958 | **"General trade — couldn't tell"**, corrected to Supermarket | 0 | 0 | 0 | 0 | 3,129 / 9,958 | 3,129 / 9,958 | ✅ exact (see BUG-10) |
| 07 | `07_sales_part_05.csv` | Sales transactions | 9,868 | Supermarket (74%) | 0 | 0 | 0 | 0 | 3,036 / 9,868 | 3,036 / 9,868 | ✅ exact |
| 08 | `08_sales_part_06.csv` | Sales transactions | 9,725 | **"General trade — couldn't tell"**, corrected to Supermarket | 0 | 0 | 0 | 0 | 3,053 / 9,725 | 3,053 / 9,725 | ✅ exact (see BUG-10) |
| 09 | `09_sales_part_07.csv` | Sales transactions | 9,628 | Supermarket (74%) | 0 | 0 | 0 | 0 | 3,056 / 9,628 | 3,056 / 9,628 | ✅ exact |
| 10 | `10_sales_part_08.csv` | Sales transactions | 7,364 | Supermarket (74%) | 0 | 0 | 0 | 0 | 2,289 / 7,364 | 2,289 / 7,364 | ✅ exact |
| 11 | `11_returns.csv` | Sales transactions | 950 | Supermarket (74%) | 0 | 0 | 0 | **950** | **950 return invoices, JD 5,278.638** | 950 / JD 5,278.638 | ✅ exact |
| 12 | `12_purchases.csv` | **Supplier purchases** (confirmation required) | 10,046 | Supermarket (74%) | 0 | 0 | 0 | 0 | 4,100 invoices / 10,046 lines / "436 products updated" | 4,100 / 10,046 | ✅ counts exact (see BUG-11) |

**Totals: 24,000 sales invoices · 76,818 sale lines · 950 returns · 4,100 purchase invoices ·
10,046 purchase lines — every number matches the independent computation exactly. Zero rows
were silently dropped across all ten files.**

### Column mapping

All 18 sales/returns columns mapped 1:1 on every file, and all 12 purchase columns:

`invoice_number→Invoice number · date→Date · sale_time→Time of sale · branch→Branch ·
cashier→Cashier · product→Product · sku→SKU · barcode→Barcode · category→Category ·
quantity→Quantity · unit_price→Unit price · cost→Cost · total→Total · discount→Discount ·
tax→Tax · payment_method→Payment method · customer_name→Customer name · phone→Phone`

The UTF-8 BOM did **not** break the first column's detection. Arabic values in English-named
columns mapped without a single correction. From file 04 onward mappings were reused as
"Learned from your last file" / "Your saved mapping".

**`tax` and `discount` were both mapped and ingested** — so the tax loss documented in BUG-02 is
not a mapping failure; the value is read and then discarded downstream.

### Proposed edits accepted / rejected

**Across all ten files IDRAK proposed zero fixes and zero value merges**, so there was nothing to
accept or reject. The 9 wrong merge groups rejected during the earlier `02_products_stock.csv`
import did not recur — no merge was proposed against different SKUs or barcodes on any file.

### Warnings and excluded rows

| File | Warning | Handling |
|---|---|---|
| 11_returns.csv | "⚠ Negative quantities (returns?) · 950 — Idrak won't guess these" | Reviewed, then imported. IDRAK did in fact classify all 950 correctly as returns and reported "950 return invoices imported as returns (5278.638 JD)". The warning is informational, not a rejection — but it contradicts the outcome (BUG-12). |
| 12_purchases.csv | "Idrak thinks this is a Supplier purchases file, but isn't sure. Confirm or choose its type before cleaning." | **Good behaviour.** The Clean button stayed disabled until confirmed. This is exactly the misclassification the README warns about, and IDRAK guards against it. |
| 03, 09, 10 | Validity scored 99/100 while "Needs your eye" listed 0 items | Nothing surfaced to explain the lost point (BUG-13) |

**No rows were excluded or skipped on any file.** Data Health scores: 99.4–100.

## Deviation from README ordering — resolved

`README_AR.md` step 5 places `12_purchases.csv` **before** the sales files. The testing brief
asked for sales → returns → purchases. I followed the brief and recorded the deviation.

**Outcome: the ordering did not affect sales revenue.** Net sales, discounts, returns and all
branch figures reconcile exactly to the fil regardless. The financial comparison is anchored on
the `cost` column carried on each sale line, which is independent of purchase-document order.

However, importing purchases last **did** have one consequence worth recording: the purchases
import reported "436 products updated", i.e. it rewrote product cost/stock after the sales were
already in. The product-level margin figures now use those updated costs rather than the costs
actually realised on the historical sale lines (BUG-06). Importing purchases first, as the README
directs, would most likely produce the same defect — the cause is the cost model, not the order —
but this was not separately re-tested, and re-importing to test it would have breached the
"no file imported twice" constraint.

## Excluded by design

`optional_diagnostics/` (`repeat_sales_to_test_dedup.csv`, `missing_branch.csv`) was **not**
imported: re-importing the same invoices conflicts with the "no file imported twice" rule and
would contaminate the financial baseline. The known duplicate-handling and missing-branch
behaviours therefore remain untested in this run.
