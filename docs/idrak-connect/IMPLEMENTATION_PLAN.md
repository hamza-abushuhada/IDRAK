# Phase 3 — Implementation plan

Ordered by dependency. Each task is written so Claude or Codex can execute it **without redoing
the audit**: read CURRENT_STATE.md for what exists, DATA_COVERAGE_MATRIX.md for what the platforms
expose, TECHNICAL_DESIGN.md for the decisions.

Conventions for every task: no change to `main` directly · migrations are additive and reviewed
separately (`python db/migrate.py` is never run automatically) · no secrets in the repo · the
existing financial formulas and engines are not touched.

Migration numbers below are the ones actually taken: Stage 1 landed as `018_connect_jobs.sql` and
`019_connect_identity.sql`, so the numbers this plan first reserved (015–018) are spent. Before
adding a migration, read `api/db/migrations/` and take the next free number — the numbers quoted in
later tasks are placeholders, not reservations.

Legend for **Blocked by**: `T<n>` = task number; `Q<n>` = an open question from
DATA_COVERAGE_MATRIX §A.6 / §B.6; `U` = a user decision listed in HANDOFF.

---

## Stage 0 — Decisions and access (no code)

### T0.1 — Obtain real test accounts
- **Goal:** a Loyverse merchant account and a WooCommerce store usable for integration testing.
- **Why first:** everything marked X in CURRENT_STATE and every Q in the matrix needs them, and
  mock tests alone are **not** evidence of commercial readiness.
- **Deliverable:** credentials held outside the repo; a note in HANDOFF saying they exist.
- **Risk:** Loyverse API access may require a paid plan or add-ons (Q1) — discover this before
  building, not after.
- **Acceptance:** OAuth round trip completes on Loyverse; `GET /wp-json/wc/v3` responds on the store.

### T0.2 — Answer the blocking platform questions
- **Goal:** resolve Q1–Q6 (Loyverse) and Q1–Q7 (WooCommerce) against those accounts.
- **Most important:** Loyverse API/plan gating; whether a WooCommerce `read` key can create
  webhooks (decides §4 option A vs B); which WooCommerce statuses count as realised sales.
- **Deliverable:** the answers appended to DATA_COVERAGE_MATRIX with the date tested.
- **Acceptance:** no Q remains "unknown" that a later task depends on.

---

## Stage 1 — Foundations (no user-visible change)

### T1.1 — Durable job table and worker
- **Goal:** sync that survives a closed browser, a timeout and a crash.
- **Files:** `api/db/migrations/018_connect_jobs.sql`; new
  `api/app/services/pos/jobs.py`; `api/app/routers/integrations.py` (cron + enqueue endpoints).
