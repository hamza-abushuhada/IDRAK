# Phase 3 — Handoff

Written 2026-12-20 at the end of a time-boxed preparation session (~30 minutes). **Technical
preparation only. No Phase 3 code was written.** Sections 1-10 are that preparation, unchanged.

**Status 2026-12-21: Stage 1 (T1.1, T1.3) is implemented and verified against real PostgreSQL,
uncommitted in the working tree. See section 11, which supersedes section 8 and the "nothing has
been started" statements above.**

## 1. Where the work is

| Item | Value |
|---|---|
| Repository | `hamza-abushuhada/IDRAK` |
| Base commit | `a22c382` — *Phase 2 — Reports Centre: ten reports, four ways to read each (#56)* |
| Branch | `feature/idrak-connect-expansion` |
| Branch URL | https://github.com/hamza-abushuhada/IDRAK/tree/feature/idrak-connect-expansion |
| Pull request | **None opened**, as instructed |
| Commits | documentation only, under `docs/idrak-connect/` |

**Confirmed untouched:** `main`, production, Supabase (no migration written or run), environment
variables, CORS, Docker, staging. No external service added. No secret, token, credential or
customer data committed.

Pre-existing untracked files in the working tree (`docs/idrak-domains-plan-*`,
`qa/2026-12-18-semifinal-dataset/*`, `qa/product-audit-2026-12-09/`) were **left untracked** and are
not part of this branch's commits.

## 2. Documents produced

| File | Contents |
|---|---|
| `docs/idrak-connect/PHASE_3_REQUIREMENTS.md` | Approved vision, the two exclusive platforms, approved AR/EN copy, the 17 data-safety rules, sync requirements, scope boundaries |
| `docs/idrak-connect/CURRENT_STATE.md` | Targeted audit of the existing Connect code, classified IV / IU / P / M / X with file, function and table evidence |
| `docs/idrak-connect/DATA_COVERAGE_MATRIX.md` | Per-platform coverage for every requested data type, with endpoints, scopes, webhooks, polling, limits and fit; plus the open questions |
| `docs/idrak-connect/TECHNICAL_DESIGN.md` | The delta design: WooCommerce connector, wider Loyverse scopes, deduplication, inventory authority, durable jobs, status model, coverage surface |
| `docs/idrak-connect/IMPLEMENTATION_PLAN.md` | 18 tasks in dependency order, each with goal, files, reuse, changes, dependencies, risks, acceptance criteria and tests |
| `docs/idrak-connect/TEST_PLAN.md` | ~90 tests across 16 areas, each labelled M / PG / R / UI, with the release gates |
| `docs/idrak-connect/HANDOFF.md` | This file |

## 3. Approved decisions carried into the design

1. POS = **Loyverse only**. Online Store = **WooCommerce only**. No universal connector.
2. Several accounts of the same platform per organization, and both platforms together.
3. Current design, visual identity, AR/EN, RTL/LTR and mobile responsiveness preserved.
4. System type chosen **before** platform; the existing 4-phase stepper kept.
5. IDRAK Connect Lab removed from the **client** interface; internal tooling and existing data kept.
6. Every "coming soon" card and unsupported platform removed from the client interface.
7. Read-only at the source; nothing is ever written to an external system.
8. The existing engines and financial formulas are fed, **not** rebuilt.
9. Excel and CSV remain complementary sources.

## 4. Audit findings that matter most

1. **The foundation is sound and reusable.** `adapter.py` → `model.Event` → `pipeline.py` already
   provides idempotency (`pos_source_records.unique(connection_id, event_type, external_id)`),
   out-of-order handling (`sync_logic.decide`), content fingerprinting, per-record error capture
   (`pos_sync_errors`), tenant isolation (RLS-enabled, no policies, privileges revoked) and audit.
   WooCommerce should be a second **adapter**, not a second pipeline.
2. **Loyverse is implemented well but narrowly.** Only three scopes are requested
   (`MERCHANT_READ`, `STORES_READ`, `RECEIPTS_READ`), so items, variants, inventory, customers,
   suppliers, employees, taxes and payment types are all currently **unreachable**.
3. **Historical cost is already correct for Loyverse.** `sale_items.unit_cost` comes from the
   receipt line's own `cost` at sale time — data-safety rule 9 holds structurally. It needs an
   explicit regression test, not a redesign.
4. **Source and channel are already separate columns** (`sales.pos_connection_id` vs
   `sales.channel`) — rule 7 holds structurally.
5. **The reconciliation gate already exists for Loyverse**: a receipt whose lines do not reconcile
   with `total_money` (tolerance 0.011) is refused and reported, never imported silently. The same
   gate must be built for WooCommerce.
6. **Cross-platform deduplication does not exist.** `connection_id` is part of the identity key, so
   the same order arriving from WooCommerce and Loyverse would create **two sales**. This is the
   biggest correctness gap.
7. **Matching is partly name-based.** `pipeline._resolve_product` falls back to product **name**,
   and `_resolve_branch` matches branches by name — both violate data-safety rule 2 and must be
   replaced with external-id / barcode / SKU and a `store_id → branch_id` map.
8. **There is no durable job runner.** A failed sync waits for the next webhook or a human. Only
   one Vercel cron exists (`/integrations/cron/store-catch-up`, `15 3 * * *`) and it covers the
   **store**, not Loyverse.
9. **Webhook fragility is underestimated.** WooCommerce **disables** a webhook after 5 consecutive
   failures; Loyverse after 48 hours of failures. A scheduled webhook-health re-assert is
   mandatory, not optional.
10. **WooCommerce core has no cost of goods.** Margin analytics for online sales must use IDRAK's
    own cost as at the sale date, or show *unavailable* — never zero.

## 5. Verified in this session

- Loyverse API v1.0 reference read **in full, in a real browser** (the page is JavaScript-rendered;
  a plain HTTP fetch returns only a shell). Confirmed: OAuth endpoints, the complete read-scope
  list, cursor pagination with `limit` max 250, **300 requests / 300 s per account**, the five
  webhook events, that **only OAuth-application-owned webhooks are signed**, the hex HMAC-SHA1
  signature over the raw body keyed with the client secret, the 200-retries/48-hours-then-disabled
  policy, soft deletion, UTC-everywhere, and the error codes including `402 PAYMENT_REQUIRED`.
- The complete Loyverse endpoint surface — which confirms there is **no** purchase-order, expense,
  inventory-movement or batch/expiry endpoint, and that variants carry `cost`, `purchase_cost`,
  `sku`, `barcode` and `primary_supplier_id`, while receipt lines carry `cost` and `cost_total`.
- WooCommerce REST API v3 documentation read: the `/wc-auth/v1/authorize` flow and its parameters,
  the scope values, endpoint coverage for orders, refunds, products, variations, taxes, coupons,
  customers and system status, the webhook topics and the base64 HMAC-SHA256 signature, pagination
  and `modified_after` filters, the 5-failure disable rule, and the minimum versions
  (WooCommerce 3.5+, WordPress 4.4+, pretty permalinks).
- That the repo's existing Loyverse implementation **matches** the official documentation on base
  URL, filters, pagination, rate limit and signature algorithm.
- The repo's own CI pattern for real-PostgreSQL integration tests
  (`.github/workflows/import-safety.yml`, `reports-center.yml` — `postgres:16` service container).

## 6. NOT verified

- **Nothing was tested against a live Loyverse account or a live WooCommerce store.** Every live
  behaviour remains unproven: the OAuth round trip, webhook delivery and signature, real rate
  limiting, pagination at volume, `402` on a lapsed subscription.
- Whether Loyverse API access, or the inventory / supplier / employee scopes, require a **paid plan
  or add-on**. The reference documents `402 PAYMENT_REQUIRED` but states no pricing or plan
  requirement. **Commercially important and unresolved.**
- Whether a WooCommerce **`read`-scope** key can create webhooks. Undocumented. This decides
  whether near-real-time online-store sync is possible without asking the merchant for write access.
- Which WooCommerce order statuses the business should treat as realised sales.
- Maximum `per_page` for WooCommerce list endpoints, and any host rate limit.
- The exact signed input for `X-WC-Webhook-Signature`.
- Whether the Vercel **production** project actually registers the cron: `api/vercel.json` declares
  one, but `.diagnostics/idrak1-production-rollout/*.json` reports `"crons": []`.
- Vercel's cron-frequency allowance on the current plan, which bounds the reconciliation cadence.
- The existing Connect code paths classified **IU** — code exists, no test or recorded evidence.

## 7. Risks and constraints

| Risk | Impact | Mitigation |
|---|---|---|
| Loyverse API gated by a paid plan | Phase 3 may be commercially unviable as scoped | Answer T0.2 Q1 **before** building |
| Wider Loyverse scopes invalidate existing consent | Connected merchants break | Detect 403 → "needs reconnection"; plan a re-consent prompt |
| Cross-platform double counting | **Inflated revenue** — the worst financial failure | Dedup **off** by default; strong evidence only; conflicts to review |
| A wrong dedup fingerprint hides a real sale | Understated revenue | Prefer two honest sales over a false merge |
| Name-based matching today | Wrong products merged | T1.3 before any catalogue import; reviewed backfill with a dry run |
| WooCommerce store URL is user-supplied | **SSRF** | Validate scheme/host, block private ranges, no redirects, re-validate per request |
| Unauthenticated WooCommerce callback receives credentials | Credential injection | Signed, single-use, 10-minute intent; must return HTTP 200 |
| No COGS in WooCommerce core | Wrong or absent margins online | Use IDRAK cost as at the sale date; show *unavailable*, never 0 |
| 5-minute function ceiling | Long initial imports time out | Chunked jobs with checkpoints; re-enqueue rather than loop |
| Webhook auto-disable (5 failures / 48 h) | Silent end of automatic sync | Scheduled webhook-health re-assert (T1.2) |
| No encryption-key rotation path | Operational risk | Design one in Phase 3 |
| Loyverse has no purchase orders, neither has expenses | Reorder Planner and Money Leaks stay partly manual | Show the limit; keep Excel as the source |

## 8. Remaining work

Everything in IMPLEMENTATION_PLAN.md. Nothing has been started. Stage 0 (T0.1, T0.2) is a
prerequisite for almost all of it.

## 9. Exact starting point for the next session

```powershell
git fetch origin; git checkout feature/idrak-connect-expansion; git pull --ff-only
```

Then, **without re-auditing**:

1. Read `CURRENT_STATE.md` §13 (the gap list) and `IMPLEMENTATION_PLAN.md` §Stage 0.
2. If the test accounts from **T0.1** exist, execute **T0.2** first and append the answers to
   `DATA_COVERAGE_MATRIX.md` with the date. The three that gate design decisions are:
   Loyverse plan gating, WooCommerce `read`-key webhook permission, and the realised-sale status set.
3. If the accounts do **not** exist yet, start the code that no answer blocks:
   **T1.1** (durable job table and worker) then **T1.3** (identity mapping) — both are pure
   infrastructure, reuse `pipeline.run_sync` unchanged, and are prerequisites for every later task.
4. Follow the ordering graph at the end of `IMPLEMENTATION_PLAN.md`. Write each task's tests from
   `TEST_PLAN.md` in the same commit as the task.
5. Add `.github/workflows/idrak-connect.yml` on the model of `import-safety.yml` before the first
   PG test, so the suite **fails rather than skips** when the database is absent.

Do **not** re-read the Loyverse or WooCommerce documentation: the matrix has the endpoints, scopes,
headers, limits and filters, and flags exactly what remains unknown. Do **not** re-audit the
existing code: CURRENT_STATE has the file paths, function names, tables and classifications.

## 10. Decisions that need the owner's approval

1. **Loyverse plan cost.** If API, inventory, supplier or employee access requires a paid Loyverse
   plan or add-on, is that acceptable, and who pays — IDRAK or the merchant?
2. **WooCommerce write scope.** If a `read` key cannot create webhooks: accept polling-only
   freshness (recommended), or ask merchants for `read_write` purely to create webhooks?
3. **Realised sales.** Which WooCommerce statuses count as realised revenue — `completed` only, or
   `processing` as well? Must `date_paid` be present?
4. **Shipping revenue.** Exclude `shipping_lines` from sales entirely (recommended), or record it
   as a separate non-product line?
5. **Variants.** One IDRAK product per Loyverse/WooCommerce variant (recommended — keeps SKU,
   barcode and stock truthful), or collapse variants into one product?
6. **Cross-platform deduplication.** Off by default, enabled per organization only when the owner
   declares that the two systems share orders — confirm this is the wanted behaviour.
7. **Historical import range.** The default offered to a new client (today the server fixes it at
   30 days).
8. **Customer personal data.** Loyverse and WooCommerce both expose names, emails, phones and
   addresses. Confirm what IDRAK should store, and the retention policy — Loyverse itself
   permanently deletes a deleted customer after roughly 24 hours.
9. **Additional infrastructure.** If sustained high-volume imports later need a dedicated worker,
   the reason, alternatives and cost must be approved in writing before anything is provisioned.
   Nothing is provisioned in Phase 3 without that approval.

---

## 11. Stage 1 status — T1.1 and T1.3 (2026-12-21)

Implemented on `feature/idrak-connect-expansion`, **uncommitted** in the working tree; baseline HEAD
is still `52bc80e`. `main`, production, production Supabase and the financial formulas were not
touched, and no migration has been run anywhere but a disposable local database.

### 11.1 Completed requirements

**T1.1 — durable job table and worker**

| Requirement | Where |
|---|---|
| `pos_jobs` table, RLS on with no policies, privileges revoked | `api/db/migrations/018_connect_jobs.sql` |
| Composite FK `(org_id, connection_id)` — work cannot be attached to another tenant's connection | same migration |
| One active sync job per connection; due / expired / per-connection indexes | same migration |
| Claim with `FOR UPDATE SKIP LOCKED` + fenced lease (token, 6 minutes) | `jobs.claim`, `jobs.check_lease` |
| Exponential backoff with equal jitter, capped at 30 minutes | `jobs.retry_delay` |
| `SourceAuthError` → no retry, connection marked needs-reconnection | `jobs.run_one`, `jobs._finish` |
| `SourceTemporaryError` → retry | `jobs._finish` |
| Loyverse budget of 300 requests / 300 s per account, shared by all jobs | `pos_loyverse_budget`, `jobs.reserve_loyverse_request`, `loyverse.Client.get` |
| Re-enqueue instead of looping inside one invocation | `LoyverseAdapter(single_window=…)`, `has_more`, `jobs._finish` |
| Cron and enqueue endpoints | `GET /integrations/cron/connect-sync`, `POST /integrations/connections/{id}/sync` (now `202 queued`), `api/vercel.json` |
| `pipeline.run_sync` reused unchanged as the unit of work | the window, its attempt record and its checkpoint now commit in one transaction |

**T1.3 — identity mapping and matching rules**

| Requirement | Where |
|---|---|
| `pos_entity_map`, `pos_conflicts`, supporting indexes, RLS + revokes | `api/db/migrations/019_connect_identity.sql` |
| Product resolution: external id → barcode → SKU → review, map persisted | `identity.Resolver.product`, `_match_product`, `_bind` |
| Name matching removed for real providers (auto-creation only for `demo` / `lab_*`) | `identity.Resolver` |
| Branch resolution `store_id → config.branch_map`, name only on the file-import path | `identity.Resolver.branch` |
| Ambiguous barcode / SKU, mismatching barcode, missing target → conflict, not a guess | `identity.Conflict` + `pos_conflicts` row linked to `pos_sync_errors` |
| A failed line rolls back its whole receipt, its stock reversal and its new links | `pipeline._process_event` / `_persist_event` |
| Reviewed backfill with a dry run before anything is written | `api/db/backfill_connect_identity.py` (refuses any database not named `idrak_copy_*` / `idrak_test_*`) |
| Excel history protected: a Connect sync cannot replace or re-price an Excel row | `pipeline._apply_sale` (`pos_connection_id is not null`), `_apply_product` (owner-only price/cost) |

Both tasks meet their acceptance criteria as written in IMPLEMENTATION_PLAN.md, with the provider
limitation in 11.6 and the open decision in 11.4.

### 11.2 Test results

Environment: PostgreSQL **16.16** in a disposable local container on `127.0.0.1:55432`, synthetic
data only, created and dropped per test class (`idrak_test_<random>`). `IDRAK_TEST_DATABASE_URL`
was set only in the test shell, never written to a file.

```powershell
cd api
python -m unittest discover -s app -t . -p "test_*.py"     # 678 passed, 0 failed, 0 skipped
python -m unittest app.services.pos.test_sync_pg           #   8 passed
python -m unittest app.services.pos.test_identity_pg       #   9 passed
python -m unittest app.services.pos.test_jobs_pg app.services.pos.test_backfill_pg   # 11 passed
```

The workflow's own loader script was run verbatim: **156 tests, 0 failures, 0 errors, 0 skipped**.
`web`: `npx tsc --noEmit` clean, `eslint` clean on the changed page, `next build` succeeded.

New: `api/app/services/pos/test_sync_pg.py` — the queued Loyverse window end to end over a mocked
HTTP transport: enqueue and claim, the worker through `run_sync`, the imported sale and its items,
the committed checkpoint, the requeue while `has_more`, a replayed window adding no second sale or
stock movement, a crash before acknowledgement resuming from the checkpoint, a fenced stale lease
writing nothing, a refused line rolling back only its own receipt, a conflict closing on the next
pass, the recovery policy of 11.4, and a revoked token stopping the job.

### 11.3 Migration numbering

`018_connect_jobs.sql` and `019_connect_identity.sql` are keepers. IMPLEMENTATION_PLAN.md quoted
015-018, which are taken, so it has been corrected: T1.1 → 018, T1.3 → 019, **T3.1 → 020**
(`020_woocommerce.sql`), **T4.1 → 021** (`021_connect_dedup.sql`), with a note that later numbers are
placeholders and the directory decides. T4.1 itself was **not** implemented.

### 11.4 Retry and recovery behaviour — one decision is open

Per attempt: up to 8 attempts, equal-jitter backoff to a 30-minute ceiling, a 6-minute lease that
any worker may reclaim once it expires. A revoked authorization is never retried.

After attempts are exhausted the scheduler treats two cases differently, deliberately:

- `temporarily_unavailable` (the source was down or rate-limited) — `jobs.schedule_due` picks the
  connection up again on the next 15-minute pass. Verified.
- `worker_error` / `lease_expired` (our own fault, or repeated crashes) — the connection is **not**
  rescheduled. A manual sync, a webhook or a reconnect resumes it. Verified.

This is not a defect report that was fixed: the plan approves backoff and the auth/temporary split
but says nothing about exhaustion, and T1.2's `reconcile` / `webhook_health` jobs are the plan's
designated recovery path. No new retry policy was introduced. **Decided (Batch 2):** the owner first chose to keep the
parked behaviour and defer recovery to T1.2, then approved a bounded maintenance-driven
re-admission. It is implemented — see §12.4, which supersedes this paragraph.

### 11.5 Cashier attribution

Attribution was being dropped for every non-synthetic provider. It is restored: the cashier name a
source provides is resolved within the organization **and the resolved branch**, so the same name in
two branches is two people and another tenant's namesake is never used; a source that names nobody
leaves `sales.employee_id` null rather than guessing. Regression test:
`test_identity_pg.test_cashier_attribution_survives_for_real_providers`. In practice Loyverse sends
`employee_id`, not a name, so its sales stay unattributed until an employee map is added — it is the
file-import and lab paths that this keeps working.

Also fixed: `identity.Resolver._mapped` raised `KeyError` for `kind='branch'` instead of checking the
target. Covered by `test_identity_pg.test_mapped_branch_target_is_checked_rather_than_raising`.

### 11.6 Known limitations carried forward

- **Provider coverage.** Only Loyverse runs through the durable queue. Store-key and lab
  connections still use the in-process loop in `main.py`, so "sync survives a crash" is not yet true
  platform-wide. (`reconcile` and `webhook_health` are now wired —
  see §12.)
- **Conflict review is deferred.** Conflicts are written and auto-resolved on a later successful
  replay, but there is no endpoint or screen, so an unmatched product or an unmapped store is
  invisible to the client until T4.1 brings the review UI. A legacy Loyverse store whose
  `branch_map` was deliberately left empty at reconnect will keep writing `unmapped_store`
  conflicts until someone maps it.
- `identity.Resolver`'s `file_export` branch keys off a provider code that no provider uses today
  (`file_export` is a *category* in `pos_providers`), so that fallback is currently unreachable.
- Nothing here has been exercised against a real Loyverse merchant: every test uses the documented
  fixtures over a mocked transport.

### 11.7 Still outstanding

- **T0.1 / T0.2 — commercial readiness.** No Loyverse merchant account and no WooCommerce store
  have been obtained, so Q1-Q6 (Loyverse) and Q1-Q7 (WooCommerce) are unanswered and sections 6 and
  10 above still stand in full. Mock tests remain **not** evidence of commercial readiness.
- The nine owner decisions in section 10, plus the recovery decision in 11.4.
- Whether the Vercel production project registers crons at all (section 6) — the new
  `/integrations/cron/connect-sync` entry is useless if it does not.
- Nothing is committed or pushed; migrations 018 and 019 have **not** been applied to staging or
  production.

---

## 12. Batch 2 status — T1.2 and T4.3 (2026-12-21)

Branch `feature/idrak-connect-expansion`, on top of Stage 1 (`4b37bc0`). Approved scope only: no
WooCommerce, no T2.x, no T4.1, no T4.2.

### 12.1 Completed requirements

**T1.2 — reconciliation and webhook health.** A daily `reconcile` pass per Loyverse connection
re-reads a trailing window — configurable (`config.reconcile_window_hours`), 48 hours by default,
capped at 14 days, floored at `import_since`, computed in UTC — on the source's own `updated_at`
axis, through the ordinary adapter (same token, same shared rate budget). It compares **receipt
identity and version**, never counts: for every receipt the window serves, the stored
`pos_source_records` row is looked up by `(provider, account, entity, external_id)` and judged by
the same `sync_logic.decide` the import uses, so a replay is current, a pre-T1.3 fingerprint is
current, and a late older version is not a gap. What is missing or stale is recovered through
`pipeline.apply_events` — the same lock, resolver, idempotency and lease fencing as a sync window —
bounded to 100 receipts a pass, and **the incremental cursor is never written**. Receipts already in
`pos_conflicts` with `status='open'` are counted and left alone. Every pass writes a
`pos_reconcile_runs` row (healthy / recovered / gap / skipped / failed) and an audit event.

A daily `webhook_health` pass asserts our `receipts.update` webhook. Loyverse documents
`GET/POST /webhooks/` and `GET/DELETE /webhooks/{id}` and **no update operation**, so a disabled hook
cannot be re-enabled: ours is deleted by the id stored in `pos_oauth_credentials.webhook_ids`,
re-verified by url and type, and replaced — `(event type, url)` must be unique at the source, so the
stale one has to go first. A disabled hook on our URL whose id we did not record is **reported, not
deleted**, and no other merchant webhook is ever touched.

Both kinds run off one new cron entry, `GET /integrations/cron/connect-maintenance` at 02:20 UTC,
authorized by the same `CRON_SECRET` as the sync cron. It queues what is due (nothing checked in the
last 24 h) and then works the queue within the invocation's budget.

**T4.3 — Excel history and historical cost.** Three guards, each with regression coverage: a sale
whose `pos_connection_id` is null is refused with `excel_owned_sale` before anything is written; the
replacement delete in `_apply_sale` verifies it removed a row rather than inserting a second sale
beside an Excel one; the void path now carries the same `pos_connection_id is not null` predicate.
`sale_items.unit_cost` is written once, at import, and no Connect path recomputes it — a catalogue
change writes `products.cost`/`price` only where the connection owns the product, and never touches a
line that has already happened.

### 12.2 Test results (actually run, 2026-12-21)

Disposable PostgreSQL **16.16** in container `idrak-pg16-test` on `127.0.0.1:55432`, synthetic data
only; `IDRAK_TEST_DATABASE_URL` was never written to a file.

| Command | Result |
|---|---|
| `python -m unittest app.services.pos.test_reconcile` | **8 passed**, 0 failed, 0 skipped |
| `python -m unittest app.services.pos.test_reconcile_pg` | **28 passed**, 0 failed, 0 skipped |
| `python -m unittest app.services.pos.test_excel_history_pg` | **7 passed**, 0 failed, 0 skipped |
| `python -m unittest discover -s app -t . -p "test_*.py"` | **721 run, 0 failed, 0 skipped** (199 s) |
| the workflow's own loader script, verbatim | **199 run, 0 failed, 0 skipped**, guard satisfied |
| `npx tsc --noEmit` · `npm run build` (web) | exit 0 · build succeeded |

The CI guard now also requires `test_reconcile`, `test_reconcile_pg` and `test_excel_history_pg`;
its "fail on any missing module, failure or skip" rule was not weakened.

### 12.3 Migration

`020_connect_reconcile.sql` — additive only: `pos_reconcile_runs` (composite tenant FK to
`pos_connections(org_id, id)`, RLS on, no policies, privileges revoked, two indexes) plus one partial
unique index, `pos_jobs_active_maintenance_idx`, so a daily schedule cannot pile up a second
maintenance job of the same kind. No DROP, TRUNCATE, DELETE, UPDATE, rename or retype. Applied
**only** to the disposable container. Future placeholders moved accordingly: T3.1 → `021_woocommerce`,
T4.1 → `022_connect_dedup`.

### 12.4 Retry and recovery (supersedes §11.4's open question)

Unchanged per attempt: 8 attempts, equal-jitter backoff to 30 minutes, 6-minute fenced lease,
revoked authorization never retried. New: `jobs.readmit_parked` queues **one** fresh incremental job
for a connection whose latest sync job failed with `worker_error` or `lease_expired` more than 6
hours ago, and it runs only from a reconciliation pass, so re-admission is at most daily per
connection and cannot cycle — a queued or leased job blocks it, and the row is audited through
`pos_reconcile_runs.readmitted`. `reconnect_required`, a disconnected connection and
`temporarily_unavailable` (which the ordinary scheduler already handles) are excluded.

### 12.5 Vercel scheduling — verified read-only, one blocker stands

Current documentation, checked this session: `crons` in `vercel.json` is a **legacy feature**
superseded by **Schedules**; cron jobs run on **production deployments only**; an hourly cron needs
**Pro or Enterprise**, and on Hobby a cron schedule runs **at most once every 15 minutes** — so the
existing `* * * * *` sync entry implies Pro or Enterprise. Registration is verified by the `crons`
array in `.vercel/output/config.json` after a production build, or `vercel crons ls`.

Read-only check of the project (no write, no deploy, no settings touched): team `idrak1`, project
`idrak-api` (`prj_dx2luTGYLWeCspG4QwF59AXSKVzg`), aliased to `api.idrak.online`; its live production
deployment is from **`main` at `a22c382`** — a commit that predates every cron entry in this work.
The `"crons": []` recorded under `.diagnostics/idrak1-production-rollout/` is therefore consistent
with "not deployed yet", not with "crons do not register". **Release blocker, unresolved:** neither
the plan tier nor actual cron registration can be confirmed from the read-only API available here.
Before relying on either cron, after this branch reaches production, confirm `crons` is non-empty in
the production build output (or `vercel crons ls`) and that the plan permits a minute-level schedule.
The scheduling architecture was deliberately **not** migrated to Schedules.

### 12.6 Cashier attribution, conflict review, provider coverage

Unchanged from §11.5 and §11.6: Loyverse sends `employee_id` rather than a name, so its sales stay
unattributed until an employee map is added (T2.1/T2.2 scope); conflicts still have no endpoint or
screen until T4.1, so an unmatched product, an unmapped legacy store or a refused Excel-owned sale is
invisible to the client; only Loyverse runs through the durable queue, and store-key and lab
connections still use the in-process loop.

### 12.7 Remaining limitations and blockers

- **T0.1 / T0.2 still gate commercial readiness.** No Loyverse merchant, no WooCommerce store: every
  test here is documented fixtures over a mocked transport. In particular, "a disabled webhook was
  really replaced at Loyverse" is **unproven**, and the documented absence of an update operation is
  from the reference, not from a live call.
- Cron registration and plan tier (§12.5).
- Duplicate detection is T4.1: a Connect sync over an invoice number Excel already holds adds a
  second, connection-owned sale rather than merging — Excel's row is untouched, which is the T4.3
  requirement, but the two rows coexist until T4.1.
- The nine owner decisions in section 10.
- Migrations 018, 019 and 020 have **not** been applied to staging or production.

## 13. Batch 3 status — T2.1 and T2.2 (2026-12-22)

### 13.1 What is implemented

**T2.1 — wider scopes and re-consent.** The authorization request now asks for ten documented
read scopes (`MERCHANT_READ STORES_READ RECEIPTS_READ` first, then `ITEMS_READ INVENTORY_READ
TAXES_READ PAYMENT_TYPES_READ SUPPLIERS_READ CUSTOMERS_READ EMPLOYEES_READ`) — read-only, no
`_WRITE` anywhere. The `scope` string Loyverse returns with the token is stored with the
credentials and is the single authority on what a connection may do: `connection_scopes` reports
`granted`, `missing`, `capabilities` and `needs_reconsent` in the connection payload, and a
capability whose scope was never granted is skipped before any request is made, so a merchant who
has not re-authorized spends none of their rate budget on a guaranteed 403.

**Backward compatibility.** A connection whose stored consent records no scope at all — every
connection that existed before this batch — is treated as holding the three core scopes, because
it is demonstrably importing sales. Its receipts webhook is still asserted, its sales keep
importing, and only the wider capabilities report as needing re-consent. Nothing is assumed about
the wider scopes: `effective_scopes` never invents one.

**T2.2 — catalogue and inventory.** Two new job kinds, `catalog` and `inventory`, run on the
durable queue beside the maintenance kinds: same fenced lease, same shared 300-request budget,
same identity resolver, same idempotent event path. Each has its own partial unique index, so a
burst of `items.update` notifications coalesces into one open pass. They are queued three ways —
at connect time (only for granted capabilities), by the signed webhooks `items.update` and
`inventory_levels.update`, and daily by `schedule_streams_due` from the connection's own
`catalog_checked_at` / `inventory_checked_at`. A stream advances only its own cursor keys; the
receipt checkpoint is never touched.

- **One product per variant.** `external_id` is the `variant_id` — the identifier a receipt line
  already carries — so the same Loyverse variant resolves to one IDRAK product whether it arrives
  from the catalogue or from a sale. Name is `item_name / option1 / option2 / option3`; price is
  the authorized store's `FIXED` price, else the variant default; a `VARIABLE` price (asked at the
  till) is no catalogue price and is left null. Deleted items and variants are skipped, never
  deleted locally.
