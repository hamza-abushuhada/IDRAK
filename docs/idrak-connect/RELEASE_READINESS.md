# IDRAK Connect — release readiness

Feature development is frozen at `f04c111` on `feature/idrak-connect-expansion`. This document is
what a human has to do before any of it reaches a merchant, written so that someone who was not in
the implementation can follow it. It records what is still unproven as plainly as what is done.

Nothing in here is a feature. Where a step needs a decision rather than an action, it says so.

---

## 1. Real-platform validation — Loyverse

### 1.1 What you need first

| Thing | Why | Who |
|---|---|---|
| A Loyverse merchant account with at least one store and one POS device | Everything below needs real receipts | Owner |
| A Loyverse developer app, with IDRAK's callback as its redirect URI | OAuth cannot start without one | Owner |
| The ten read scopes granted on that app | A missing scope is reported as unavailable coverage, so you want to see both states | Owner |
| The app's client id and secret in the API's environment | `loyverse_available` is false without them, and the option does not appear | Owner |
| At least two cashiers and two stores, if you can | Employee attribution and branch mapping are only testable with more than one of each | Owner |

The scopes IDRAK requests, in this order, are `MERCHANT_READ STORES_READ RECEIPTS_READ ITEMS_READ
INVENTORY_READ TAXES_READ PAYMENT_TYPES_READ SUPPLIERS_READ CUSTOMERS_READ EMPLOYEES_READ`. All ten
are read-only; IDRAK never asks for a write scope. **Confirm in the Loyverse app console that the
app offers exactly these and no write scope** before the first consent.

### 1.2 Setup, in order

1. Create the developer app and set its redirect URI to the API's Loyverse callback. Record the URI
   you used; a mismatch is the single most common first failure, and it fails at Loyverse's screen,
   not in IDRAK.
2. Put the client id and secret in the API environment. Do not put them in a file in the
   repository, and do not paste them into a ticket.
3. Open IDRAK → Integrations → Connect a new system → Cashier system → Loyverse. You should be sent
   to Loyverse's own consent screen showing your shop's name and the ten permissions.
4. Approve. You should land back in IDRAK with the shop listed and a success message.

### 1.3 Test scenarios and expected results

| # | Do this | Expect |
|---|---|---|
| L1 | Complete the consent | The system appears, state **Connected**, "What this brings in" lists sales, products, stock, cost, customers and staff as available; expenses as not available |
| L2 | Ring up a sale on the POS, wait for the next sync (or press Sync now) | The sale appears in IDRAK with the same total, discount, tax and payment method, to the fils |
| L3 | Ring up a split payment (part cash, part card) | Two payment rows, summing to the receipt total; the sale's own total unchanged |
| L4 | Refund a receipt | A return in IDRAK, with sales and profit reduced accordingly; the original receipt still present |
| L5 | Sell the same item in two stores | Both sales land in the branches the store map names; **no sale lands in a default branch** |
| L6 | Create a store in Loyverse that IDRAK has never seen, then sell in it | A conflict appears in Review, reading "a store with no branch"; **no sale is silently filed elsewhere** |
| L7 | Add an item in Loyverse with a new SKU, then sell it | The product is created or matched; if ambiguous, a conflict in Review, never a guess |
| L8 | Change an item's cost in Loyverse | Past sales keep the cost they were sold at. **If any historical figure moves, stop and report it** |
| L9 | Adjust stock in Loyverse | The stock figure follows, and only for the branch whose authority is that connection |
| L10 | Revoke the app's access in Loyverse | Within one sync the state becomes **Needs reconnection**, with a button that starts consent again; no silent retry loop |
| L11 | Re-grant access | One reconnection restores syncing; no duplicate sales appear for the gap |
| L12 | Delete the IDRAK webhook in Loyverse | The next daily webhook-health pass re-registers or replaces only IDRAK's own hook; **any other hook of the merchant's is untouched** |
| L13 | Stop the POS for a day, then sell again | The daily reconciliation recovers the gap; no receipt is imported twice |
| L14 | Connect a second Loyverse account | Both appear separately, each with its own state and coverage; "Connect another account" is the path |
| L15 | A connection that existed before this expansion (if one exists) | Still syncing on its old scopes; if a scope is missing, the state says Needs reconnection and says which capability is affected |

