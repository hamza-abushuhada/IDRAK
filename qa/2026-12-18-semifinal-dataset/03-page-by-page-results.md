# 03 — Page-by-page results

Org **semifinal** · 2026-12-18 · after importing all 12 dataset files.
"Verified" means the figure was checked against an independent computation from the CSVs.

| Page | Data present | Numbers correct | Filters / search | Period comparison | Branch linkage | Cross-page consistency | Verdict |
|---|---|---|---|---|---|---|---|
| Dashboard | Yes | Revenue ✅ exact · **profit ✗** · **tax ✗** | Branch + date range work | vs previous period works | ✅ all 4 branches exact | ✗ 30-day window differs from Employees/Forecast | **Partly correct** |
| Sales | 24,950 invoices (24,000 + 950 returns) ✅ | Invoice subtotal/discount/total ✅ exact · **tax ✗** · **invoice GP ✗** | Branch, status, payment, date, search all present | date range works | ✅ | ✗ tax absent | **Partly correct** |
| Products & stock | 240 products ✅ | Price/cost ✅ · **margin = catalogue, not realised ✗** | Search ✅ · category ✅ · Selling below cost **3 ✅** · Dead stock **20 ✅** · **Low stock 0 ✗** | None — locked to last 30 days | Stock aggregated, not per branch | ✗ Low stock contradicts Alerts (50) and Reorder (40) | **Partly correct** |
| Product detail | — | — | — | — | — | — | **Missing — rows not clickable** |
| Invoice detail (drawer) | Yes | Lines, qty, price, per-line discount, subtotal, total ✅ exact · **tax 0.000 ✗** · **GP ignores discount ✗** | n/a | n/a | ✅ branch, cashier, customer shown | — | **Partly correct** |
| Customers | 1,250 ✅ | Segments sum to 1,250 ✅ · **Lost segment spend JD 0 ✗** | Segment tabs work | 6-month window | Area shown, not branch | mirrors Customer insights | **Partly correct** |
| Customer insights | Yes | **Lost = 96 ✅ exact** · Champions 48 / Loyal 377 unreproducible from stated rules | Segment cards | 180-day window | n/a | duplicates Customers page | **Partly correct** |
| Suppliers | 24 suppliers ✅ | 90-day spend, products per supplier (8/12, summing to 240) ✅ plausible | Sorted by 90-day spend | 90 days only | — | ✅ | **Correct** |
| Employees | 20 of 20 ✅ | **Flags كاشير 1-05 أحمد at 6.75% ✅ correct person** · salaries "—" (expected) | 7/30/90-day toggle works | works | ✅ branch per cashier | ✗ 1,491 txns vs Branches 1,392 | **Partly correct** |
| Branches | 4 ✅ | Revenue ✅ exact for all four · transactions ✅ · discounts ✅ | — | vs previous 30 days | ✅ | ✗ city blank for all 4 | **Correct** |
| Money leaks | Yes | **Cashier ✅ · below-cost 3 ✅ · but "missing stock" JD 997,079 is a false alarm ✗✗** | — | 60–90 day estimates | ✅ per branch | ✗ headline leak > annual revenue | **Seriously wrong** |
| Forecast | Yes | 243.3 units/day plausible; Ramadan/Eid/holidays marked; Ramadan-jump table | Whole shop / category / product selectors | forecast band | — | ✗ uses the 17 Nov 30-day anchor | **Correct** |
| Reorder planner | Yes | 40 items, 8 critical, JD 3,681 at cost; per-branch stock + sell rate + days left | 7/14/21/30-day horizon | — | ✅ **per branch, correct** | ✗ contradicts Products "Low stock 0" | **Correct** |
| Bought together | Yes | **Both seeded pairs found ✅** — lift ×13.17 and ×7.86; independently the top 2 co-occurring pairs by a wide margin (1,122 and 1,589 vs 146 for third) | 30/60/90-day toggle | — | — | ✅ | **Correct** |
| Price simulator | Yes | Baseline revenue 29,943 / GP 7,237 / units 7,285 / margin 24.2% | Shop/category/product, price, cost, promo, elasticity | last 30 days | — | ✗ a third "30 days" figure | **Works, baseline suspect** |
| Goals | Created in test | **JD 3,861 of 7,500 ✅ exact** (net of discounts and returns); pace JD 7,041 | Per branch per month | month-to-date pace | ✅ | ✅ | **Correct** |
| Alerts | Created in test | **Fires correctly; "Now: 50" items at/below reorder** | 5 rule types, above/below, threshold, in-app vs email | — | — | ✗ 50 vs Products' 0 | **Correct (and exposes BUG-07)** |
| Reports | Yes | Net sales ✅ · **GP ✗** · **leak estimate ✗** | 7/30-day + custom range ✅ | 472-day range worked | ✅ | inherits dashboard + leaks defects | **Partly correct** |
| Data hub & cleaning | Yes | Row counts exact on all 10 files; type detection correct; purchases guarded by confirmation | Upload history, cleaning memory | — | — | ✅ | **Correct** |
| E-invoice readiness | Yes | 75/100; 4,659 invoices checked (= sales + returns in 90 days, plausible) | 30/90/180-day | — | — | ✗ **claims "Sales tax calculated correctly per line — Done" while tax is 0** | **Misleading** |
| Settings | Yes | Business/Team/Billing/Audit tabs; 4 branches; tax number empty (explains 75/100) | — | — | ✅ | ✅ | **Correct** |
| Idrak AI | Page loads, org-scoped, suggested prompts | **Not exercised** — would incur paid API calls | — | — | — | — | **Not tested** |
| IDRAK Connect | "No systems connected yet" | n/a | — | — | — | — | **Not tested (by design)** |

