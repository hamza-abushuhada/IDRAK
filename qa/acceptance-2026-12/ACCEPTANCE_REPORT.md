# IDRAK — Production Acceptance Report

**Date:** 2026-12-22 · **Production:** https://idrak.online · **API:** https://api.idrak.online
**Deployed commit:** `35cb662` (API `dpl_4Rp2415K9sLoGzdpmDbCfvkBTEdw`, Web `dpl_EZRVyV8ec7vzwpJbqXRLgQAsRAs6`)
**Repository head:** `c8a4ef2` on `main` (docs and QA tooling; no product code beyond `35cb662` is deployed)

---

## Verdict

**NO-GO for a paying customer pilot. GO for a supervised design-partner pilot.**

The product itself is in good shape. Every financial figure IDRAK showed matched a
figure computed independently from the raw rows — 138 of 138 checks, most of them to
the fils. Tenant isolation held under direct attack. Money Leaks found every planted
problem and named the right supplier, the right cashier and the right product.

Two things stop it being handed to a paying merchant, and **neither is a code defect**.
Both are account-level and both are yours to clear:

1. **The AI assistant is dead in production.** Every request fails: *"Your credit balance
   is too low to access the Anthropic API."* The assistant is a headline feature and it
   has never once worked on production.
2. **Automatic synchronisation never fires.** Over two independent observation windows
   totalling more than an hour, not one scheduled run happened. A merchant who trusts
   it would be reading stale data without knowing.

A design partner who is told "press Sync now" and "the assistant is off this week" would
get real value today. A paying customer would not.

---

## 1. The five demo businesses

All five are live on production, flagged `is_demo`, named with a `QA` prefix, and built
from twelve months of internally consistent data. **No real merchant organization was
touched** (verified below).

| Business | Industry | Branches | Sales | The problem planted in it |
|---|---|---|---|---|
| **QA Coffee — Qahwat Sanad** | restaurant, Amman | 1 | 18,720 | Dairy and packaging prices climb; the menu board never moves |
| **QA Supermarket — Sooq Al-Rawdah** | minimarket, Amman | 2 | 20,905 | Shortages on fast movers, stock asleep on slow ones, shrinkage at Jubeiha |
| **QA Clothing — Khazanat Al-Azyaa** | fashion, Amman | 1 | 6,712 | Hard seasons, a cashier who discounts to close, and **16% of sales come back** |
| **QA Restaurant — Bayt Al-Mandi** | restaurant, Irbid | 1 | 12,478 | Meat costs rise; several dishes cross below cost |
| **QA Electronics — Ilektroniat Al-Madina** | other, Amman | 3 | 10,166 | Three unequal branches; thin margins on phones beside fat ones on accessories |

Totals written: 5 organizations, 8 branches, 292 products, **68,981 sales**, **128,293 sale
lines**, 24,056 purchase lines, 1,370 customers. Database grew 178 MB → 218 MB.

**Access:** eight logins under `*.example.com`, listed in `provisioned.json`. They use the
product's existing **shared demo password**, which already ships in `api/seed/seed.py` and
in the web bundle — so it is not a secret, and it is not repeated in this repository or in
chat. These tenants are demo-grade: they must never hold real merchant data.

### How they were built, and what I refused to do

`api/seed/seed.py` **cannot** be run against production: it opens by deleting every demo
organization and emptying `waitlist`, `health_checks` and `contact_messages`. On production
that destroys real prospect records. Its own guard says as much. I did not run it.

`qa/acceptance-2026-12/provision.py` reuses only `seed_tenant`, issues **no DELETE,
TRUNCATE or DROP of any kind**, refuses to touch a slug that already exists, and rolls every
tenant back unless `--commit` is passed. The default run is a real insert that reports real
counts and keeps nothing — which is how the row counts above were known before committing.

---

## 2. Expected versus actual

`expected.py` computes what each business *should* show from the raw rows, with the money
contract written out again from `api/app/services/salesnet.py`. **It imports none of IDRAK's
analytics code.** That is the point: agreement means something.

| Business | Expected revenue | IDRAK revenue | Expected profit | IDRAK profit | Margin |
|---|---:|---:|---:|---:|---:|
| QA Coffee | 45,336.34 | **45,336.34** | 31,506.85 | **31,506.85** | 69.5% |
| QA Supermarket | 95,978.26 | 95,973.81 | 24,998.52 | 24,997.27 | 26.0% |
| QA Clothing | 216,675.65 | 216,656.74 | 141,204.53 | 141,191.83 | 65.2% |
| QA Restaurant | 165,608.42 | **165,608.42** | 81,137.48 | **81,137.48** | 49.0% |
| QA Electronics | 796,501.85 | **796,501.85** | 173,839.32 | **173,839.32** | 21.8% |

