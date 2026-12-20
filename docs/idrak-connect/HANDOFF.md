# Phase 3 — Handoff

Written 2026-12-20 at the end of a time-boxed preparation session (~30 minutes). **Technical
preparation only. No Phase 3 code was written.**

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