- **Absolute stock.** `GET /inventory.in_stock` is the balance at a store and Loyverse documents no
  movement endpoint, so a level becomes `InventoryMovement(absolute=True)` identified by
  `variant_id:store_id`. Replay is a duplicate, a new balance is an update that *sets* the level,
  and an older balance arriving late is stale and ignored. Stock is never added twice.
- **Attribution.** The catalogue pass refreshes `config.employee_names` from `/employees`, and a
  receipt's `employee_id` is looked up there before reaching the existing org+branch-scoped
  employee matcher. An id the merchant's own employee list does not contain leaves the sale
  unattributed — no name is inferred from a receipt.
- **Catalogue authority.** `Resolver(catalogue=True)`, used only by the catalogue stream, may create
  a product nothing matched: the merchant's item list is the authority on what exists. A receipt
  line and a stock level still may not (T1.3), and an ambiguous SKU or barcode is parked in
  `pos_conflicts`.

### 13.2 Migration

`api/db/migrations/021_connect_catalog.sql` — additive, one statement: the partial unique index
`pos_jobs_active_stream_idx` for `kind in ('catalog','inventory') and state in ('queued','leased')`.
`pos_jobs.kind` already allowed both kinds (018), so no constraint changes. Applied to the
disposable test container only. Future placeholders moved again: T3.1 → `022_woocommerce.sql`,
T4.1 → `023_connect_dedup.sql`.