- **Tables:** `pos_jobs` as specified in TECHNICAL_DESIGN §6.1 (RLS enabled, no policies,
  privileges revoked from `anon`/`authenticated` — follow migration 007's pattern).
- **Reuse:** `pipeline.run_sync` unchanged as the unit of work; `pos_source_records` already gives
  idempotency; `pos_sync_jobs` stays the per-attempt record.
- **Changes:** claim with `FOR UPDATE SKIP LOCKED` + lease; exponential backoff with jitter;
  `SourceAuthError` → no retry + connection marked needs-reconnection; `SourceTemporaryError` →
  retry; per-`account_ref` Loyverse rate budget (300/300 s).
- **Blocked by:** —
- **Risks:** a 5-minute Vercel function ceiling means a worker invocation must re-enqueue rather
  than loop; lease expiry must be longer than the longest single window.
- **Acceptance:** killing a worker mid-run leaves the job claimable again and produces no duplicate
  sale; a 429 from the source delays rather than fails; an auth error does not retry.
- **Tests:** real-Postgres tests for claim/lease/expiry/backoff; a concurrency test proving two
  workers never process one job.

### T1.2 — Wire reconciliation and webhook health
- **Goal:** missed events are recovered without a human.
- **Files:** `api/db/migrations/020_connect_reconcile.sql` (`pos_reconcile_runs`, maintenance
  duplicate suppression), `api/app/services/pos/reconcile.py` (new), `jobs.py` (maintenance kinds),
  `pipeline.py` (`apply_events`), `loyverse_oauth.py` (`assert_webhook`), `api/vercel.json`
  (cron entry), `integrations.py`.
- **Changes:** a daily `reconcile` job re-reads a trailing window (configurable,
  default 48 h, floored at `import_since`) on the source `updated_at` axis and compares **receipt
  identity and version**, not counts; what is missing or stale is recovered through the ordinary
  pipeline, bounded per pass, without moving the incremental cursor; receipts awaiting review are
  counted, not retried. A daily `webhook_health` job asserts our `receipts.update` webhook — Loyverse
  documents no update operation, so a disabled hook of **ours** is deleted by the id we stored and
  replaced, and no other merchant webhook is touched. A connection parked by `worker_error` or
  `lease_expired` is re-admitted once per cool-off; revoked credentials never are.
- **Blocked by:** T1.1.
- **Risks:** **WooCommerce disables a webhook after 5 consecutive failures; Loyverse after 48 h** —
  without this task a single outage silently ends automatic sync. Also: confirm the production
  project actually registers crons (`.diagnostics/...` reports `"crons": []`).
- **Acceptance:** deleting a webhook at the source causes it to be recreated on the next health
  run; a deliberately skipped webhook delivery is picked up by reconciliation.
- **Tests:** `test_reconcile` (window, staleness); `test_reconcile_pg` (recovery although counts
  match, replay, stale refresh, conflict, bound, lease fencing, rate budget, revoked access,
  duplicate suppression, tenant isolation, re-admission); webhook replacement with a mock transport.

### T1.3 — Identity mapping and matching rules
- **Goal:** stop name-based matching (data-safety rule 2).
- **Files:** `api/db/migrations/019_connect_identity.sql` (`pos_entity_map`, `pos_conflicts`);
  `api/app/services/pos/pipeline.py` (`_resolve_product`, `_resolve_branch`, `_resolve_customer`).
- **Changes:** product resolution becomes external-id → barcode → SKU → **review**, with the map
  persisted; branch resolution becomes `store_id → branch_id` from
  `pos_connections.config.branch_map`, name only as a fallback for the file-import path.
- **Blocked by:** —
- **Risks:** **behaviour change for existing connections** — products previously matched by name
  will stop matching. Needs a one-off, reviewed backfill of `pos_entity_map` from existing
  `pos_source_records` + `products.pos_connection_id`, and a dry-run report before it is applied
  (the repair-script pattern already used in `qa/2026-12-18-semifinal-dataset/repair/`).
- **Acceptance:** two products with the same name and different barcodes stay separate; a product
  with no id/barcode/SKU match creates a conflict row instead of a silent new product.
- **Tests:** matching precedence; no-match → conflict; the backfill dry-run on a copy.

---

## Stage 2 — Loyverse widening

### T2.1 — Wider scopes and re-consent
- **Goal:** reach items, variants, inventory, taxes, payment types, suppliers, customers, employees.
- **Files:** `loyverse_oauth.py` (`SCOPES`), the wizard's consent copy, status derivation.
- **Changes:** add the read scopes from TECHNICAL_DESIGN §3; detect insufficient scope (403) and
  surface **needs reconnection** rather than a generic error.
- **Blocked by:** T0.2 (Q1: do these scopes return data on the merchant's plan?).
- **Risks:** **existing consents become insufficient** — every connected merchant must re-authorize.
- **Acceptance:** a connection granted the old scopes reports needs-reconnection with a clear
  message; a re-authorized connection reads `/items` successfully.
- **Tests:** 403 → needs-reconnection; scope string composition.

### T2.2 — Catalogue and inventory import
- **Goal:** products, variants, SKU, barcode, categories, cost, price, stock balances.
- **Files:** `loyverse.py` (`fetch_catalog`, `fetch_inventory`), `pipeline.py` (no new primitives —
  `EVENT_PRODUCT` and `EVENT_INVENTORY` with `absolute=True` already exist).
- **Changes:** map `/items` + `/variants` → `ProductUpdate`; `/inventory` →
  `InventoryMovement(absolute=True)`; subscribe `items.update` and `inventory_levels.update`
  webhooks; set `capabilities.inventory=True`.
- **Blocked by:** T2.1, T1.3.
- **Risks:** IDRAK `products` has **no variant dimension** — decide: one product per variant (keeps
  SKU/barcode truthful, recommended) or collapse variants (loses stock accuracy). Do not decide
  silently.
- **Acceptance:** stock in IDRAK equals `/inventory` `in_stock` per store after a sync; a price
  change at the source appears after the next sync; **historical `sale_items.unit_cost` is
  unchanged** by a catalogue import.
- **Tests:** absolute-vs-delta inventory; cost-immutability regression; variant mapping.

### T2.3 — Payment fidelity and branch mapping
- **Goal:** stop collapsing every non-cash payment to `card`; stop matching branches by name.
- **Files:** `loyverse.py` (`_payment`), `loyverse_oauth.py` (`connect` → `branch_map`), `model.py`
  (`VALID_PAYMENTS` only if genuinely new values appear).
- **Blocked by:** T2.1, T1.3.
- **Risks:** changing `VALID_PAYMENTS` touches validation used by the file import — additive only.
- **Acceptance:** a receipt paid by a named gateway reports that method; renaming a store at the
  source does not create a second branch.
- **Tests:** payment-type mapping; store rename → same branch.

### T2.4 — Client-chosen historical range
- **Goal:** replace the fixed `IMPORT_DAYS = 30`.
- **Files:** `loyverse_oauth.py`, `ConnectWizard.tsx` (new step between authorize and approve).
- **Changes:** the client picks a start date; `config.import_since` is set from it and the initial
  import is enqueued as a job (T1.1), not run inline.
- **Blocked by:** T1.1, T0.2 (Q2: how far back the API really serves).
- **Risks:** a long range on a busy merchant is a large job — must checkpoint per window.
- **Acceptance:** choosing 12 months imports 12 months, resumably; the UI never shows a fake
  percentage.
- **Tests:** cursor resumption across windows; boundary receipts not duplicated.

---

## Stage 3 — WooCommerce connector

### T3.1 — Auth and store binding
- **Goal:** link a WooCommerce store in the fewest merchant steps, read-only.
- **Files:** new `api/app/services/pos/woocommerce_auth.py`; new
  `api/db/migrations/021_woocommerce.sql` (`pos_wc_credentials` keyed by normalised store origin,
  mirroring `pos_oauth_credentials`); `integrations.py`; new callback page under
  `web/src/app/[locale]/app/integrations/woocommerce/callback/`.
- **Reuse:** the signed-intent pattern, Fernet encryption, advisory-lock binding and currency guard
  from `loyverse_oauth.py` — almost line for line.
- **Changes:** `/wc-auth/v1/authorize` with `scope=read`; the unauthenticated `callback_url`
  endpoint must be bound to a signed, single-use, 10-minute intent and **must return HTTP 200** or
  WooCommerce deletes the key.
- **Blocked by:** T0.1.
- **Risks:** **SSRF — the store URL is user-supplied.** Validate scheme/host, block private and
  link-local ranges, no redirects, cap response size, re-validate on every request. This is the
  largest new security surface in Phase 3 and needs its own review.
- **Acceptance:** a real store links in one approval with a read-only key; the secret never appears
  in a log or an API response; a second org cannot bind the same store.
- **Tests:** intent binding and expiry; callback replay rejected; SSRF host rejection; 200-response
  requirement.

### T3.2 — Order mapping and the reconciliation gate
- **Goal:** orders, line items, taxes, discounts, payments, refunds → IDRAK sales.
- **Files:** new `api/app/services/pos/woocommerce.py`; `registry.py`; `pos_providers` seed.
- **Changes:** mapping exactly as TECHNICAL_DESIGN §4 — realised-sale gate on `date_paid` + status,
  `prices_include_tax` handling, line-level discounts with `Sale.discount = 0`, shipping excluded
  from `sale_items`, and a **reconciliation gate** that refuses to import an order whose
  recomputed total does not match `order.total`.
- **Blocked by:** T3.1, T0.2 (which statuses count), U (shipping treatment).
- **Risks:** tax configuration varies per store — both `prices_include_tax` branches must be tested;
  **cost is absent in core WooCommerce**, so margin analytics depend on IDRAK's own cost.
- **Acceptance:** a paid order imports once with correct totals; an unpaid order is not counted as
  realised; a refund becomes a `returned` sale; a mismatching order lands in `pos_sync_errors`
  instead of being imported.
- **Tests:** both tax modes; partial and full refund; cancelled order; coupon discount; an order
  whose total deliberately does not reconcile.

### T3.3 — Incremental sync, webhooks and polling
- **Goal:** keep a store in sync continuously.
- **Files:** `woocommerce.py` (`fetch_changes`), `jobs.py`, `integrations.py` (webhook receiver).
- **Changes:** poll `orders?modified_after=&orderby=modified&order=asc` with `Link`-header
  pagination and an overlap window (the `OVERLAP = 5 min` pattern from `loyverse.py`); verify
  `X-WC-Webhook-Signature` (base64 HMAC-SHA256, raw body) if option B is chosen; refunds are
  discovered through `order.updated` plus reconciliation, since **no refund topic exists**.
- **Blocked by:** T3.2, T1.1, T0.2 (`read` key + webhooks; max `per_page`).
- **Risks:** no documented rate limit means a store's host may throttle — be polite and back off.
- **Acceptance:** an order edited at the source updates in IDRAK without duplicating; a missed
  delivery is recovered by reconciliation.
- **Tests:** pagination; overlap de-duplication; signature verification; refund discovery.

### T3.4 — Catalogue and inventory
- **Goal:** products, variations, SKU, `global_unique_id` (barcode), categories, stock.
- **Files:** `woocommerce.py`, `pipeline.py` (no new primitives).
- **Blocked by:** T3.2, T1.3.
- **Risks:** `stock_quantity` is only meaningful when `manage_stock` is true — otherwise stock is
  **unavailable**, not zero (rule 14).
- **Acceptance:** stock appears only where the store manages it; barcode populates from
  `global_unique_id`.
- **Tests:** `manage_stock=false` → no stock written; variation mapping.

---

## Stage 4 — Safety across platforms

### T4.1 — Cross-platform deduplication and the conflict queue
- **Goal:** data-safety rules 1, 2 and 4.
- **Files:** `api/db/migrations/022_connect_dedup.sql` (`pos_sale_identity`, extend
  `pos_conflicts`); `pipeline.py`; new review UI.
- **Changes:** fingerprint from strong evidence only; first source wins; partial matches go to
  review; **deduplication is off unless the owner declares the two systems share orders.**
- **Blocked by:** T3.2, T1.3.
- **Risks:** a wrong fingerprint **hides a real sale** — the worse failure. Prefer two honest sales
  over a false merge.
- **Acceptance:** the same order from both platforms yields one sale and one linked duplicate; two
  genuinely different same-total orders stay separate; a near-match appears in review.
- **Tests:** identical order both sides; same total different SKUs; off-by-one timing; dedup
  disabled by default.

### T4.2 — Inventory authority
- **Goal:** rules 5 and 6.
- **Files:** migration (partial unique index on authority per org+branch), `pipeline.py`,
  connection settings UI.
- **Blocked by:** T2.2, T3.4.
- **Acceptance:** with two connections reporting stock, only the authoritative one writes
  `inventory_levels`; the other is visible for comparison only.
- **Tests:** two sources, one authority; authority change is audited.

### T4.3 — Protect Excel history and historical cost
- **Goal:** rules 8, 9, 15, 16.
- **Files:** `pipeline.py` (explicit guards in `_process_event`, `_apply_sale` and the void path),
  `app/services/pos/test_excel_history_pg.py`.
- **Changes:** refuse to update any sale/product row whose `pos_connection_id IS NULL`;
  assert `sale_items.unit_cost` is never recomputed.
- **Blocked by:** T1.3.
- **Acceptance:** a Connect sync cannot alter an Excel-imported sale; changing `products.cost`
  leaves historical `sale_items.unit_cost` untouched.
- **Tests:** `test_excel_history_pg` — Excel overlap (sync, replacement refused, void refused, the
  writer's own guard) and cost immutability (catalogue change, unowned product, replay). **Both are
  mandatory before release.** Done.

---

## Stage 5 — Experience and coverage

### T5.1 — Client UI: two platforms only
- **Goal:** the approved experience.
- **Files:** `vendors.tsx`, `ConnectWizard.tsx`, locale files.
- **Changes:** Loyverse under POS, WooCommerce under Online Store; **every "coming soon" card and
  unsupported platform removed**; IDRAK Connect Lab removed from the client interface (internal
  tooling and existing data retained); the approved AR/EN copy applied verbatim; "Connect another
  account" for multi-account; type-before-platform and the 4-phase stepper preserved.
- **Blocked by:** T2.1, T3.1.
- **Acceptance:** a client sees exactly two platforms; AR/EN and RTL/LTR correct on desktop and
  mobile; no technical detail unless expanded.
- **Tests:** AR/EN + RTL/LTR snapshots; mobile layout; Lab absent from the client path.

### T5.2 — Connection status and data coverage
- **Goal:** the four honest states and visible data limits (rules 13, 14).
- **Files:** `model.ts`, status endpoint, per-connection `coverage` derivation.
- **Changes:** derive coverage from granted scopes and probe results — never hard-code; mark
  dependent analytics *unavailable* rather than zero; show `last_success_at` only.
- **Blocked by:** T5.1, T1.1.
- **Acceptance:** no progress percentage anywhere; a connection without `INVENTORY_READ` shows
  stock as unavailable, not zero.
- **Tests:** state derivation for each of the four states; coverage reflects real scopes.

### T5.3 — Engine wiring check
- **Goal:** confirm the existing engines consume the new data unchanged.
- **Files:** none expected — this is verification, not change.
- **Blocked by:** Stages 2–4.
- **Acceptance:** financial and report parity against a frozen dataset (see TEST_PLAN §4); no
  formula modified.

---

## Ordering summary

```
T0.1 → T0.2
         ├─► T1.1 → T1.2
         ├─► T1.3
         ├─► T2.1 → T2.2 → T2.3 → T2.4
         └─► T3.1 → T3.2 → T3.3 → T3.4
                      └─► T4.1, T4.2, T4.3
                                   └─► T5.1 → T5.2 → T5.3
```

Minimum shippable slice, if time forces a cut: **T1.1, T1.3, T3.1, T3.2, T4.3, T5.1** — a
WooCommerce link that is safe, plus a durable job runner, plus the approved UI. Loyverse widening
(T2.x) and deduplication (T4.1) can follow, provided deduplication stays **off** until T4.1 lands.