## Seeded business scenarios

| Scenario | Expected (independent) | IDRAK | Verdict |
|---|---|---|---|
| Discount-heavy cashier | كاشير 1-05 أحمد, 6.46 % vs 0.29 % (90d) | "6.4% vs 0.3%", same person & branch | ✅ **correct** |
| Products sold below cost | exactly 3 SKUs | 3 | ✅ **correct** |
| Bought-together pairs | 2 seeded pairs, far above all others | both found, top two | ✅ **correct** |
| Dormant / lapsed customers | 96 with no visit in 90 days | Lost = 96 | ✅ count correct, **spend shown as 0 ✗** |
| Loyal customers | repeat buyers present | Champions 48 / Loyal 377 | ⚠ counts not reproducible from the rules printed on the page |
| Dead stock | 16 unsold in 30d + 4 never sold = 20 | 20 | ✅ **correct** |
| Low stock per branch | 50 items at/below reorder | Alerts 50 ✅ · Reorder 40 ✅ · **Products 0 ✗** | ⚠ one page broken |
| Historical cost movement | 19 SKUs with changed cost | not surfaced; margins use current cost | ✗ **the seeded trap caught the product** |
| Seasonality / forecast | 16 months of data to 16 Dec 2026 | forecast + Ramadan/Eid markers render | ✅ plausible (not numerically verified) |
| Returns | 950 docs, JD 5,278.638 | 950, JD 5,278.638 | ✅ **exact** |
| Branch performance | 4 branches, all exact | all 4 exact | ✅ **exact** |
| Supplier comparison | 24 suppliers | 24, ranked by 90-day spend | ✅ |
| Tax | JD 27,430.489 on 16,188 invoices | JD 0.000 everywhere | ✗ **lost** |

## Coverage

**Tested:** all 19 pages named in the brief, plus the invoice drawer, the upload flow end to end,
and two created scenarios (one goal, one alert rule).

**Not tested, and why:**

1. **Idrak AI answers** — sending a prompt would spend Anthropic API credit; the brief forbids
   paid requests. Only the page's load state and scoping were checked.
2. **IDRAK Connect with a live POS** — forbidden; no real Loyverse connection may be touched.
3. **Email / WhatsApp delivery** — the Reports "Email me the weekly digest", Reorder "Send PO by
   email" and the email-notification option on Alerts were deliberately **not** clicked. The alert
   created was in-app only.
4. **Settings → Team, Billing, Audit log** — tabs seen but not exercised; changing org settings
   was out of scope.
5. **"Clear all data"** — never clicked.
6. **Duplicate-import and missing-branch behaviour** — `optional_diagnostics/` excluded by the
   "no file imported twice" rule.
7. **Voids** — the dataset contains none, so void handling is unexercised (all pages correctly
   report 0 voids).
8. **Expiring-items alert and the "Expiring in 14 days" filter** — expiry dates in the data start
   January 2027, outside the 14-day window; nothing to trigger on.
9. **Price simulator scenario maths** — only the baseline was read; elasticity outcomes were not
   independently verified.
10. **Forecast accuracy** — the chart renders and the Ramadan uplift table is plausible, but
    forecast values were not checked against a model of my own.
11. **Product detail pages** — could not be tested: they do not exist.

**Honest coverage estimate: roughly 80 % of what the brief asked for.** Import and financial
accuracy are near-fully covered and independently verified. Analytics pages are covered for data
correctness but not for every filter permutation. The four areas that CSV cannot reach (AI,
Connect, outbound messaging, billing) are genuinely untested, not assumed.