### 13.3 Verified test results (2026-12-22, PostgreSQL 16.16, synthetic data only)

- `python -m unittest app.services.pos.test_catalog` → **20 passed**, 0 failed, 0 skipped.
- `python -m unittest app.services.pos.test_catalog_pg` → **34 passed**, 0 failed, 0 skipped.
- Full backend suite, `python -m unittest discover -s app -t . -p "test_*.py"` → **775 run, 0
  failed, 0 skipped** (278 s).
- CI guard loader, run verbatim → **253 tests, OK**, no missing module, no skip.
- `npx tsc --noEmit` → exit 0. `npm run build` → exit 0. `npm run lint` → 999 errors / 7917
  warnings, **all** in the stale `web/.next-pairing-ui` build output and 22 pre-existing source
  findings; this batch changed no file under `web/`, and the same counts appear without its changes.

### 13.4 Defects found and fixed in this batch

1. A receipt with no `employee_id` could be attributed to an employee map's `None` key. Now only a
   non-empty string id is looked up (`loyverse._cashier`), with a unit test.
2. The latent `identity.Resolver._mapped` branch `KeyError` (carried over from the Stage 1 report)
   is fixed by the table map including `branch`.
3. `assert_webhook` re-listed webhooks to record their ids, costing a second request on a healthy
   check; it now records the ids from the listing it already made.

### 13.5 Release blockers (unchanged, still open)

- **T0.1 / T0.2** need a real merchant account. Everything here is fixtures over a mocked
  transport, grounded in the official reference response shapes; "a real catalogue really
  imported" is unproven.
- **Vercel cron registration is unverified.** The production deployment of `idrak-api` still comes
  from `main` at `a22c382`, which predates every cron entry; `crons` is a legacy feature and
  Schedules is its successor. Verify with `vercel crons ls` or the production build's
  `.vercel/output/config.json` once this reaches production.
- **Cross-source duplicate sales detection is T4.1**, so a sync over an invoice Excel already holds
  still leaves two sales side by side.
- **Conflict review has no surface until T4.1**: an ambiguous product or an unmapped legacy store is
  parked correctly but invisible to the client.
- **Migrations 018–021 are not applied to staging or production.**
- **The parked-connection recovery policy needs a release-level review** of its cumulative retry
  limit across multiple days (bounded re-admission at six hours, at most daily, audited).
- Only Loyverse runs through the durable queue; WooCommerce (T3.x) and T2.3/T2.4 are untouched.

## 14. Batch 4 status — T2.3 and T2.4 (2026-12-22)

### 14.1 What is implemented

**T2.3 — payment fidelity.** A receipt's payment types are read as the reference states them and
mapped with no guessing: `CASH` → cash, `CHECK` → check (a cheque is not a card), the
non-integrated card type and the sixteen named card gateways → card, merchant-defined `OTHER` →
other, and any value the reference does not list → other rather than card. `CASHROUNDING` is a
rounding line, not a tender, and decides nothing. A receipt settled by two different methods is
`mixed` — the larger half does not speak for the smaller one — and a receipt that states no tender
is `unspecified`. `VALID_PAYMENTS` gained `check`, `other`, `mixed` and `unspecified` additively;
`cash`, `card`, `cliq`, `wallet` and `online` are untouched, and reporting groups by
`payment_method` generically, so the new values appear as their own groups without any engine
change.

**Split payments are kept whole.** `pos_sale_payments` records every tender — source type, source
id, source name, the IDRAK method it maps to, amount and `paid_at` — rounding line included, so the
parts still add up to what was taken. It is reference data: no total, report or formula reads it,
the sale keeps exactly one `payment_method` as the financial model always has, and the rows belong
to the sale, so a replacement cannot leave a second set behind and no amount is counted twice.
`/payment_types` is deliberately **not** called: a receipt embeds `payment_type_id`, `name` and
`type` inline, so the breakdown costs no extra request.