L15 is the **legacy core-scope assumption** and cannot be tested without a connection created before
Batch 3. If no such connection exists in any environment, say so in writing rather than assuming it.

### 1.4 Evidence to keep

For each scenario: the date, the receipt or item id at the source, the IDRAK figure, and a
screenshot where the figure is on screen. File them under `qa/` as TEST_PLAN §4 requires. A
scenario with no recorded evidence counts as not run.

---

## 2. Real-platform validation — WooCommerce

### 2.1 What you need first

| Thing | Why | Who |
|---|---|---|
| A WooCommerce store on **https**, publicly reachable | The outbound guard refuses http, private addresses and anything that does not resolve publicly | Owner |
| Administrator access to that store | Only an administrator can approve an API key | Owner |
| WooCommerce's REST API reachable at `/wp-json/wc/v3` | IDRAK confirms the store by its unauthenticated API index before sending anyone anywhere | Owner |
| IDRAK's WooCommerce app name, return URL and callback URL in the API environment | `woocommerce_available` is false without them | Owner |
| A test store, not the live shop, for the first pass | A refused callback makes WooCommerce delete the key it just created; better to learn that on a test store | Owner |

### 2.2 Setup, in order

1. Confirm the store answers `https://<shop>/wp-json/wc/v3` in a browser. If it 404s, the REST API
   is disabled or the permalinks are plain — fix that first.
2. In IDRAK → Integrations → Connect a new system → Online store → WooCommerce, enter the shop's
   address exactly as customers use it.
3. You are sent to the shop's own `/wc-auth/v1/authorize` screen. It should name IDRAK and ask for
   **Read** access only. **If it asks for Write or Read/Write, stop: that is a defect, not a
   setting.**
4. Approve as an administrator. The key is posted by the shop to IDRAK's server, never through the
   browser. You return to IDRAK and the shop appears.

### 2.3 Test scenarios and expected results

| # | Do this | Expect |
|---|---|---|
| W1 | Complete the approval | The shop appears, state **Connected**; coverage shows sales and products available, stock **partial**, cost of goods **not available**, with the plain sentence about profit being incomplete |
| W2 | Place an order and mark it paid | The sale appears with the same total, tax and shipping treatment; `cost_known` false on its lines |
| W3 | Open any report with profit | Profit and margin carry the incomplete-cost note naming the share of lines with no recorded cost. **If a report shows profit with no such note, that is a defect** |
| W4 | Place an order and leave it pending or cancelled | **Nothing is imported**: only realised sales count |
| W5 | Refund an order, fully and partially | The refund follows the approved rule; the original order is not rewritten away |
| W6 | Place a tax-inclusive and a tax-exclusive order | Both totals reconcile against the source total; an order that does not reconcile is refused, not imported |
| W7 | Apply a coupon | The discount is deducted once, not twice |
| W8 | Create a product with `manage_stock` on, and one with it off | The tracked product's stock follows; the untracked one shows as unavailable, **never as zero** |
| W9 | Create a variable product and order a variation | The variation is mapped by its own id, not folded into the parent |
| W10 | Change an order after import | The change is picked up on the modified-at axis; the sale is updated, not duplicated |
| W11 | Deliver the same order twice (replay) | One sale, one set of stock movements |
| W12 | Rotate or delete the API key in WooCommerce | State becomes **Needs reconnection** with an actionable button |
| W13 | Point IDRAK at an address that is not a WooCommerce store | Refused with a plain message before anything is stored |
| W14 | Point IDRAK at a private or loopback address | Refused by the outbound guard. **Any success here is a security defect — stop and report it** |
| W15 | Link the same store to a second IDRAK business | Refused: a store belongs to one business |
| W16 | Watch the sync for a day | Polling only. **The UI must never claim near-real-time updates**, because no webhook secret can be entered anywhere today |

