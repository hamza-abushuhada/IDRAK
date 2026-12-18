# 02 — Financial accuracy: independent computation vs IDRAK

Organization under test: **semifinal** (https://idrak.online)
Dataset: `IDRAK_Full_Synthetic_Dataset_2026` (seed 12092026, 2025-09-01 → 2026-12-16)
Baseline: `compute_expected.py` — stdlib `csv` + `Decimal`, no IDRAK code, no `float`.
Platform figures read from the UI on 2026-12-18 with the period set to 1 Sept 2025 – 16 Dec 2026.

## 1. Method

- Every money field parsed as `Decimal`; totals quantized to 3 dp (fils) with `ROUND_HALF_UP`.
- Line gross = `quantity × unit_price`.
- `discount` is **always a percentage string** (e.g. `3%`): 7,091 of 76,818 lines carry one,
  0 lines carry an absolute amount. Line discount = `line_gross × pct / 100`, **rounded per line**
  (this is what reproduces the manifest exactly — see below).
- Line cost = `quantity × cost` using the cost **recorded on that invoice line** (historical cost).
- Returns: negative quantities, taken as positive magnitude.

### Rounding policy that reconciles the manifest

| Discount total | Value (JOD) |
|---|---|
| Unrounded per-line, rounded once at the end | 1710.619 |
| Rounded per line, then summed | **1710.740** |
| `EXPECTED_RESULTS.json` | **1710.740** |

The dataset rounds per line. My baseline adopts that, and then **every** manifest figure
reproduces exactly. The 0.121 JOD band is the tolerance for judging IDRAK.

## 2. The manifest is trustworthy

All nine monetary figures and all five record counts in `EXPECTED_RESULTS.json` were reproduced
independently. Any deviation IDRAK shows is IDRAK's, not the dataset's.

## 3. Headline comparison

| Measure | Independent (JOD) | IDRAK (JOD) | Δ (JOD) | Verdict |
|---|---|---|---|---|
| Sales invoices | 24,000 | 24,000 | 0 | ✅ |
| Sales lines | 76,818 | 76,818 | 0 | ✅ |
| Gross sales before discount, ex-tax | 490,389.928 | — (not surfaced) | — | n/a |
| **Gross sales after discount** | **488,679.188** | **488,679** | **0** | ✅ exact |
| **Discounts** | **1,710.740** | **1,711** | **0** (rounding) | ✅ exact |
| **Returns** | **5,278.638** | **5,279** / 5278.638 at import | **0** | ✅ exact |
| **Net sales (after discount + returns)** | **483,400.550** | **483,401** | **0** | ✅ exact |
| Return documents | 950 | 950 | 0 | ✅ |
| **Tax on sales** | **27,430.489** | **0.000** | **−27,430.489** | ❌ **BUG-02** |
| Historical cost of sold items | 370,012.030 | 370,479 (implied) | +466.97 | ❌ BUG-05 |
| **Gross profit before returns** | **118,667.158** | **118,200** | **−467.158** | ❌ **BUG-05** |
| **Gross profit net of returns** | **117,347.890** | **116,910** | **−437.890** | ❌ **BUG-05** |
| Margin (net) | 24.27 % | 24.2 % | −0.07 pp | consequence of the above |
| Average basket | 20.362 | 20.362 | 0 | ✅ exact |
| Items per receipt | 4.929 | 4.9 | 0 | ✅ |
| Known customers | 1,250 | 1,250 | 0 | ✅ |

**Revenue is exactly right. Profit is not, and tax is gone.**

## 4. The three financial defects, with arithmetic

### 4.1 Tax is dropped entirely (BUG-02)

The source carries **27,430.489 JOD of tax on 16,188 of 24,000 invoices**. The column is mapped
and ingested (confirmed on the mapping screen), yet every invoice reads `Tax (incl.) JD 0.000`.

| Invoice | Source tax | IDRAK shows | Evidence |
|---|---|---|---|
| SALE-009759 | 0.579 | **JD 0.000** | `evidence/20-...jpg` |
| SALE-001301 | 1.061 | **JD 0.000** | `evidence/21-...jpg` |

No page anywhere in the product surfaces a tax figure. This is the exact defect
`README_AR.md` predicted ("نسخة الكود المرجعية كانت تسقط Tax أثناء الاستيراد").

### 4.2 Invoice gross profit ignores the line discount (BUG-04)

Reproduced deterministically on two invoices. IDRAK's "Gross profit on this invoice" equals
**gross before discount − cost**, i.e. the discount is subtracted from revenue but not from profit.

**SALE-009759** — 3 lines, 16 Dec 2026, عمان - وسط البلد

| Field | Source / correct | IDRAK | Δ |
|---|---|---|---|
| Subtotal | 35.272 | JD 35.272 | ✅ |
| Discount | 3.175 | JD 3.175 | ✅ |
| Total | 32.097 | JD 32.097 | ✅ |
| Tax | 0.579 | JD 0.000 | ❌ |
| Cost of lines | 25.931 | — | — |
| **Gross profit** | **6.166** (32.097 − 25.931) | **JD 9.341** | **+3.175 = exactly the discount** |

**SALE-001301** — 1 line, 16 Dec 2026, عمان - وسط البلد

| Field | Source / correct | IDRAK | Δ |
|---|---|---|---|
| Subtotal | 6.980 | JD 6.980 | ✅ |
| Discount | 0.349 | JD 0.349 | ✅ |
| Total | 6.631 | JD 6.631 | ✅ |
| Tax | 1.061 | JD 0.000 | ❌ |
| **Gross profit** | **1.461** | **JD 1.810** | **+0.349 = exactly the discount** |

In both cases the error equals the discount to the fil. Note that the **aggregate** dashboard
figure *does* subtract discounts — so the invoice drawer and the dashboard use different profit
formulas. Two code paths, two answers.

### 4.3 Cost basis: historical vs current (BUG-05 / BUG-06)

**19 SKUs** have more than one unit cost across their sale lines. The entire cost discrepancy
lives in those 19; single-cost SKUs contribute exactly 0.000.

Hypotheses tested against IDRAK's implied COGS of 370,479 (mine: 370,012.030, Δ **+467.158**):

| Cost rule applied to the 19 multi-cost SKUs | COGS delta vs historical |
|---|---|
| Historical line cost (correct) | 0.000 |
| Current / master-file cost | +2,178.112 |
| Quantity-weighted average cost | 0.000 |
| Simple average of distinct costs | +366.053 |
| Minimum / earliest cost | −1,446.006 |
| Maximum cost | +2,178.112 |
| **IDRAK (observed)** | **+467.158** |

**No single cost rule reproduces IDRAK's number — because two errors are moving at once.**
Resolved in [07-root-cause-analysis.md](07-root-cause-analysis.md): IDRAK uses the catalogue cost
(**−2,178.112**) *and* adds the discount back into profit (**+1,710.740**), which partly cancel.
Reconstruction: 118,667.158 + 1,710.740 − 2,178.112 = **118,199.786**, against a displayed
**118,200**. Exact.

> **Correction:** gross profit net of returns is **117,348.015**, not the 117,347.890 stated
> above; the 0.125 was my own rounding of the returns cost. IDRAK's error is **−438.456**.

**At product level the rule is unambiguous and wrong.** Products & stock shows price/cost from the
catalogue, not what was realised:

| SKU-00022 لبن زبادي 500 غ - الواحة | Value |
|---|---|
| Units sold | 1,279 — **770 at cost 4.058, 509 at cost 4.545** |
| Net revenue | 7,827.880 |
| **True realised margin** | **30.53 %** |
| Margin using current cost 4.545 | 25.74 % |
| **IDRAK displays** | **25.9 %** (= catalogue margin (6.136−4.545)/6.136 = 25.93 %) |

IDRAK understates the realised margin on this top-10 seller by **4.6 percentage points**. For any
product whose cost rose during the period, the merchant is shown a pessimistic margin; if cost
fell, they would be shown an optimistic one.

## 5. Breakdowns that reconcile exactly

### By branch — all four exact

| Branch | Independent net of returns | IDRAK | Δ |
|---|---|---|---|
| الزرقاء - السوق | 122,868.463 | JD 122,868 | 0 |
| إربد - الحي الشرقي | 121,143.041 | JD 121,143 | 0 |
| عمان - خلدا | 120,537.309 | JD 120,537 | 0 |
| عمان - وسط البلد | 118,851.857 | JD 118,852 | 0 |

Branch invoice counts (6,005 / 6,075 / 5,991 / 5,929) also match exactly and sum to 24,000.

### By payment method — receipt counts exact

| Method | Independent receipts | IDRAK receipts |
|---|---|---|
| Cash | 13,739 | 13,739 ✅ |
| Card | 6,219 | 6,219 ✅ |
| CliQ | 2,623 | 2,623 ✅ |
| E-wallet | 1,419 | 1,419 ✅ |

### Cashier discount rate — the seeded anomaly, correctly found

| Cashier (last 90 days) | Gross | Discounts | Rate |
|---|---|---|---|
| **كاشير 1-05 أحمد** | 4,621.911 | 298.451 | **6.46 %** |
| All others combined | — | — | **0.29 %** |

IDRAK reports *"كاشير 1-05 أحمد (عمان - وسط البلد) gives 6.4% discounts vs 0.3% for others"* —
**correct cashier, correct branch, correct rates.** The Employees page independently flags the
same person at 6.75 %. This is the single best-performing analytic in the product.

### Goal progress — exact

Test goal: إربد - الحي الشرقي, December 2026, target JD 7,500.
IDRAK: **JD 3,861**. Independent: gross 3,934.336 − discounts 7.091 − returns 65.805 =
**3,861.440**. ✅ Exact, and correctly net of both discounts and returns.

### Loss-making products — exact

Exactly **3** SKUs sold below historical cost over the period (SKU-00007 −276.714,
SKU-00074 −260.320, SKU-00130 −23.799). IDRAK's "Selling below cost" filter and Money Leaks both
report **3**. ✅

### Returns by branch

| Branch | Independent returns |
|---|---|
| عمان - خلدا | 1,508.072 |
| الزرقاء - السوق | 1,340.002 |
| إربد - الحي الشرقي | 1,308.288 |
| عمان - وسط البلد | 1,122.276 |

Consistent with the per-branch net figures above, which all reconcile.

## 6. "Last 30 days" is not one period

Four pages report four different revenues for the same named window. The cause is the anchor date:

| Page | Figure shown | Independent match | Window used |
|---|---|---|---|
| Dashboard | Gross JD 28,208 / net 27.9K | **28,207.955** | 19 Nov → 16 Dec (anchored to today = 18 Dec) |
| Branches | JD 27,861 (sum of 4) | 28,207.955 − returns | same as Dashboard |
| Employees | JD 30.1K | **30,113.577** | **17 Nov** → 16 Dec (anchored to last data date = 16 Dec) |
| Forecast | JD 30.1K | **30,113.577** | same as Employees |
| Price simulator | JD 29,943 | between the two | a third variant |

Each figure is internally defensible; together they are incoherent. Transaction counts disagree
the same way: Branches 1,392 vs Employees 1,491 for "the last 30 days". See BUG-08.

## 7. Verdict

| Area | Status |
|---|---|
| Revenue, discounts, returns, counts, branches, payments, baskets | **Correct to the fil** |
| Invoice-level subtotal / discount / total | **Correct to the fil** |
| Seeded business scenarios (cashier, loss-makers, pairs, segments, goals) | **Correctly detected** |
| **Tax** | **Lost — 27,430.489 JOD** |
| **Gross profit (aggregate)** | **−437.890 JOD understated** |
| **Gross profit (per invoice)** | **Overstated by the discount, every discounted invoice** |
| **Product margin** | **Catalogue margin, not realised margin** |
| Period consistency | Four definitions of "last 30 days" |

A merchant reading this instance would get the right revenue and the wrong profit, and would have
no tax figure at all to give an accountant.