**T2.3 — branch mapping.** Mapping stays by `store_id` through the existing resolver and
`branch_map`; nothing matches by name. The catalogue pass now refreshes the store list, so a store
added at the source after the connection was made gets a branch of its own instead of raising
unmapped-store conflicts for ever. A store that is merely renamed keeps its branch and its mapping,
and the IDRAK branch name stays as the owner set it — only the recorded source name changes. An
existing mapping is never reassigned, a deleted store is left alone, a legacy store whose history
predates mapping is left for review, and an unmapped or dangling store raises a conflict rather
than landing in a default branch.

**T2.4 — client-chosen history.** The owner picks how far back the first import reaches (1, 3, 6,
12, 24 or 36 months) in the wizard, before leaving for Loyverse. The choice travels in the
tab-scoped pending record and is sent with the code exchange; the server validates it **before**
spending the authorization code, clamps it to a 36-month ceiling and to now, and writes
`config.import_since`. The initial import is still enqueued as a windowed job (T1.1), and the UI
still shows no percentage. Reconnecting never narrows a history already imported; choosing a longer
range widens it.

### 14.2 Inventory snapshot and delayed receipt — defect found and fixed

The regression the brief asked for exposed a real double count. With an absolute balance of 10
stated at 09:00 and a receipt for 2 units timed 08:00 arriving afterwards, stock fell to 8: the two
units were deducted again although the balance already excluded them.

The fix keeps the existing semantics and adds the ordering the source itself provides.
`inventory_levels.snapshot_at` records the moment a source stated a balance, on the source's own
clock, and only ever moves forward. A sale's movement — and the reversal of a sale being replaced —
is skipped for a product and branch whose `snapshot_at` is at or after the sale's moment, because
that balance already contains it. Verified results: the delayed receipt leaves stock at 10 and is
still imported in full with its money intact; a sale after the balance still deducts (10 → 8); a
repeated delivery deducts once; a later balance takes the level back regardless of what moved
before it; a stale older balance cannot make the level look fresher; a corrected receipt does not
give back stock a newer balance replaced.

**Limitation, stated rather than papered over:** this rests on the source's own timestamps
(documented UTC for both `updated_at` on a level and `receipt_date` on a receipt). It is a real
ordering, not a guarantee — a source whose clock is wrong, or which states a balance without
updating `updated_at`, would defeat it, and nothing here can detect that. Levels no source has
stated a balance for (every Excel-owned row, and every connection without `INVENTORY_READ`) have a
null `snapshot_at` and behave exactly as before.

### 14.3 Migration

`api/db/migrations/022_connect_payments.sql` — additive: the new `pos_sale_payments` table (RLS on,
privileges revoked, composite FK to `pos_connections(org_id, id)`, `sale_id` cascading from
`sales`, unique `(sale_id, seq)`, two indexes) and the new nullable column
`inventory_levels.snapshot_at`. No existing column, constraint, row or financial value is altered.
Applied to the disposable test container only. Future placeholders moved again: T3.1 →
`023_woocommerce.sql`, T4.1 → `024_connect_dedup.sql`.

### 14.4 Verified test results (2026-12-22, PostgreSQL 16.16, synthetic data only)

- `python -m unittest app.services.pos.test_payments` → **28 passed**, 0 failed, 0 skipped.
- `python -m unittest app.services.pos.test_payments_pg` → **36 passed**, 0 failed, 0 skipped.
- Full backend suite → **839 run, 0 failed, 0 skipped** (252 s).
- CI guard loader, verbatim → **317 tests, OK**; `test_payments` and `test_payments_pg` are now
  required modules.
- `npx tsc --noEmit` → exit 0; `npm run build` → exit 0; `npx eslint` over the four frontend files
  this batch changed → **no findings**. The repository-wide lint debt (stale
  `web/.next-pairing-ui` output and 22 pre-existing source findings) is untouched and still open.

One pre-existing test was updated rather than bypassed:
`test_loyverse.test_payment_method_by_largest_non_rounding_payment` asserted the rule T2.3 replaces,
and now records the new behaviour under `test_payment_method_follows_the_stated_types`.

### 14.5 Release blockers (all still open)

- **T0.1 / T0.2** need a real merchant account; real catalogue, inventory, payment and webhook
  behaviour is unverified.
- **Vercel cron registration is unverified** — `idrak-api`'s production deployment is still `main`
  at `a22c382`, which predates every cron entry.
- **Cross-source duplicate sales detection is T4.1**; **conflict review has no surface** until then.
- **Migrations 018–022 are not applied to staging or production.**
- **Parked-connection cumulative recovery limits need a release-level review.**
- **Only Loyverse uses the durable queue.**
- **The legacy core-scope assumption** (a consent recording no scope is treated as holding the three
  original scopes) needs real-platform validation.
- **Frontend lint debt** — stale generated build output plus 22 pre-existing source findings.
- **Snapshot ordering depends on the source's clock**, as §14.2 states.

## 15. Batch 5 status — T3.1 and T3.2 (2026-12-22)

### 15.1 What is implemented

**T3.1 — store linking, read-only.** WooCommerce has no OAuth: the owner approves on their own
store and then the **store** posts the new key to a URL IDRAK nominates. The reference is explicit
that this callback must answer HTTP 200 or WooCommerce deletes the key it just made, which shapes
the whole flow.

`begin` validates the merchant's address through the outbound guard, refuses a store already bound
to another business, confirms a WooCommerce store by reading its unauthenticated API index, and
records a signed intent — one organization, one user, one store origin, ten minutes — in
`pos_wc_intents`. The owner goes to `https://{store}/wc-auth/v1/authorize` with **`scope=read`**:
`write` and `read_write` are never asked for, so the key cannot change anything in their store.

The callback endpoint cannot be authenticated, because the request comes from the store, not the
owner's browser. What binds it to a real approval is the signed intent travelling as `user_id`: the
signature covers the nonce, the organization, the user, the origin and the expiry; the nonce is
claimed in the same statement that reads it (`used_at is null`), so a replay finds nothing left to
claim; and an expired intent claims nothing either. A key whose `key_permissions` is anything but
`read` is refused and not stored — and since refusing means not answering 200, WooCommerce deletes
that key at the source, which is the safest possible end for a key IDRAK did not want.

`finish` runs under the owner's own session when the store sends them back. It re-checks the intent
against the signed-in user and business, reads the store's currency, refuses a mismatch with the
business, binds the origin to this organization only and creates the connection. The key pair is
Fernet-encrypted the moment it arrives and appears in no log line, API response, error message or
browser; nothing echoes a consumer secret back, not even truncated.

**T3.2 — order mapping.** Realised sales, both tax modes, line-level discounts, shipping and fees
outside the products, a reconciliation gate and refunds — all as §15.3 sets out, all pure and
tested, and deliberately not yet wired into the writing pipeline (§15.5).

### 15.2 SSRF threat model and the controls built (`net_guard.py`)

Every other connector talks to a host the server configures. WooCommerce is the first where the
*merchant* says where to connect, so the URL is hostile input. What an attacker would try, and what
stops it:

| Attempt | Control |
|---|---|
| `http://`, `file://`, a URL with a path or `?`/`#`, userinfo `https://u:p@host` | Only `https`, host-only URLs are accepted; userinfo, query, fragment and any path beyond `/` are refused |
| `localhost`, `127.8.8.8`, `10.x`, `192.168.x`, `172.16.x`, `100.64/10`, `0.0.0.0`, multicast, reserved | Every address class is refused: loopback, private, link-local, site-local, multicast, reserved, unspecified and anything not globally routable |
| `169.254.169.254`, `fd00:ec2::254`, `100.100.100.200`, `192.0.0.192`, `metadata.google.internal` | Refused by address **and** by name, so a name made to resolve there is refused before resolution too |
| `[::1]`, `[::ffff:127.0.0.1]`, `2002:7f00:1::` (6to4), Teredo | IPv6 is decoded for an embedded v4 address, which is then judged on its own merits |
| `shop.internal`, `shop.local`, `db.home.arpa`, `intranet` | Internal suffixes and single-label names are refused: a public store always has a dot |
| A zone answering with one public and one private address | Every resolved address is validated; one bad answer refuses the name whole, so the next connection cannot be the one that lands inside |
| DNS rebinding — validate, then connect to a changed answer | The network backend resolves, validates and connects in **one call**, so the socket connects to the address just checked. TLS still verifies the merchant's hostname, because httpcore starts TLS with the request origin's host |
| A redirect bouncing the key to another origin | Redirects are never followed; a 3xx is an error, and the request origin is checked against the bound store before the credential is sent |
| A hostile store that hangs or floods | Bounded connect (8 s), read (20 s) and total (30 s) timeouts, and a 4 MB cap enforced **while** the body is read |
| Anything unexpected — resolution failure, an address family we cannot judge | Fails closed: the destination is refused, not allowed |

**Security test results:** 14 guard tests plus 9 client tests in `test_woocommerce.py`, including the
rebinding property (the backend connects to exactly the address it validated), the mixed-answer
refusal, fail-closed resolution, redirect refusal, the oversized body, and the refusal to send the
key to another origin before any request leaves. All pass.

**Known limitation:** the guard cannot help a store whose own DNS is hijacked to another *public*
address; TLS certificate verification is what stands there, and it is on (`verify=True`,
`trust_env=False`, so no environment proxy or CA override applies).

### 15.3 Financial mapping decisions

- **Realised sales.** An order is a sale only when `date_paid_gmt` is set **and** the status is
  `processing` or `completed`. Being paid is not enough on its own and a live status is not enough
  either. `pending`, `on-hold`, `failed`, `trash` and `checkout-draft` map to nothing — not an
  error, not revenue. `cancelled` → `void`, `refunded` → `returned`. An undocumented status is
  refused rather than assumed. **Which statuses count remains the owner's decision** (T0.2);
  widening the set later is additive, because nothing ineligible was written meanwhile.
- **Tax.** `prices_include_tax` honoured: true → the line price is gross and the sale's tax is 0;
  false → the line price is net and the tax is the sum of the line taxes. The fixture proves both
  modes come to the same 30.16.
- **Discounts.** The line discount is `subtotal - total`, in the same gross or net terms as the
  price, and `Sale.discount` stays 0, so a coupon is counted exactly once. Tested against the
  order's own `coupon_lines` total.
- **Shipping and fees** are not products: out of `sale_items`, so product revenue and margin are
  never inflated by postage, and inside the reconciliation sum, so nothing is dropped unnoticed.
  Removing either from the fixture breaks the gate, which is what proves it.
- **Reconciliation gate.** Lines + shipping + fees, each with its own tax, must equal `order.total`
  within 0.011. An order that does not add up is raised for review and **not imported**.
- **Refunds.** A refund is a `returned` sale of its own (`{order}-r{refund}`), with the refunded
  quantities as the store states them. Where the refund states an `amount`, it must agree with the
  lines: the reference says `amount` wins even when it disagrees, so a disagreement is exactly what
  must not be imported quietly. A refund that names no line item cannot be attributed to products
  and is reported instead of being spread across the order by guesswork.