### 2.3a Status: run on a synthetic shop, 2026-12-22

W1–W16 were executed against a live WordPress 7.2 / WooCommerce 11.4.1 shop with synthetic data, and
every scenario now carries exactly one verdict — all sixteen PASS, with the tax-inclusive and
shipping conventions documented rather than changed. Five defects were found and corrected, two more
surfaced while proving the corrections, and the whole run is written up in **HANDOFF §20**, scenario
by scenario. That was one synthetic shop: it does not retire §2.1's requirement for a real merchant's
store, and the scheduling it proves still depends on the Vercel verification in §5.

### 2.4 Three questions only a real store can answer

1. Does WooCommerce really delete a key whose callback did not return 200? The code is written to
   answer 200 for exactly this reason; it has never been observed.
2. Can a `read` key read `settings/general` — the currency check — on a default install?
3. How much history does the store serve before it is too slow to page? The import window is
   configurable; the right value is a measurement, not a guess.

---

## 3. Browser acceptance checklist

Run every row twice: once at `/en/...` and once at `/ar/...`. Record the browser, the viewport and
a screenshot. "Mobile" means a 375 × 812 viewport or a real phone; "desktop" means 1280 wide or
more.

### 3.1 Language and direction

| # | Check | Pass when |
|---|---|---|
| B1 | `/en/app/integrations` | Reads left to right; every label is English; no Arabic leaks into the English page |
| B2 | `/ar/app/integrations` | Reads right to left; icons, badges and the stepper mirror; no English leaks except brand names (Loyverse, WooCommerce, IDRAK) |
| B3 | Both, at 375 px wide | Nothing is cut off; the connect button and the state badge are both reachable without horizontal scrolling |
| B4 | Both, Arabic numerals | Figures read correctly in each locale's own numerals, and currency stays JD |
| B5 | The conflict review screen in Arabic | Right to left, and no internal term appears (no "fingerprint", "lease", "conflict id") |

### 3.2 The connection flow

| # | Check | Pass when |
|---|---|---|
| B6 | Open the wizard | Step one asks for the **type** (cashier or online store), not the platform |
| B7 | Choose Cashier system | **Loyverse only**. No "coming soon" card, no other platform, no IDRAK Connect Lab |
| B8 | Choose Online store | **WooCommerce only**, with the cost-of-goods caveat shown before the merchant commits |
| B9 | The stepper | Four phases throughout, in both languages |
| B10 | `?internal=1` | The Lab and the API-key store appear — for QA only. Without it they are absent |
| B11 | An existing Lab connection, if one exists | Still listed, still syncs, renames, tests and reconnects exactly as before |
| B12 | With one system linked | The header action reads "Connect another account" / «ربط حساب آخر» and links a second account of the same platform |
| B13 | Technical details | Collapsed by default; "Advanced details (for support)" has to be opened on purpose |

### 3.3 States and coverage

| # | Check | Pass when |
|---|---|---|
| B14 | A healthy connection | **Connected**, with the real last-sync time and no percentage anywhere |
| B15 | During a sync | **Syncing**, driven by a live leased job, not a spinner on a timer |
| B16 | A connection with failed records | **Update delayed**, naming how many records need review and linking to it |
| B17 | A revoked connection | **Needs reconnection**, with a button that actually starts the consent again |
| B18 | A connection missing a scope | Same state, and the sentence about extra permissions; the affected capability shows as unavailable |
| B19 | A WooCommerce connection | Cost of goods reads "not available from this system"; stock reads "only where the shop tracks it"; **no zero stands in for either** |
| B20 | Any connection, in the page source | No token, no secret, no cursor. Check the network panel too |
| B21 | A disconnected connection | Promises no updates at all |

### 3.4 Profitability disclosure