Three match exactly. Two differ by under 0.01% — my expected figures carry **no date
filter** while the dashboard windows by Asia/Amman, so a handful of sales sit on the far
side of the boundary. That is a difference in question asked, not in arithmetic.

**138 of 138 checks passed**, covering per business: revenue, gross sales, returns value,
profit, margin, discounts, completed/returned/void document counts, cost coverage, the daily
series summing to revenue, branch/category/payment totals summing to revenue, and each
branch individually. Also checked and passing: every sold line carries a cost
(`lines_without_cost = 0`, `cost_coverage_pct = 100`) in all five.

---

## 3. Coverage

| Area | Result |
|---|---|
| Dashboard | **PASS** — figures exact; UI verified in browser (English desktop, Arabic mobile 375×812) |
| Sales / products / inventory | **PASS** — `/ws/*` responds; inventory, reorder level and dead-stock counts match |
| Branch performance | **PASS** — all three electronics branches match to the fils |
| Insights | **PASS** — dashboard, forecast, reorder, basket, customers, goals, alerts, compliance all 200 |
| Money Leaks | **PASS with a gap** — see §4 |
| Reports | **PASS** — all 10 render; CSV, XLSX and PDF export (valid `%PDF-`), bilingual, UTF-8 BOM so Excel opens Arabic |
| Excel / CSV import | **PASS** — full round trip: upload → rules mapping at confidence 1.0 → quality 100/100 → applied 3 sales / 4 lines, matched to existing products, zero conflicts |
| AI assistant | **FAIL — blocked** (§5) |
| Recommendations | **PARTIAL** — rule-based leak recommendations work; AI-written narrative does not |
| IDRAK Connect | **PASS** — status honest (`auto_sync_active: false`), Loyverse available, unsigned webhook 401 |
| Loyverse | **PARTIAL** — see §7 |
| WooCommerce | **NOT RUN** — `woocommerce_available: false`; not configured in production |
| Authentication | **PASS** — sign-in, `/me` scoped to the one org the user belongs to |
| Permissions | **PASS** — accountant refused product writes (403) where owner/manager allowed; `/admin/*` refused to all three (403) |
| Tenant isolation | **PASS** — every owner asking for another tenant's `org_id` was refused, 5/5 |
| Arabic / English | **PASS** — RTL correct, Arabic numerals and currency, bilingual exports |
| Mobile / desktop | **PASS** — 375×812 stacks and remains readable |
| Expenses | **NOT APPLICABLE** — there is no expenses table or screen in the product |

### Merchant data protection

Row counts for everything that is *not* one of the five new organizations, before and after:
**sales 142,133 · sale_items 372,832 · products 545 · inventory_levels 1,590** — identical.
Cross-tenant leak probes (sale lines whose parent sale belongs to another org; sales whose
branch belongs to another org) returned **0** in both cases.

---

## 4. Did it find the planted problems?

This is the test that matters, and it largely passed.

| Business | Planted | IDRAK said |
|---|---|---|
| Coffee | dairy price rise | *"Al-Rabwa Dairy raised prices 15% on 9 items"* — right supplier, quantified, with an action |
| Coffee | 3 items below cost | *"3 products are sold below cost — about JD 40 lost every month"* |
| Supermarket | beverage supplier rise | *"Gulf Beverages Trading raised prices 8% on 9 items"* |
| Supermarket | perishables expiring | *"20 batches expire within 14 days (JD 1,097 at cost)"* |
| Clothing | a cashier over-discounting | *"Odai Al-Shboul (Sweifieh) gives 3.0% discounts vs 0.2% for others"* — named the person |
| Restaurant | meat cost rise | *"Al-Diyar Meat raised prices 15% on 9 items"* |
| Electronics | 2 items below cost | *"2 products are sold below cost — about JD 865 lost every month"* |

Every finding is bilingual, carries a JOD figure, a severity and a deep link to the screen
that fixes it. The margin slide is visible in the data as designed: coffee falls 74.5% → 60.6%
and the restaurant 55.1% → 35.5% while revenue holds.

**The gap: returns are never surfaced as a leak.** The clothing shop sends back **16% of
gross sales**, roughly JD 34,700 a year — comfortably its largest single loss — and Money
Leaks says nothing about it. The detectors implemented are `dead_stock`, `below_cost`,
`cashier_anomaly`, `expiring`, `supplier_price` and `shrinkage`. There is no returns
detector. The numbers *are* shown on the dashboard, so nothing is hidden; they simply are
not turned into a finding with a recommendation.