- **Payment methods.** Only gateway ids WooCommerce itself ships are named: `cod` → cash,
  `cheque` → check, `bacs` → other, `paypal` → online. Every third-party gateway id is `other`,
  never `card`: an id says nothing about the instrument. The gateway's own id and title are kept in
  the payment breakdown (T2.3's table), so nothing the store said is discarded.
- **Currency.** Read from the store's own settings, falling back to the currency an order records
  when a read key may not manage the store. When neither answers, the connection is refused rather
  than a currency guessed.

### 15.4 Migration

`api/db/migrations/023_woocommerce.sql` — additive: `pos_wc_credentials` (one row per store origin,
RLS on, privileges revoked, `org_id` restricted so a binding outlives a disconnect) and
`pos_wc_intents` (nonce, organization, user, origin, expiry, `used_at`, RLS on, revoked), plus the
`pos_providers` catalogue row, which is deliberately `coming_soon` and not implemented for users.
Numbering verified against the directory: 018–022 are taken, 023 is this one, **024 stays reserved
for T4.1**. Applied to the disposable container only — not to staging, not to production.

### 15.5 The open decision that blocks importing WooCommerce sales

WooCommerce core has **no cost of goods**. `sale_items.unit_cost` is `numeric(12,3) not null` and
the margin view computes `line_total - unit_cost * quantity` from it. So for a WooCommerce sale
every available option is wrong:

- writing **0** reports the entire sale as margin — which TECHNICAL_DESIGN §4 forbids outright;
- writing **today's product cost** states a cost the sale did not have — also forbidden there;
- writing the cost **as at the sale date** is what the design asks for, but IDRAK keeps no product
  cost history, so there is nothing to read;
- making the column nullable would change an existing financial formula, which this batch may not do.

Rather than pick one, the mapping states the truth — `SaleLine.cost_known = False`, a new additive
field that defaults to `True` so every existing connector is untouched and no content fingerprint
changes — and **no WooCommerce order is written to `sales` in this batch**. The adapter's
`fetch_changes` raises `NotImplementedError('T3.3')`, no sync job is enqueued when a store is
linked, and the connection is created with `autosync: off`.

**Decision needed from the owner before T3.3 can import:** either (a) add a product cost history and
read the cost as at the sale date, (b) accept a documented "cost unknown" representation and the
reporting change that follows, or (c) accept today's product cost for online sales with that stated
in the margin reports. Nothing here presumes the answer.

### 15.6 Verified test results (2026-12-22, PostgreSQL 16.16, synthetic data only)

- `python -m unittest app.services.pos.test_woocommerce` → **51 passed**, 0 failed, 0 skipped.
- `python -m unittest app.services.pos.test_woocommerce_pg` → **32 passed**, 0 failed, 0 skipped.
- Full backend suite → **922 run, 0 failed, 0 skipped** (519 s).
- CI guard loader, verbatim → **400 tests, OK**; `test_woocommerce` and `test_woocommerce_pg` are
  now required modules.
- `npx tsc --noEmit` → exit 0; `npm run build` → exit 0; `npx eslint` over the two frontend files
  this batch changed → **no findings**. The repository-wide lint debt (stale `web/.next-pairing-ui`
  output and 22 pre-existing source findings) is untouched and still open.

### 15.7 Release blockers (all still open)

- **T0.1 / T0.2** need a real merchant account and a real WooCommerce store. Everything here runs
  over a mocked transport, so no real-platform behaviour is verified — including the 200-or-deleted
  callback rule, whether a `read` key may read `settings/general`, and how much history a store
  serves.
- **Real Loyverse catalogue, inventory, payment and webhook behaviour** is still unverified.
- **Vercel cron registration is unverified** — `idrak-api`'s production deployment is still `main`
  at `a22c382`, which predates every cron entry.
- **Cross-source duplicate sales detection is T4.1**; **conflict review has no surface** until then.
- **Migrations 018–023 are applied nowhere but the disposable container.**
- **Parked-connection cumulative recovery limits** need a release-level review.
- **Only Loyverse uses the durable queue**; WooCommerce has no sync path until T3.3.
- **The legacy core-scope assumption** needs real-platform validation.
- **Frontend lint debt** — stale generated build output plus 22 pre-existing source findings.
- **Snapshot ordering depends on the source's clock** (§14.2).
- **Historical cost for WooCommerce sales** — §15.5, the one new blocker from this batch.

## 16. Batch 6 status — T3.3, T3.4 and the unknown-cost assessment (2026-12-22)

### 16.1 What is implemented

**T3.3 — reading a store on a schedule.** Orders are read on the store's own `date_modified_gmt`
axis, in seven-day windows re-entered five minutes before the checkpoint, pages read to the count
the store reports, oldest change first. The window end becomes the next floor, so a boundary order
is read twice and settled by content hash — a duplicate, never a second sale. `has_more` requeues
rather than running past a lease, which is how a long history walks forward one window per claim.
Cancelled and refunded orders are asked for alongside realised ones, because an order that stops
being a sale shows that only as a status change. A refund is read from `/orders/{id}/refunds` only
when the order says it has one, and only once per pass.

**Webhooks, honestly bounded.** IDRAK registers none, and the scope was not widened to make that
possible: creating a webhook is `POST /webhooks`, which a `read` key cannot do. The receiving half
is implemented — `X-WC-Webhook-Signature` is a base64 HMAC-SHA256 of the raw body, compared in
constant time, with only the three documented order topics accepted and everything refused when no
secret is held, so there is no open receiver. WooCommerce has no refund topic at all, so a refund
is always found by polling or by reconciliation.

**T3.4 — catalogue and stock.** A variable product is a container and is skipped; its variations
are read separately and keyed by the same `variation_id` an order line carries, named from the
parent plus its attributes. Drafts are not in the catalogue. Barcodes come from `global_unique_id`.
Stock is written only where `manage_stock` says the store keeps a number — a variation may defer to
its parent — and never otherwise: `stock_status` is a status, and reading `outofstock` as a balance
of zero would invent a count the store never kept. Catalogue and stock passes have their own cursor
keys and their own job kinds, and are now scheduled for WooCommerce as they are for Loyverse.

**The gate on sales.** `pipeline.sales_blocked()` holds `woocommerce` until the cost policy is
settled. It sits at `_process_event`, where every path meets — pull, webhook, reconciliation
recovery alike — not at the callers, so no later route can bypass it, and `run_sync` refuses before
a single request is made. No sync job is queued and the scheduler skips the connection. A blocked
sale leaves no source record either, so once the policy is decided the order imports as new rather
than as an unexplained duplicate.

### 16.2 Defect found and fixed

**A WooCommerce store's branch was created but never mapped.** `finish` created a branch for the
store and recorded `branch_id`, but the identity resolver maps a source's own location id to a
branch through `config.branch_map`, which was empty. Every order and every balance would therefore
have raised `Conflict('branch','unmapped_store')` for ever — correct behaviour by the data-safety
rule, and invisible until T4.1 gives conflicts a surface. The T3.4 stock pass is what exposed it.
Fixed where the store is bound: `branch_map: {origin: branch_id}`, by id and never by name, exactly
as a Loyverse store is mapped. No existing connection is affected (none exists outside the test
container), and a relink merges the key in.

### 16.3 The unknown historical cost — assessment

**The constraint.** `sale_items.unit_cost` is `numeric(12,3) not null` (`001_core.sql`), and
`v_sale_lines` computes `gross_profit = round(line_total - unit_cost * quantity, 3)`. Consumers of
`unit_cost`: `v_sale_lines` and `v_purchases`; `reports/queries.py` (`products`, `categories`,
`below_cost`, `missing_cost`); `services/insights.py` (gross profit, profit, below-cost, purchase
cost drift); `routers/workspace.py` (average cost); `services/salesnet.py` (`SALE_COGS`,
`LINE_PROFIT`); and the assistant's schema description. `purchase_items.unit_cost` is separate and
untouched by any of this.

**What IDRAK already does with a cost nobody recorded.** This question is not new, and the answer
already shipped. The file importer prefers the line's own cost, then the same product's cost on
another row of the file, then the product's current cost — counting the last two as
`cost_estimated` and saying in the code that this is "an estimate, not this sale's historical
cost: counted, not hidden" — and otherwise stores 0 and counts `products_no_cost`. The reports then
disclose it: `missing_cost` counts the lines where `unit_cost = 0` and the revenue they cover, and
the report says, in both languages, that profit on those lines is overstated by whatever the goods
actually cost. A standing note already tells every reader that cost of goods is the cost recorded on
each line at the time of sale, not today's catalogue cost. **So 0 already means "no cost recorded"
across the product, and there is already a merchant-facing disclosure for it.**

**What WooCommerce offers.** Core keeps no cost of goods at all: the product schema has `price`,
`regular_price` and `sale_price`, and no cost field. Cost of goods exists only through paid
extensions (several third-party COGS plugins, each with its own meta key), and an extension's data
reaches the REST API only as `meta_data` with a key IDRAK cannot know in advance. Reading an
unknown meta key as a cost would be guessing. So for a core store, the honest answer is that the
cost is unknown — permanently, not temporarily.

**Can an explicit indicator exist without changing a financial formula?** Yes. A new column
`sale_items.cost_known boolean not null default true` is additive: every existing row is `true`, no
existing view or query selects it, so every number IDRAK reports today — Loyverse, Excel, Lab,
demo — is bit-for-bit unchanged. `model.SaleLine.cost_known` already exists (Batch 5), defaults to
true and is deliberately left out of `canonical()`, so no content fingerprint moves either.

### 16.4 The smallest safe proposal, for approval

1. **Migration 024** (additive, nothing rewritten): `alter table sale_items add column if not
   exists cost_known boolean not null default true`. 024 is currently reserved for T4.1, so T4.1
   moves to 025 — or this takes 025 instead; either is fine, and the plan is updated when approved.
2. **The pipeline writes it** from `SaleLine.cost_known`, which every existing adapter leaves true.
   WooCommerce writes `false` with `unit_cost` left at the column's 0 — not as a claim that the cost
   was zero, but as the placeholder the schema requires beside an explicit "we were not told".
3. **No financial formula changes.** COGS, gross profit, margin and the below-cost report keep
   reading `unit_cost` exactly as they do now. Nothing is recomputed, and no historical row moves.
4. **The disclosure already in place is widened by one clause**, from `unit_cost = 0` to
   `unit_cost = 0 or not cost_known`, in `reports/queries.missing_cost` only — a coverage count the
   merchant already sees, not a total. The existing bilingual note then covers online sales
   verbatim, and the number it quotes becomes exact rather than approximate.
5. **The merchant is told twice**: on the connection itself ("this store does not record product
   cost, so profit on its sales is revenue until you record one") and in the report note that
   already exists. One short line each, no new screen.
6. **Regression tests**: every existing view and report query produces identical output for
   Loyverse, Excel and Lab rows before and after the migration; a WooCommerce line is counted by
   `missing_cost` and excluded from nothing else; `gross_profit` for such a line is unchanged in
   arithmetic and now explained.

What this does **not** do, and would need a separate decision: a product cost history, which is the
only thing that could ever give an online sale its true cost as at the sale date. Until then
"unknown" is the truthful answer, and the proposal above is how IDRAK says it out loud.

**Nothing in §16.4 is implemented.** The gate in §16.1 stays shut until this is approved.

### 16.5 Verified test results (2026-12-22, PostgreSQL 16.16, synthetic data only)

- `python -m unittest app.services.pos.test_woocommerce` → **81 passed**, 0 failed, 0 skipped
  (was 51; +30 for T3.3/T3.4).
- `python -m unittest app.services.pos.test_woocommerce_pg` → **49 passed**, 0 failed, 0 skipped
  (was 32; +17).
- Full backend suite → **969 run, 0 failed, 0 skipped** (310 s).
- CI guard loader, verbatim → **447 tests, OK**. No new module was added this batch, so the guard's
  required list is unchanged and already covers both WooCommerce modules.
- `npx tsc --noEmit` → exit 0; `npm run build` → exit 0. No frontend file changed in this batch, so
  the repository-wide lint debt is untouched and still open.
- **No migration was needed**: the branch-map correction is configuration, not schema. 018–023 are
  taken, **024 stays reserved for T4.1**.

### 16.6 Release blockers (all still open, plus one carried forward)

- **T0.1 / T0.2** — no merchant account and no WooCommerce test store. Everything here is fixtures
  over a mocked transport: no real catalogue, stock level, order, refund or webhook delivery has
  been seen, and the 200-or-deleted callback rule remains the reference's word.
- **Historical cost for WooCommerce sales** — §16.4 awaits approval; until then no online sale is
  written, which is the single largest functional gap in Stage 3.
- **Real Loyverse behaviour** unverified; the legacy core-scope assumption needs real-platform
  validation.
- **Vercel cron registration** unverified — `idrak-api` production is still `main` at `a22c382`,
  predating every cron entry, so none of the scheduling above runs in production yet.
- **Cross-source duplicate detection is T4.1**, and conflicts have no review surface until then —
  which is exactly how §16.2's defect stayed invisible.
- **Migrations 018–023** are applied nowhere but the disposable container.
- **Parked-connection cumulative recovery limits** need a release-level review.
- **Webhook secrets have no screen**: a merchant who creates a hook in WooCommerce has no way to
  give IDRAK the secret yet, so near-real-time updates stay unavailable and polling is the only
  path. Stage 5, or a small endpoint once the cost policy settles.
- **Snapshot ordering depends on the source's clock** (§14.2).
- **Frontend lint debt** — stale generated output plus 22 pre-existing source findings.

---

## 17. Batch 7 status — the cost policy, T4.1 and T4.2 (2026-12-22)

Owner's decision carried into code: **unknown historical costs are recorded as unknown**, not
invented and not a reason to withhold a sale. Nothing in the financial engine changed.

### 17.1 The cost policy, as built

`sale_items.cost_known boolean not null default true` (migration 024) is the whole of it. Three
things make it safe:

1. **The backfill.** `update sale_items set cost_known = false where unit_cost = 0` runs in the same
   migration, so the default cannot promote the existing missing-cost population to "known". A row
   that had no cost before still has none now, by exactly the definition the reports already used.
2. **Nothing computes money from it.** `v_sale_lines.gross_profit`, every COGS sum, the margin
   views and the Excel-owned paths are untouched, character for character. `cost_known` is read
   only where coverage is *counted*: `reports.missing_cost` (which already meant "no cost
   recorded", via `unit_cost = 0`) now counts `unit_cost = 0 or not cost_known`, and
   `insights.headline` gained `lines_without_cost`, `cost_lines`, `revenue_without_cost`,
   `cost_coverage_pct` and `profit_incomplete` as *additional* keys. No existing column moved.
3. **The pipeline never invents a cost.** A line with `cost_known=False` passes `cost=None` to the
   identity resolver, so the product's own cost is left alone — neither zero nor today's figure is
   written as a historical cost. `pipeline.SALES_BLOCKED` is now empty: the chokepoint stays as a
   single place to hold a provider again, but no provider is held, and WooCommerce orders import.

**Where the owner is told.** `reports/builders.py` already says, bilingually, "N of M sale lines
carry no cost … Profit on those lines is overstated by whatever the goods actually cost" — that
disclosure now covers WooCommerce lines without a word changing. The dashboard carries
`profit_incomplete` and `cost_coverage_pct`. `assistant.SCHEMA_DOC` gained `cost_known` and a rule
that a profit, margin or "most profitable" answer touching such lines must state the incompleteness
and must **not** be presented as a finding or a recommendation.

**Stated limitation.** Per-row *estimated* cost is still not recorded anywhere: the file importer
counts estimates in its import statistics only. So `cost_known=true` means "a cost was recorded",
not "a cost was recorded for this sale on its own date". Building that distinction means a product
cost history, which the brief rules out. Nothing here makes it harder to add later.

### 17.2 T4.1 — cross-source duplicates and conflict review

`dedup.py` is pure and database-free. A fingerprint comes from strong evidence only: either an
order number the owner has told us both systems carry (`config.order_ref_field`, limited to
`invoice_number` or `customer_external_id` — fields every sale has), or **all** of the same moment
within 30 minutes, the same total to the fils, the same customer contact (email, else phone,
digits only; never a name) and the same multiset of SKUs or barcodes with quantities. A line with
neither SKU nor barcode disqualifies the whole sale. A walk-in with no contact is never matched.

- **Off by default.** `config.shares_orders` must be exactly `true`. Silence means two separate
  businesses to the owner, and nothing is compared.
- **First source wins.** `_linked_duplicate` runs *before* the sale is written, so the second
  arrival never becomes a sale that has to be taken back: its source record points at the existing
  sale (idempotent on replay) and a `cross_source_duplicate_linked` row, already resolved, records
  what was joined to what.
- **Near matches are never merged.** Same money, same moment, another source, but anything else
  differing → an open `possible_cross_source_duplicate` conflict with its candidates in `details`,
  and **both sales stand**. Deciding it closes the question; it merges nothing. Merging is the
  owner's call in the app, where it is audited.
- **The queue is finally visible.** `GET /integrations/conflicts`, `/conflicts/summary`,
  `POST /integrations/conflicts/{id}` (manager only, audited) and the screen at
  `app/integrations/review`, linked from the integrations page by an open-count banner. Unmatched
  products and unmapped legacy stores — recorded faithfully since Batch 1 and seen by nobody — now
  reach the client.

### 17.3 T4.2 — inventory authority

`pos_inventory_authority(org_id, branch_id)` — the pair is the primary key, so "at most one
authority per branch" is the database's rule, not code's. Deviation from the plan and why: a
Loyverse connection maps many stores to many branches, so the suggested per-connection scalar
cannot express this. **No row means no authority declared**, which is how every existing connection
behaves today and keeps behaving. Once an owner names one:

- an absolute balance from another source goes to `pos_inventory_observed` (comparison only;
  nothing joins it to stock, value or profit) and `inventory_levels` is untouched;
- a **sale** from a non-authoritative source is recorded in full — revenue is never withheld — but
  does not move the stock, and its reversal path is symmetric, so an update cannot give back stock
  it never took;
- `POST /integrations/inventory-authority` sets or clears it, manager only, audited
  (`pos.inventory_authority_set` / `_cleared`); a disconnected connection cannot be named.

### 17.4 Migration 024

Additive only: the `cost_known` column plus its backfill and partial index; `pos_sale_identity`
(unique `(org_id, fingerprint)`, composite tenant FK to `pos_connections(org_id, id)`);
`pos_conflicts.details jsonb`; `pos_inventory_authority`; `pos_inventory_observed`. RLS enabled and
`anon`/`authenticated` revoked on all three new tables. No drop, no rename, no destructive update.
Applied **only** to the disposable container — not staging, not production.

### 17.5 Verified test results (2026-12-22, PostgreSQL 16.16, synthetic data only)

- Full backend suite: **1033 tests, 0 failures, 0 skips** (`python -m unittest discover -s app`).
- New: `test_dedup.py` **23**, `test_dedup_pg.py` **28**, 12 endpoint tests in
  `test_integrations.py`.
- CI guard as the workflow runs it: **511 tests, OK**, with `test_dedup` and `test_dedup_pg` added
  to the required-module list.
- Frontend: `tsc --noEmit` clean, `next build` clean, `eslint` clean on both changed files.

**Four Batch 6 tests were rewritten, not deleted.** `BlockedSalesTests` asserted the gate the owner
has now lifted; it is `UnknownCostSalesTests`, holding the policy that replaced it — the order
imports, every line carries `cost_known=false`, no product gains a cost, and the reports count the
lines as missing one. `insights.headline` reads its new keys with `in` so a caller supplying its own
row is unaffected.

### 17.6 Release blockers (all still open)

T0.1/T0.2 need a real merchant and a real store: no real catalogue, stock level, order, refund or
webhook delivery has been seen, and **no real cross-source duplicate** — the fingerprint's
tolerance and evidence are tuned against fixtures. Vercel cron registration is still unverified
(`idrak-api` production is `main` at `a22c382`). Migrations 018–024 are applied nowhere but the
container. Parked-connection cumulative recovery limits still need their release-level review. The
legacy core-scope assumption, the frontend lint debt and snapshot ordering's dependence on the
source's clock all stand. New, smaller: the cross-reference cannot read an order number carried in
a receipt's free-text note, because the canonical sale has none; and there is still no screen for
a WooCommerce webhook secret, so polling remains the only path.

## 18. Batch 8 status — Stage 5: T5.1, T5.2 and T5.3 (2026-12-22)

### 18.1 What a merchant now sees (T5.1)

Exactly two platforms. `vendors.tsx` holds Loyverse (`kind: "pos"`) and WooCommerce
(`kind: "store"`) and nothing else; the six "coming soon" cards, the `ComingSoon` component and
its render site are gone, and a source-level guard fails if any of those vendor names returns.

**WooCommerce reached the client path for the first time here.** T3.1 and T3.2 built the whole
server side and the callback page, but the wizard never offered it: a merchant could not have
linked a shop if they tried. The wizard now has an Online Store step that takes the shop's own
address, calls `/integrations/woocommerce/begin`, checks the returned authorize URL is `https:`
and on the store's own `/wc-auth/` path before leaving, and says plainly — before the merchant
commits — that WooCommerce keeps no cost of goods, so profit on those sales is marked incomplete
rather than guessed.

**The Lab and the API-key store left the client path without leaving the product.** Both are
gated on `?internal=1`, in the spirit of the existing `?pairing=manual` fallback: QA keeps them,
every existing Lab connection keeps syncing, renaming, testing and reconnecting exactly as before,
and no server behaviour, table or row was touched. The navigation never had a Lab entry.

Type-before-platform and the four-phase stepper are unchanged. The header action now reads
"Connect another account" / «ربط حساب آخر» once one system is linked, so multi-account is named
and not merely possible. The conflict review screen, written in Batch 7, is reached from a banner
on the integrations page and speaks in a shopkeeper's words — a guard fails if "fingerprint",
"lease", "org_id" or similar ever appears there, and an unrecognised reason code now reads "needs
a look" instead of echoing an internal name.

### 18.2 The four states, derived and not assumed (T5.2)

`api/app/services/pos/coverage.py` is the whole derivation, and every connection the API returns
carries `status_detail`. The order is deliberate, because a merchant can only do one thing next:
disconnected → **needs reconnection** (a recorded auth error, or a consent that does not cover
what the connector needs — no amount of waiting grants a scope) → **syncing** (a `pos_jobs` row
genuinely leased, fenced on `lease_until > clock_timestamp()`) → **update delayed** (a recorded
error, records that could not be imported, no success yet, or a `last_success_at` older than 36
hours) → **connected**. Reconnection outranks everything else.

Coverage is read from the consent that was actually granted: a Loyverse link without `ITEMS_READ`
reports no cost, because the cost lives on the item; without `INVENTORY_READ` it reports stock as
**unavailable**, never as zero. WooCommerce reports no cost of goods and *partial* stock, since
only products with `manage_stock` have a quantity. Neither platform claims expenses.

`updates_by` is honest by construction: no WooCommerce webhook secret is stored anywhere in this
codebase and a `read` key cannot create a hook, so a WooCommerce store can only ever report
`polling`, never near-real-time. The only time shown anywhere is `last_success_at`. There is no
percentage, and a guard fails if one appears. `status_detail` carries no token, no cursor and no
secret; a cashier sees the state and not the granted-scope list.

### 18.3 The engines, frozen (T5.3)

`api/app/routers/test_engine_parity.py` reuses the Phase 2 synthetic shop — the same frozen
dataset the Reports Centre is already tested against — reads every report and the Dashboard,
imports Connect data through the real pipeline, and reads them all again. An online order imported
today moves no figure in an earlier window, by a single fils. A replay moves nothing, the stock
snapshot included. Another business sees no change at all. An unknown cost appears as
`lines_without_cost` and `revenue_without_cost` with `profit_incomplete` true and coverage under
100%, and never as pure margin; the catalogue cost of the matched product is not written by the
import. Excel-owned rows are byte-identical before and after. Cross-source matching stays off for
a shop that never asked, even when two sources carry identical evidence. Only the branch's
authority writes the stock of record; a non-authoritative connection's snapshot lands in
`pos_inventory_observed`. **No formula, engine, report or view was changed in this batch.**

One honest refinement: the "untouched window" comparison covers the period-scoped reports. A stock
report is a snapshot of *now* by design (`period_scoped=False`), so a real sale today really does
change it — that is the engine working, and the replay test covers it instead.

### 18.4 Tests and checks actually run

- `app.services.pos.test_coverage` — 27 unit tests, OK.
- `app.routers.test_engine_parity` — 14 PostgreSQL tests against the disposable container, OK.
- `app.routers.test_integrations` — 32 tests, OK (5 new for `status_detail`).
- Full backend: `python -m unittest discover -s app -p "test_*.py" -t .` → **1079 tests, OK, 0
  skipped**, against PostgreSQL 16.16 on `127.0.0.1:55432`, synthetic data only.
- CI guard, run exactly as the workflow runs it → **557 tests, OK, 0 skipped**.
- `web/scripts/connect-ui.test.mjs` → **12 passed** (Node's own runner, no new dependency), now a
  CI step.
- `npx tsc --noEmit`, `npx eslint` on every changed file, `npx next build` → all clean.

### 18.5 Migrations

**None.** Stage 5 needed no schema change; 018–024 are unchanged and still applied only to the
disposable container.

### 18.6 Release readiness

Implementation of the planned batches is complete. Production readiness is not, and the gap is
entirely the one that has stood since Batch 1: nothing here has met a real merchant, a real shop,
a real webhook delivery or a real duplicate. Stated per item:

| Item | State |
|---|---|
| Real Loyverse merchant testing | **BLOCKED** — no account; T0.1 |
| Real WooCommerce store testing | **BLOCKED** — no store; T0.2 |
| OAuth and callback verification | **NOT VERIFIED** — fixtures only; the 200-or-deleted callback rule is from the reference |
| Webhook vs polling-only | **NOT VERIFIED** for Loyverse; for WooCommerce, polling is the truth and the UI says so — no secret can be entered anywhere |
| Cross-source matching on real receipts | **BLOCKED** — the 30-minute tolerance is tuned against fixtures alone |
| Real inventory authority and stock ordering | **NOT VERIFIED** — ordering depends on the source's clock |
| Cost coverage and profitability disclosures | **PASS** on synthetic data, engine parity included |
| Parked-connection cumulative recovery limits | **BLOCKED** — owner review still outstanding |
| Legacy OAuth core-scope assumption | **NOT VERIFIED** — needs a pre-expansion connection |
| Actual Vercel cron configuration | **BLOCKED** — `idrak-api` production is still `main` at `a22c382`, predating every cron entry; verify with `vercel crons ls` or the production build's `.vercel/output/config.json` |
| Migration review and ordering 018–024 | **PASS** for review and local replay; **NOT VERIFIED** on staging or production, where none is applied |
| Security review and credential handling | **PASS** by inspection and test — no token, cursor or secret reaches a browser; no credential in any commit |
| Frontend lint debt | **BLOCKED** — the 22 pre-existing findings and the stale generated output are untouched by choice |
| UI layout, RTL/LTR, mobile in a browser | **NOT VERIFIED** — needs a signed-in session against a running API; invariants and the production build are what stand in |

Nothing in Stage 5 changes the earlier blockers, and they all remain open: §17.6 still applies.

## 19. Release-readiness review (2026-12-22) — development frozen at `f04c111`

No feature work. One confirmed defect was fixed (§19.3); everything else here is a finding, a
measurement or a checklist. The checklists themselves live in `RELEASE_READINESS.md`.

### 19.1 The intermittent failure: not reproduced, cause unknown

One combined-guard run during Batch 8 reported `FAILED (failures=1)` out of 557 tests. Only the
summary was captured — the failing test's name was never printed to a file — so there is no log to
read. The investigation was therefore reruns, and the count now stands at **eight consecutive
clean runs of the same suite against the same container** — three during Batch 8, one of them
logged in full, and five logged here — each `557 tests … OK, 0 skipped`. Alongside them: two clean
full-suite runs (1,079 and 1,082 tests) and two clean CI runs of the same 557.

A static search for the obvious cause found almost nothing to blame: within the guard suite only two
places read the real clock, `test_pos.py:162` (constructs an event; no boundary) and the parity
suite's coverage check (36-hour freshness, nowhere near its edge), and each PostgreSQL test case
builds its own `idrak_test_<hex>` database, so two runs cannot collide.

**Conclusion: unknown, and deliberately not dressed up as understood.** It is a single unreproduced
observation. What would settle it is keeping the full output of every CI run — the workflow already
runs at `verbosity=2`, so a future occurrence will name the test in the run log. Treat a second
occurrence as a real signal and read that log; a single unexplained failure in more than 6,500
observed test executions is not evidence of a defect, and it is not evidence of its absence either.

### 19.2 Parked-connection recovery: bounded per day, unbounded across days

Measured, not inferred. A probe parked a connection with `worker_error`, aged it past the cool-off,
and ran the readmission five times as five consecutive days would: it succeeded **every time**
(`True` on days 1–5), leaving one additional `pos_jobs` row per day.

So, precisely:

- `jobs.READMIT_AFTER` is 6 hours, and `readmit_parked` inserts **one** job per call.
- Readmission is only reached from a reconciliation pass, and `schedule_maintenance_due` queues a
  pass at most every **24 hours** per connection. So the real rate is one readmission per day.
- Each readmitted job may then spend up to `max_attempts` (8) attempts with equal-jitter backoff
  capped at 30 minutes.
- **There is no cumulative cap.** A permanently broken connection is retried about 8 times a day,
  every day, for as long as it exists.
- Revoked credentials (`reconnect_required`), disconnected connections and source outages
  (`temporarily_unavailable`) are excluded, as the approved decision required.
- No code anywhere prunes `pos_jobs`, `pos_reconcile_runs` or `pos_sync_errors`, so the row growth
  from the above is permanent.

Whether that is right is the owner's call and was always listed as one. Two observations for that
decision: the daily cost is small and inside the shared rate budget, and a transient infrastructure
fault that heals after a week is exactly what this behaviour rescues; against that, a connection
broken for good is never escalated to the merchant beyond its "Update delayed" badge, and the row
growth is unbounded. **No recovery policy was changed here.**

### 19.3 Confirmed defect, fixed: profit was shown without its cost warning

The approved cost policy requires that "profitability outputs affected by missing costs must be
clearly identified as incomplete". That held in the profitability report and in the assistant's
rules. It did **not** hold in three other places where profit is presented:

- the **Business Overview** report (gross profit and gross margin KPIs),
- the **Branch Performance** report (gross profit KPI),
- the **web Dashboard**, whose API payload has carried `profit_incomplete` and `cost_coverage_pct`
  since Batch 7 and whose screen rendered neither.

A shop with an online store linked would therefore have read an inflated gross profit and margin on
the app's most-read screen with nothing to say so. That is a release blocker against a stated
acceptance requirement, and the correction is narrow: a disclosure, not a formula.

`_cost_coverage_note()` turns the counts the headline already returns into the sentence beside the
number, so **no new query** is added; both reports already call `I.headline`. The Dashboard shows
the same thing above the KPI row when `profit_incomplete` is set, naming the coverage share. The
warning is silent where every line carries a cost. Nothing else changed: no formula, no engine, no
report arithmetic, and `sale_items.unit_cost` is untouched.

Three regression tests in `test_engine_parity.py` now cover it: every profit-bearing report says so
when a WooCommerce sale is present, none of them cries wolf when coverage is complete, and the
dashboard payload carries the same answer.

### 19.4 Frontend lint debt, counted

`npx eslint .` reports 8,916 problems. Attributed by directory: **8,894 of them are in
`.next-pairing-ui`**, a generated build output that is untracked and matched by `.gitignore`
(`.next-*/`) — it reaches no commit and no deployment, and is linted only because the eslint config
does not ignore it. The 999 "errors" in that total are all inside it.

**Source is `src/`: 0 errors, 22 warnings**, unchanged from Batch 4's count, across 13 files:
11 × `@typescript-eslint/no-explicit-any`, 9 × `react-hooks/set-state-in-effect`, 2 ×
`@typescript-eslint/no-unused-vars`. None is in Connect code; none affects behaviour, types or the
production build.

**Release-blocking: none of it.** Non-blocking maintenance: adding `.next-*/` to the eslint ignore
list so a real finding is not buried under 8,894, and a pass over the 22 warnings. Neither was done
here, because neither was asked for and both are outside a frozen scope.

### 19.5 Other findings from this review (no change made)

1. **`CRON_SECRET` makes scheduling look dead.** `cron_authorized` requires a secret of at least 32
   characters and a constant-time match; a missing or short secret answers 401 on every cron route.
   From outside, that is indistinguishable from "crons were never registered". Both must be checked,
   in the order given in `RELEASE_READINESS.md` §5. Failing closed is correct; the ambiguity is the
   finding.
2. **024 is the one migration with locking weight.** `migrate.py` wraps each file in a single
   transaction, so 024's `update sale_items set cost_known = false where unit_cost = 0` holds its
   locks until the whole file commits, and the `sale_items` index builds without `CONCURRENTLY`.
   On a large table that needs a counted row estimate and possibly a batched backfill outside the
   migration. Written up in §4.3 with the count to run first.
3. **No down migrations exist.** The rollback in §4.6 is manual DDL, and dropping the Connect
   tables after any Connect sale has been imported risks a re-import creating duplicates — so
   rolling back the application and leaving the additive schema in place is the safer order.
4. **A copy drift.** The WooCommerce callback page's error text still says "Start again from
   'Connect a new system'", while the button now reads "Connect another account" once a system
   exists. Cosmetic, bilingual in both places, not fixed under a freeze.
5. **`pos_wc_intents` has no cleanup.** Expired intents accumulate; the table is tiny and indexed
   on `expires_at`, so this is housekeeping, not a risk.

### 19.6 What this review did not change

No platform, feature, framework, architecture or financial formula. No retry policy. No migration.
No production or staging system was touched, no production database read, and the 32 protected files
were neither opened nor staged.

## 20. The defects a real WooCommerce store found, and their corrections (2026-12-22)

A live WordPress 7.2 / WooCommerce 11.4.1 shop was linked, read and broken on purpose. Five defects
were confirmed there (§20.1–§20.5), two more surfaced while proving the corrections (§20.6), and all
were fixed and re-verified against the same shop. Everything below was observed, not inferred; where
something is still unproven it says so.

### 20.1 D1 — a linked store imported nothing, for ever

**What happened.** `finish()` wrote `auto_sync: False`, `autosync: 'off'` and
`sync_pending_task: 'cost_policy'` — the gate from Batch 6, left behind when Batch 7 answered the
cost question — and no `import_since`. So no scheduler would touch the connection, and had one
touched it, `fetch_changes` would have started its window at `now`, reading an empty slice of time
while every order already in the shop stayed invisible. In the first live run the store imported
**0 of 11 orders** and only began importing after a hand-written database row.

**The correction.** The gate is gone. A linked store is written `auto_sync: True`,
`autosync: 'polling'` — polling, said plainly, because a read-only key cannot create a webhook — and
an `import_since` floor from the **approved history policy already in the codebase**
(`loyverse_oauth.import_start`: 30 days by default, up to 36 months, clamped), computed *before* the
intent is spent so a bad range cannot burn the owner's approval. `POST /woocommerce/connect` now
accepts `import_months` / `import_since` on the same terms as every other source, and the reply
states the floor the connection ended up with.

**Reconnection.** The same connection id, the same branch and branch map, and the **earliest** of the
two floors: reconnecting never narrows history already imported. A store linked before the cost
decision has its stale `sync_pending_task` cleared on reconnect. Proven live: a six-month floor
survived a reconnect that asked for the 30-day default.

**One thing deliberately changed from the Loyverse shape.** The first pass is queued as
`incremental`, not `initial_import`. WooCommerce has no historical endpoint — `initial_events` is
empty by design and the history is walked forward from the floor — so an `initial_import` would spend
the first pass setting a cursor, read nothing, and report success having imported nothing. Observed
exactly that before the change.

### 20.2 D2 — imported sales moved stock the shop already keeps

**What happened.** `pipeline` defaults `sales_adjust_inventory` to `True`, and the WooCommerce
config never said otherwise, so every imported order subtracted its quantities from a balance the
inventory pass had just read from the shop. The live run ended with **BLEND-FINE at −3.000** and a
*service* (`TRAIN-1H`, which WooCommerce tracks no stock for at all) at **−1.000**, and BEANS-1KG at
28 against the shop's 27.

**The correction.** One key: `'sales_adjust_inventory': False`, exactly as `store_key`, `pairing` and
the generic connection route already set it for every other source that owns its stock. The shop's
own balance is the balance of record; a product the shop does not track has no row at all —
unavailable, never zero and never negative.

**Proven live, in the order that matters.** A snapshot of 37 was read; order 39 (2 × BEANS-1KG) was
then imported and the balance **stayed 37**; the next inventory pass read the shop's own 35 and wrote
**35, not 33**. `TIN-LTD` and `TRAIN-1H` have no stock row.

### 20.3 D3 — a revoked key read as "update delayed", with no way back in

**What happened.** On the in-process path the connection's `last_error` was set to the source's own
sentence ("the store rejected the API key") instead of the canonical code. `coverage.state` matches
`last_error` against `RECONNECT_ERRORS`, so a dead connection reported **update_delayed** and the
merchant was offered nothing to act on.

**The correction.** The job row keeps the source's words, which is what support reads; the connection
keeps the canonical code, which is what the client-facing state is derived from. One parameter.

**Proven live on both paths** after deleting both API keys at the shop: queued →
`reconnect_required`, state `needs_reconnection`; the merchant's own "Sync now" → the same, with
"the store rejected the API key" preserved on the failed job. Reconnecting restored it.

### 20.4 D4 — an amount-only refund was refused invisibly

**What happened.** WooCommerce lets a shopkeeper refund a sum without saying which items it covers,
and that is the ordinary gesture in wp-admin. Such a refund cannot be attributed to products and
inventing an allocation is exactly what must not happen — so it was refused. But it was refused into
`pos_sync_errors` only, where no merchant can see it.

**The correction.** The rule is unchanged: nothing is allocated, no formula is touched. What changed
is that the refusal is now **visible**. `NoRefundLines` (still an `InvalidEvent`, so every existing
caller keeps refusing it) lets the adapter route it to `UnattributableRefund`, whose `validate()`
raises `Conflict('refund', 'refund_without_lines', …)`, which the existing pipeline records as a
conflict under the refund's own id. The review screen says, in both languages: *"This refund was
recorded as an amount, without saying which items it covers, so it was not taken off any product.
Re-enter it in your store against the items refunded."*

**Proven live.** Two such refunds (`32-r33`, `23-r35`) stand open in the merchant's review queue, and
nothing financial was written from either.

**The limitation that remains.** A refund given as an amount is still not in the sales figures. The
merchant must re-enter it against items, or accept that revenue is overstated by that amount. IDRAK
will not guess which products a sum refers to.

### 20.5 D5 — in production nothing scheduled a WooCommerce sales pass

**What happened — and a correction to the earlier report.** The first live report said catalogue and
inventory were unscheduled too. That was wrong: `schedule_streams_due` already admitted WooCommerce,
and the earlier run simply never called `/cron/connect-maintenance`, which is the cron that queues
them. What *was* Loyverse-only is `schedule_due`, the **sales** scheduler. Locally the in-process
`auto_sync_loop` in `main.py` covered WooCommerce, which is why the first run appeared to sync; that
loop does not run on a serverless deployment (`db.SERVERLESS`), so in production a linked store would
have polled for orders never.

**The correction.** One list, `jobs.QUEUED_PROVIDERS = ("loyverse", "woocommerce")`, used by
`schedule_due`, with `main.py`'s fallback loop excluding exactly those providers — so no connection
is ever driven by two schedulers at once. No second scheduler, no parallel architecture. Linking also
queues the catalogue and the stock, as the Loyverse flow does.

**Proven live, on the production path only** (`POS_AUTOSYNC=0`, so the in-process loop was off): a
new paid order placed at the shop was picked up by `/cron/connect-sync` reporting `scheduled: 1`,
imported by the ordinary worker with the shop's exact total, and four further rounds added nothing.
`reconcile` and `webhook_health` remain Loyverse-only, which is in scope for neither this batch nor
a source with no webhooks; the incremental window's own overlap covers missed orders.

### 20.6 Two defects found while proving the corrections

1. **A resolved event left its error row open for ever.** Conflicts were cleared when an event
   finally imported; the `pos_sync_errors` row it was filed under was not. A stock balance that
   arrived before its product (the ordering the new scheduling makes possible) therefore held a
   healthy shop at **update_delayed** permanently. Fixed in the same statement block that clears the
   conflict, and proven live: four stale `unmatched_product` errors moved to `resolved` the moment
   the next balance applied.
2. **The connect reply echoed the requested floor, not the stored one.** On a reconnect that asked
   for less history than the connection already had, the reply said 30 days while the connection kept
   six months. The client shows this value, so it now reports the effective floor.

### 20.7 W1–W16 on the live shop — one verdict each

Store `fleece-trivia-usa-involves.trycloudflare.com` (WordPress 7.2, WooCommerce 11.4.1, JOD, three
decimals), isolated database `idrak_wootest2`, migrations 001–024, synthetic data only.

| # | Verdict | Evidence |
|---|---|---|
| W1 | **PASS** with one nuance | Real consent screen listed four read permissions; key `permissions = read`; coverage `sales yes / catalog yes / inventory partial / cost no`; `automatic_updates: true`; six-month floor. State reads `update_delayed`, not `connected`, while two records await review — honest, by T5.2's own rule that something to act on outranks a green tick |
| W2 | **PASS** | Order 39 placed and paid at the shop; `/cron/connect-sync` reported `scheduled: 1`; imported at 25.000 = source, `cost_known false` |
| W3 | **PASS** | Dashboard `profit_incomplete 1, cost_coverage_pct 0.0, lines_without_cost 9 of 9, revenue_without_cost 185.1`; all three profit-bearing reports carry the incomplete-cost sentence |
| W4 | **PASS** | Orders 28, 29, 30, 31, 40 (pending, cancelled, failed, on-hold) and 22 (processing, unpaid) are absent from `sales` |
| W5 | **PASS** | Line-attributed refund 37 imported as `21-R37` at −14.500, order 21 intact; the two amount-only refunds stand in review (§20.4) |
| W6 | **PASS**, convention documented | Every mapped total equals the source total to the fils. On a tax-inclusive order (38: total 12.500, source `total_tax` 1.724) IDRAK records `tax 0.000` — the tax inside the price is not separated. **Pre-existing and system-wide**: Loyverse does the same (`tax = added_tax`). Not changed. A merchant on inclusive pricing reads zero tax collected on online sales |
| W7 | **PASS** | Order 36: coupon 0.900 deducted once — line 4.500×2, line_total 8.100, sale discount 0.000, 8.100 + 1.296 = 9.396 = source |
| W8 | **PASS** | Managed stock follows the shop exactly (41 → 39 → 37 → 35 as the shop changed); untracked `TIN-LTD` and `TRAIN-1H` have no row at all. A sale already reflected at the source does not reduce stock again (§20.2) |
| W9 | **PASS** | `BLEND-WHOLE` (10.000) and `BLEND-FINE` (10.500) are their own products; the parent `BLEND` is absent |
| W10 | **PASS** | Order 39's quantity changed at the shop to 3 (total 43.500); re-read on `date_modified_gmt`, the single sale was updated in place — one row, quantity 3, total 43.500 |
| W11 | **PASS** | Four further full rounds after the import: sales 11, items 11, products 7, stock rows 4, source records 23 — unchanged |
| W12 | **PASS** | Both API keys deleted at the shop → queued and in-process paths both record `reconnect_required`, state `needs_reconnection`; reconnect restored the same connection (§20.3) |
| W13 | **PASS** | `https://example.com` → 400 "No WooCommerce REST API was found at this address"; nothing stored |
| W14 | **PASS** | Six refusals, all 400, nothing stored: loopback with a path, 192.168 private, 169.254.169.254 metadata, `::ffff:127.0.0.1`, http scheme, credentials in the URL. No success of any kind |
| W15 | **PASS** | A second business → 409 "This store is already linked to another business"; its connection list is empty |
| W16 | **PASS** | `updates_by: polling` throughout; no screen claims near-real-time updates; there is still nowhere to enter a webhook secret |

Sixteen scenarios, sixteen verdicts, no scenario counted twice and none left implicit — which the
first report did not manage.

### 20.8 What is still not proven

- **T0.1 / T0.2 stand.** This is one synthetic shop on one machine. No real merchant's catalogue,
  no real traffic, no real webhook delivery, no real cross-source duplicate.
- **The callback rule is still undocumented.** The reference says nothing about what WooCommerce does
  when the callback does not answer 200. Ours answered 200 and the key survived; nothing contradicts
  the assumption and nothing confirms it.
- **Vercel cron registration** remains unverified: `idrak-api`'s production deployment is still `main`
  at `a22c382`, which predates every cron entry. Until that is settled, none of the scheduling proven
  here runs in production — and D5's whole point is that the queue, not the in-process loop, is what
  production uses.
- **Shipping** stays out of `sale_items` (order 25: 14.500 goods-only against the shop's 17.400).
  Documented, unchanged, and visible to any merchant comparing the two numbers.
- Migrations 018–024 are applied to the disposable container only. Conflict review has a screen but
  no decision actions. `reconcile` does not run for WooCommerce. The frontend lint debt is untouched.

## 17. What a real Loyverse merchant found (2026-12-22)

A live shop was linked through the ordinary consent screen - ten read scopes, a
real token exchange, Loyverse's own signed webhooks - and L1 to L8 were run
against it. Four things were wrong, and none of them could be seen with a mocked
transport, because each needed a real consent, a real webhook registration and a
real sales window in the same run.

**The sales pass was wiping the catalogue and stock checkpoints.** `pipeline.py`
replaced the whole cursor at both sales write sites while the stream passes merge
into it, so every sales window deleted `catalog_checked_at` and
`inventory_checked_at`. Maintenance then re-queued both streams on every single
invocation - six rounds out of six - which in production drains the merchant's
hard budget of 300 requests per 300 seconds and can starve the sales sync that
shares it. Both writes now merge, and the next round queued nothing.

**The integrations list told the merchant their data was unavailable.** The list
endpoint never attached `permissions`, so `coverage._loyverse` defaulted every
capability to false: the list said catalogue, stock, cost and staff were
unavailable while the detail view of the same connection said all four were
available, with cost importing at 100% coverage. Coverage is now derived from the
granted consent wherever it is shown, which is what T5.2 asked for.

**A connection with three live signed webhooks reported "polling".** The hook ids
were recorded against the credentials, where `coverage.updates_by` cannot see
them, and `assert_webhook`'s healthy path returned before recording anything. A
connection now records which EVENTS it is subscribed to; the ids stay with the
credentials, where secret-bearing material belongs.

**Stock was invented, and negative.** The worst of the four. Loyverse's
`connect()` never set `sales_adjust_inventory`, and the pipeline defaults it
true, so sales decremented a balance the shop owns. The shop tracks stock for
neither of its items and reports no level rows at all, yet IDRAK held -9.000 of
one and -1.000 of the other, the second from its very first sale. Nothing would
ever have corrected it, because a snapshot never arrives for an item nobody
counts. Migration `025_loyverse_inventory_authority.sql` sets the flag on
existing connections and deletes the rows that were never reported (those with a
null `snapshot_at`, which exist only because a sale moved them); `connect()`
sets it for new ones. Stock now comes from snapshots alone - true as at its
`snapshot_at`, up to a day stale between passes, and absent where the shop keeps
no count. That is the trade this makes, and it is the one T4.2 asks for: one
authority per organization and branch, and IDRAK is not it.

### What the live run proved
L1, L2, L3, L4, L7 and L8 pass on real data. Receipts match the source to the
fils, including a split tender (cash 1.250 + card 1.250 = 2.500, two rows, one
sale, total unchanged). A REFUND receipt becomes its own `returned` document and
the engine deducts it correctly. Cashier attribution resolves on every row.
Loyverse's own servers delivered signed notifications that `verify_signature`
accepted, and with `POS_AUTOSYNC_WEBHOOKS=on` a receipt rung up at the till
reached IDRAK through the webhook and the durable queue, the in-process loop
staying off - so near-real-time is demonstrated, not asserted. Repricing an item
moved `products.cost` and left all seven historical `unit_cost` values and all
twelve engine figures identical to a baseline frozen beforehand.

### What it did not prove
L5, L6, L10 to L14 need actions the shop has not performed (a second store, an
unknown store, revocation, re-grant, webhook deletion, a day's gap, a second
account). L9 is partial: "a snapshot arrives and the level follows it" is still
fixtures only, because the shop tracks no stock. **L15 is impossible** - it needs
a connection created before Batch 3, and none exists in any environment reachable
from here. Six months of history took about 186 scheduled invocations at one day
per window, which is not a defect but is worth knowing before a merchant with
real volume links a shop.

Verification after the fixes: backend **1104 tests, 0 failures, 0 skips** against
PostgreSQL 16.16; the CI guard **582**, extended to require the two new
regression classes by name; `tsc --noEmit` clean, `next build` compiled, UI guard
12/12. Migrations 018-025 are applied to the disposable container only.