| # | Check | Pass when |
|---|---|---|
| B22 | Dashboard, with an online shop linked | A note above the figures says profit is incomplete and gives the cost-coverage share |
| B23 | Business Overview report | The same disclosure beside gross profit and margin |
| B24 | Profitability report | The disclosure, with the line count and the revenue it covers |
| B25 | Branch Performance report | The disclosure beside gross profit |
| B26 | Ask the assistant "what is my most profitable product?" | It states that profit is incomplete for the affected lines and does not present a ranking as a recommendation |
| B27 | A shop with every cost recorded | **No** disclosure anywhere: the warning must not cry wolf |

### 3.5 Conflict review

| # | Check | Pass when |
|---|---|---|
| B28 | With open conflicts | The banner appears on Integrations and the count matches the review screen |
| B29 | Resolve one | It leaves the queue, is recorded in the audit, and the count drops |
| B30 | As a cashier | The queue is readable but not decidable |
| B31 | With no conflicts | No banner, and the screen says so plainly rather than showing an empty table |

---

## 4. Migration and deployment checklist — 018 to 024

### 4.1 What they do

All seven are additive. No existing column, constraint, view or row value is altered anywhere,
except one deliberate backfill in 024 described below. No migration drops anything, and none
touches a financial formula.

| File | Adds | Notes |
|---|---|---|
| 018 | `pos_jobs`, `pos_loyverse_budget`, a unique index on `pos_connections(org_id, id)` | The extra unique index is what lets later tables carry a composite tenant FK |
| 019 | `pos_entity_map`, `pos_conflicts`, two indexes on `products` | The `products` indexes build under a lock — see 4.3 |
| 020 | `pos_reconcile_runs`, a maintenance uniqueness index | — |
| 021 | One partial unique index on `pos_jobs` | Nine lines, trivial |
| 022 | `pos_sale_payments`, `inventory_levels.snapshot_at` (nullable) | Nullable with no default: catalogue-only, cheap |
| 023 | `pos_wc_credentials`, `pos_wc_intents` | — |
| 024 | `sale_items.cost_known`, `pos_sale_identity`, `pos_inventory_authority`, `pos_inventory_observed`, `pos_conflicts.details` | The one with real locking weight — see 4.3 |

### 4.2 How they are applied

`python db/migrate.py`, which records each file in `schema_migrations`, skips what is already
recorded, applies files in filename order, and wraps **each file in one transaction**. Every
statement uses `if not exists`, so a re-run is a no-op. The runner reads `settings.database_url`:
confirm which database that resolves to before running it, out loud, with the person who owns it.

### 4.3 Locking risk, honestly

- **024, `alter table sale_items add column ... not null default true`.** PostgreSQL 11 and later
  store a non-volatile default in the catalogue, so this does not rewrite the table. It still takes
  a brief `ACCESS EXCLUSIVE` lock, which waits behind any long-running query on `sale_items`.
- **024, `update sale_items set cost_known = false where unit_cost = 0 and cost_known`.** This does
  write rows, and it is in the same transaction as everything else in the file, so its locks are
  held until the whole file commits. On a large `sale_items` this is the slowest step and the one
  that can block writes. **Before applying: count the rows** —
  `select count(*) from sale_items where unit_cost = 0;` — and decide from the real number whether
  to run it as written or to split the update into batches outside the migration. On a few tens of
  thousands of rows it is a non-event; on millions it is not.