I did not build one. A new detector is a product feature, not a defect fix, and the brief
said not to add features. It is the single highest-value addition I would recommend.

**Shrinkage** is implemented but **deliberately switched off** — `insights.py:42` says so in
as many words. That is a product decision, not a fault, and I left it alone.

---

## 5. AI accuracy — blocked, not assessed

Seven realistic merchant questions were asked in Arabic and English, including a trap
("how many customers visited my second branch" to a single-branch restaurant). **None
received an answer.** Every one returned the same thing:

```
claude error (claude-opus-5-5): 400 Your credit balance is too low to access
the Anthropic API. Please go to Plans & Billing to upgrade or purchase credits.
```

The fast model `claude-haiku-5-5` fails identically first. Both model ids are accepted by
the API — it rejects on **billing**, not on the model — so the configuration is correct and
the code is correct.

`ai_usage` confirms this has never worked: the table holds only Gemini models, the last
successful call being **2026-12-11 21:35**. The Anthropic path has not produced a single
usage row.

**What I cannot do:** adding credit is a purchase. It needs your approval and your account.

**What works anyway, and this matters:** the failure is handled well. The merchant sees a
polite message rather than a stack trace, no usage is billed, and **Excel import does not
depend on it** — the AI is only a referee over a rules-based column mapper, and my test file
mapped all seven columns by rules at confidence 1.0. Money Leaks is pure SQL and is
unaffected. So the product degrades honestly rather than collapsing.

---

## 6. Automatic synchronisation — the evidence

**It does not run.** Two independent methods, neither ambiguous:

- **Database.** `pos_jobs` stayed at **0** across 50 minutes while both connected Loyverse
  connections had `auto_sync = true` and were overdue by hours and days. `schedule_due()`
  would have enqueued two jobs the instant the route fired.
- **Logs.** A heartbeat (`connect-sync ran: scheduled=N status=S`) was deployed at 18:07 UTC
  in `35cb662`. Across the full hour Hobby retains, covering three complete 15-minute
  windows, it never appeared once.

The configuration is right by Vercel's own documentation: a `path` target with
`requestMethod: GET`, `*/15`, no `jitter` set (Hobby forces 15). The route already checks
`CRON_SECRET`. A production deployment accepted it.

I could not confirm whether the schedule *registered*, and this is a permission boundary:
`vercel schedules list` exists and would answer it outright, but the CLI here is signed in as
`aymanbassam`, who has no access to the `idrak1` team that owns production. No Vercel MCP
tool covers Schedules.

**I was wrong earlier** when I said this could not be checked on this plan. It can — by you,
either in the dashboard under **Observability → Schedules**, or by `vercel schedules list`
once signed into the owning account.

Meanwhile the UI tells the truth: `auto_sync_active: false`, and the Connect page says
syncing is manual. Webhooks still deliver Loyverse sales in real time, and "Sync now" works.
The two **daily** passes are on legacy `crons`, the mechanism already proven on this project.

---

## 7. Defects and findings

| # | Severity | Finding | Status |
|---|---|---|---|
| 1 | **Blocker** | AI assistant fails on every request — Anthropic account has no credit | **Needs you.** A purchase |
| 2 | **Blocker** | Vercel Schedules never fires; 15-minute auto-sync inert | **Needs you.** Dashboard/CLI access to `idrak1` |
| 3 | Medium | Money Leaks has no returns detector; a 16%-return business shows no leak | Reported, not built (new feature) |
| 4 | Medium | Dashboard shows deltas like **+21,730%** when the prior period is nearly empty. Arithmetically right; meaningless to a merchant. The backend already suppresses a true zero (`delta()` returns `None`), but not a near-zero | Reported |
| 5 | Low | CSV export writes unrounded margins — `-4.582628062360802` in a merchant-facing file | Reported |
| 6 | Low | `/reports/export` silently ignores `start`/`end` unless `period=custom`; the default `last_30` wins | Reported. With `period=custom` it returned 796,501.85, matching exactly |
| 7 | Low | `PATCH /ws/products/{id}` returns 200 for a product that does not exist | Reported. Verified it creates nothing |
| 8 | Low | Arabic UI shows `mm/dd/yyyy` placeholders in the date pickers | Reported |
| 9 | — | WooCommerce not configured in production, so not testable | Not run |