- **024, `create index ... on sale_items(org_id) where not cost_known`** and **019's two indexes on
  `products`.** Built without `CONCURRENTLY` (the project's existing style), so each takes a
  `SHARE` lock that blocks writes to that table while it builds. Short on small tables.
- Everything else creates new, empty tables, where locking does not arise.

### 4.4 Before applying, anywhere that holds real data

1. Take a backup and **verify it restores**, not merely that it exists.
2. Apply to staging first, from the same commit, and run the full backend suite against staging's
   schema.
3. Count the affected rows (4.3) and agree the plan for the backfill.
4. Pick a quiet window. The whole file is one transaction, so a long backfill is a long lock.
5. Have the rollback written down (4.6) **before** you start, not during.

### 4.5 Verification after applying

```sql
select name, applied_at from schema_migrations where name >= '018' order by name;
select count(*) from sale_items where not cost_known;            -- should equal the pre-count
select count(*) from sale_items where unit_cost = 0 and cost_known;  -- must be 0
select relrowsecurity from pg_class where relname in
  ('pos_jobs','pos_entity_map','pos_conflicts','pos_reconcile_runs','pos_sale_payments',
   'pos_wc_credentials','pos_wc_intents','pos_sale_identity','pos_inventory_authority',
   'pos_inventory_observed');                                    -- all true
```

Then run `db/check_connect_readonly.sql` and confirm no new table is reachable by `anon` or
`authenticated`. Finally, read one report and the dashboard and compare a handful of figures
against what they said before the migration: they must be identical, because nothing in 018–024
changes a number.

### 4.6 Rollback

There are **no down migrations**. A rollback is manual DDL, and it is only safe in the reverse
order of application:

```sql
drop table if exists pos_inventory_observed, pos_inventory_authority, pos_sale_identity;
alter table pos_conflicts drop column if exists details;
alter table sale_items drop column if exists cost_known;   -- loses the backfill
drop table if exists pos_wc_intents, pos_wc_credentials;
alter table inventory_levels drop column if exists snapshot_at;
drop table if exists pos_sale_payments, pos_reconcile_runs, pos_conflicts, pos_entity_map;
drop table if exists pos_loyverse_budget, pos_jobs;
delete from schema_migrations where name >= '018';
```

Two cautions. Dropping `cost_known` loses which lines were marked unknown, but that is recoverable
(`unit_cost = 0` is exactly the backfill's own condition). Dropping the Connect tables discards
imported-event bookkeeping, so a later re-import may re-create sales that are already there:
**if any Connect sale has been imported, prefer rolling the application back and leaving the schema
in place.** The schema is additive and inert to an older application.

---

## 5. Vercel scheduling verification

Scheduling is what makes every automatic behaviour in Connect happen. None of it has been observed
running in production, and the evidence says it currently does not.

What is known, settled on 2026-12-22 against the live account: the Vercel team `idrak1` is on the
**hobby** plan (`billing.plan: "hobby"`). Two separate limits were conflated before and are stated
correctly here:

- **Count** is not a limit. Cron Jobs allow 100 per project on every plan, so three entries were
  always fine.
- **Frequency** is the limit. Legacy **Cron Jobs** on Hobby run at most **once per day**, so the
  `* * * * *` entry could never have deployed. Its successor, **Schedules**, runs at most **once
  every 15 minutes** on Hobby, inside a fixed 15-minute jitter window.

`api/vercel.json` therefore now declares **Schedules with path targets** rather than `crons`:
`connect-sync` every 15 minutes, `connect-maintenance` and `store-catch-up` daily. Path targets
receive `Authorization: Bearer $CRON_SECRET`, exactly what `store_key.cron_authorized` already
checks, so **no application code changes** — only this file. The `crons` array is removed in the
same change, as the migration guide requires, so no route runs twice.

What this costs, plainly: automatic synchronisation is **every 15 minutes, ±15**, not every minute.
Webhooks are unaffected and still arrive immediately; "Sync now" is unaffected. Minute-level
scheduling needs one of two things, and neither is done here:

- **Vercel Pro**, where jitter drops to 1 minute and any interval is allowed. This is the exact
  paid upgrade requirement; it is the owner's decision and nothing has been purchased.
- **An external scheduler** calling `https://api.idrak.online/integrations/cron/connect-sync` once
  a minute with the same bearer secret. The endpoint needs no change for this. It means a third
  party holding `CRON_SECRET`, and a free tier with true one-minute granularity was not confirmed
  against primary documentation, so it is recorded as an option, not a recommendation.

A read-only check of the project showed `idrak-api`'s live production deployment coming from
**`main` at `a22c382`**, which carries a single daily cron entry and none of the Connect schedules.

**Before release, verify in this order:**
---

## 7. The release, as it actually happened — 2026-12-22

Deployed **7952fbf** (which carries 1358dd0 and everything before it). `main` was
fast-forwarded from `feature/idrak-connect-expansion`; nothing existed on `main`
that was not already in the branch, so no other team's work was touched.

**Database.** Production stood at 017; **018–025 applied** with the project's own
runner, one transaction per file. Rehearsed first on a byte-exact restored copy of
production, where 025 removed the same two rows it removed in production. After:
`inventory_levels` 1592 → 1590, both removed rows negative and both preserved in
`connect_repair.inventory_levels_025_backup`; `sales` 142,133, `sale_items`
372,832, `products` 545 — unchanged, as they must be.

**The rollback point.** Supabase holds **no backup** for this project and PITR is
off, so the only recovery point is the one taken here:
`.diagnostics/pre-connect-migration-backup-20261222T170956Z` — 50 tables,
599,548 rows, AESGCM-encrypted under a DPAPI-wrapped key — **restored into a local
PostgreSQL 17 and verified table by table**, every row count matching. Only the 12
foreign keys that point at `auth.users` cannot apply in a bare container; their
DDL is in the bundle.

Two straightforward methods failed first and are recorded so nobody repeats them:
`pg_dump` and the repo's `recovery_stream.py` both die on `sale_items`, because the
Supabase pooler closes a long COPY from this machine ("SSL connection has been
closed unexpectedly"), and the direct host does not resolve. Small keyset chunks
on fresh connections, with retries, work.

**Scheduling.** `crons` → `schedules`, as §5 records. A production deployment
accepted the file, which a `* * * * *` cron on Hobby would have refused.

**One defect, found on production and fixed there.** With Schedules driving the
queue, the Connect page still said *"Syncing is manual in this environment"*:
`auto_sync_active()` only ever asked whether the **in-process** scheduler was
running, which is never true on serverless. It now also accepts a scheduler
outside the process, which must hold a `CRON_SECRET` long enough for
`cron_authorized`; `POS_AUTOSYNC=0` still silences both. Two tests cover it, and
the new one fails against the old code. The banner is gone from idrak.online.

**Checks:** 1110 backend tests OK · 12 web UI promises OK · GitHub CI green on
`7952fbf` · no runtime errors on either Vercel project · api `/health`,
`/assistant/screens` 200 · unsigned Loyverse webhook 401 · cron route without the
secret 401 · 16 app routes 200 in both locales, `dir="rtl"`/`"ltr"` correct.

### 7.1 Scheduling, as it ended — and the one thing still unproven

The Schedules entry deployed and the build accepted it, but **no scheduled run
was ever observed**. For thirty-three minutes on production, across two full
15-minute jitter windows, with two `auto_sync` connections whose `last_sync_at`
was hours and days old — connections `schedule_due()` would enqueue the instant
the route ran — `pos_jobs` stayed at **0**. On Hobby there is no way to ask
Vercel directly: `vercel.schedule_operation.count` needs Observability Plus,
which is Pro. Nothing was purchased.

So the release ends in the conservative shape:

- The two **daily** passes are back on `crons`, the mechanism this project was
  already running one of. Daily is legal on Hobby; they lose nothing and depend
  on nothing unproven.
- **connect-sync stays a Schedule** at `*/15`, because that cadence is the point
  and no cron on this plan can do it. No route is in both lists, so nothing runs
  twice.
- `auto_sync_active()` does **not** count `CRON_SECRET`. A secret shows a caller
  *could* get in, never that one exists. The Connect page therefore still says
  syncing is manual — the safe direction, since a merchant told their sales sync
  by themselves stops looking, and stale data still looks like data.
- `cron_connect_sync` now prints one line per run, counts only. **That is how to
  settle this**: if `connect-sync ran: scheduled=… status=…` appears in the API's
  runtime logs, Schedules works here, and `auto_sync_active()` can then be taught
  to trust an observed heartbeat. If it never appears, minute-or-quarter-hour
  sync on this plan needs either Vercel **Pro** or an external scheduler calling
  the endpoint with the same bearer secret.

Webhooks are unaffected throughout: Loyverse pushes sales as they happen, and
"Sync now" works. What is unproven is only the unattended catch-up.