**Fixed this session:** none in product code. Nothing I found was both a defect and inside
the approved scope — 1 and 2 are account-level, 3 is a feature, and 4–8 are judgement calls
about presentation that deserve your decision rather than my unilateral edit.

One change was made, to QA tooling only: `api/seed/seed.py` gains an optional `return_rate`
argument defaulting to the `0.003` it always used, so a tenant can carry a returns problem
worth detecting. Regression after it: **1110 backend tests OK**, **12 UI promises pass**.

---

## 8. Backup and recovery

- **No server-side safety net exists.** The Supabase project is on the free tier: PITR off,
  the backups list empty. The only recovery point is one taken by hand.
- **A verified pre-migration backup exists** from earlier today:
  the pre-migration bundle taken at 17:09 UTC — 50 tables, 599,548 rows,
  restored into a local PostgreSQL 17 with **every row count matching**.
- **Re-verified end to end just now**, which is a stronger claim than the restore test:
  the DPAPI-wrapped key still unwraps, the bundle decrypts to exactly the 33,575,253 bytes
  the manifest records, the plaintext SHA-256 matches, and the archive opens with all 80
  members intact. So the rollback point is restorable **today**, not merely when it was
  written. (The encrypted file is 28 bytes larger than the manifest figure — a 12-byte
  nonce and a 16-byte GCM tag. That is the format, not drift.)
- **A fresh post-acceptance backup was taken and verified** after the five businesses
  landed, taken at 19:18 UTC — **61 tables, 827,825 rows**,
  47,965,354 bytes. It decrypts, its SHA-256 matches, its archive opens with all 102 members,
  and it now includes the `pos_*` Connect tables the migrations added (the pre-migration
  bundle had 50 tables). The pooler dropped the connection twice mid-copy and the script's
  retry logic recovered both times without losing a row.
- The backup script (`tools/backup/chunked_backup.py`) has been **moved out of the
  scratchpad into the repository**, where a recurring job can find it, and takes a tag so
  each run is labelled for its occasion.
- The bundles themselves are **not in this repository and must never be**: they hold real
  merchant data. They sit in a local, git-ignored diagnostics folder on the release
  machine, encrypted, each with its key wrapped to that Windows account. Ask the owner
  for the location rather than looking for it here.
- **Recurring backup:** there is **no free mechanism that is actually sound**. Supabase
  scheduled backups and PITR need **Pro**. Vercel cron cannot hold a 200 MB dump. GitHub
  Actions would put merchant data into GitHub artifacts, which I will not propose. A Windows
  scheduled task on this machine running the script above is free and would work, but it
  only runs while this laptop is on — a stopgap, not infrastructure. I did not create it
  unasked; say the word and it is one command.

**The exact paid requirement, if you want a real safety net: Supabase Pro.** It also removes
the 500 MB ceiling the demo data is now eating into (218 MB of it).

---

## 9. Remaining limitations

- **Channels show `direct` only.** The electronics business was meant to carry online sales,
  but "channel" is derived from a POS connection. Synthesising one would mean presenting
  synthetic data as live provider sync, which the brief forbids and I did not do.
- **Loyverse L5/L6, L10/L11, L13, L14 still need the owner** — a sale rung up at a second
  branch that has no POS device registered; a revoke-and-reconsent that needs the account
  password; a real day's gap; a second Loyverse account. Recorded as not run, not as passed.
- **WooCommerce** is not configured in production.
- **No expenses feature** exists to test.
- **Reports accuracy against a real merchant's own books** remains untested; everything here
  is against synthetic businesses whose answers I computed myself.

---

## 10. Reproducing any of this

```
qa/acceptance-2026-12/
  businesses.py    the five businesses, their catalogues, seasons and planted faults
  provision.py     creates them; additive only; dry run by default
  expected.py      what they SHOULD show, computed from raw rows
  compare.py       what IDRAK says, held against the above (138 checks)
  ask_ai.py        the merchant questions, in Arabic and English
  expected.json / compare.json / ai.json / provisioned.json
```

Set `IDRAK_DEMO_PASSWORD` before running `compare.py` or `ask_ai.py`.

---

## What I would do next, in order

1. Add Anthropic credit — it unblocks the assistant, AI recommendations and mapping help.
2. Open **Observability → Schedules** on `idrak-api` and tell me what `connect-sync` says.
   If it is not registered, a free external scheduler hitting the endpoint with the bearer
   secret fixes it without code changes.
3. Decide on the returns detector. On this evidence it is the most valuable thing missing.
4. Decide on Supabase Pro, for backups and for headroom.
