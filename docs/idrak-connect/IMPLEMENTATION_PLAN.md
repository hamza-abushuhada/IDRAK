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

### T2.1 — Wider scopes and re-consent — **done (2026-12-22, Batch 3)**
- **Goal:** reach items, variants, inventory, taxes, payment types, suppliers, customers, employees.
- **Files:** `loyverse_oauth.py` (`CORE_SCOPES`, `WIDER_SCOPES`, `SCOPES`, `CAPABILITY_SCOPES`,
  `WEBHOOK_EVENTS`, `scope_set`, `effective_scopes`, `missing_scopes`, `capability_available`,
  `granted_for`, `connection_scopes`), `app/routers/integrations.py` (`_detail` → `permissions`).
- **Changes:** ten documented `*_READ` scopes are requested, the three original ones first; the
  `scope` the token response reports is stored with the credentials and is the only authority on
  what a connection may do; a capability whose scope was never granted is **skipped, not
  attempted**, so no request is spent earning a 403; a 403 that does arrive still maps to
  `SourceAuthError` → `reconnect_required`; `_detail` reports `granted`, `missing`,
  `capabilities` and `needs_reconsent`.
- **Deviation from the plan:** a connection whose stored consent records no scope (every
  connection made before this batch) is treated as holding the three core scopes — it is
  demonstrably importing sales — so sales keep working unchanged while the wider capabilities
  report as needing re-consent. Nothing is assumed about the wider scopes.
- **Acceptance (met, synthetic):** an old consent reports needs-reconnection and names the
  missing scopes; a full consent reads `/items`; sales keep importing throughout.
- **Tests:** `test_catalog.ScopeTests`, `test_catalog_pg.PermissionTests`,
  `test_loyverse.OAuthTests` (least privilege: every scope ends `_READ`, none contains `_WRITE`).

### T2.2 — Catalogue and inventory import — **done (2026-12-22, Batch 3)**
- **Goal:** products, variants, SKU, barcode, categories, cost, price, stock balances.
- **Files:** `loyverse.py` (`Client._paged/items/categories/inventory/employees`, `variant_name`,
  `variant_price`, `map_variant`, `map_inventory_level`, `_cashier`, `LoyverseAdapter.fetch_catalog`,
  `fetch_inventory`, `fetch_employees`), `pipeline.py` (`run_stream`, `_refresh_employees`,
  `apply_events(cursor_patch=, catalogue=)`), `jobs.py` (`STREAM_KINDS`, `BACKGROUND_KINDS`,
  `enqueue_stream`, `schedule_streams_due`, `run_maintenance_one`), `identity.py`
  (`Resolver(catalogue=)`), `loyverse_oauth.py` (`handle_webhook` dispatch, `ensure_webhook(events=)`),
  `app/routers/integrations.py`, `api/db/migrations/021_connect_catalog.sql`.
- **Decision (variant dimension):** **one IDRAK product per Loyverse variant**, `external_id` =
  `variant_id` — the identifier a receipt line already carries, so a catalogue product and a sold
  product resolve to the same row. Variants are named `item_name / option1 / option2 / option3`.
- **Inventory semantics:** `GET /inventory.in_stock` is the **balance** at a store, and Loyverse
  documents no movement endpoint, so a level becomes `InventoryMovement(absolute=True)` identified
  by `variant_id:store_id`. A replay is `SKIP_DUPLICATE`, a changed balance an `UPDATE` that sets
  the level, and an older balance arriving late is `SKIP_STALE` — no stock is ever added twice.
- **Attribution:** `/employees` fills `config.employee_names` (`employee_id → name`); a receipt's
  `employee_id` is looked up there and resolved through the existing org+branch-scoped employee
  matcher. An id absent from the merchant's own employee list leaves the sale unattributed.
- **Catalogue authority:** `Resolver(catalogue=True)` — used **only** by the catalogue stream — may
  create a product that nothing matched, since the merchant's item list is the authority on what
  exists. A receipt line and a stock level still may not (T1.3), and an ambiguous match is parked.
- **Acceptance (met, synthetic):** stock equals `in_stock` per store after a pass; a price change
  appears on the next pass; `sale_items.unit_cost` and Excel-owned products are untouched.
- **Tests:** `test_catalog.py` (20), `test_catalog_pg.py` (34).

### T2.3 — Payment fidelity and branch mapping — **done (2026-12-22, Batch 4)**
- **Goal:** stop collapsing every non-cash payment to `card`; stop matching branches by name.
- **Files:** `loyverse.py` (`PAYMENT_METHODS`, `payment_method_for`, `payment_breakdown`, `_payment`,
  `fetch_stores`), `model.py` (`VALID_PAYMENTS` extended additively, `Sale.payments`),
  `pipeline.py` (`_record_payments`, `refresh_stores`, the snapshot-ordering rule),
  `api/db/migrations/022_connect_payments.sql`.
- **Payment decisions:** the documented `type` enum maps to an IDRAK method with no guessing —
  `CASH` → cash, `CHECK` → check, the non-integrated card type and the sixteen named card gateways
  → card, merchant-defined `OTHER` → other, and any value the reference does not list → other,
  never card. `CASHROUNDING` is not a tender and decides nothing. A receipt settled by two
  different methods is `mixed`: the larger half does not speak for the smaller one. A receipt that
  states no tender is `unspecified`.
- **Split payments:** `pos_sale_payments` keeps every tender — source type, source id, source name,
  mapped method, amount, `paid_at` — including the rounding line, so the parts still add up to what
  was taken. It is reference data: no total, report or formula reads it, the sale keeps one
  `payment_method` as it always has, and the rows belong to the sale, so a replacement cannot leave
  a second set behind.
- **Branch decisions:** mapping stays by `store_id` through the existing resolver and `branch_map`.
  The catalogue pass refreshes the store list, so a store added at the source later gets a branch of
  its own instead of raising unmapped-store conflicts for ever; a store that is merely renamed keeps
  its branch and its mapping, and IDRAK's own branch name is left as the owner set it. An existing
  mapping is never reassigned, a deleted store is left alone, a legacy store with history is left
  for review, and an unmapped or dangling store is a conflict — never a default branch.
- **Acceptance (met, synthetic):** a receipt paid by a named gateway reports that method; renaming a
  store at the source does not create a second branch.
- **Tests:** `test_payments.py` (28), `test_payments_pg.py` (36).

### T2.4 — Client-chosen historical range — **done (2026-12-22, Batch 4)**
- **Goal:** replace the fixed `IMPORT_DAYS = 30`.
- **Files:** `loyverse_oauth.py` (`import_start`, `IMPORT_MONTHS_MAX`, `IMPORT_MONTHS_CHOICES`,
  `connect`), `app/routers/integrations.py` (`LoyverseConnectIn`), `ConnectWizard.tsx`,
  `connect/model.ts` (`HISTORY_CHOICES`), `connect/pending.ts`, the Loyverse callback page.
- **Changes:** the owner picks the range in the wizard before leaving for Loyverse; the choice
  travels in the tab-scoped pending record and is sent with the code exchange. The server validates
  it **before** spending the authorization code, clamps it to its own 36-month ceiling and to now,
  and writes `config.import_since`; the initial import is enqueued as a job (T1.1) exactly as
  before. Reconnecting never narrows a history already imported — the earlier start wins — and
  choosing a longer range widens it.
- **Deviation:** the range is whole months (1, 3, 6, 12, 24, 36) counted as 31 days each, so a
  choice never reaches back less than it says. How much history a merchant's own account actually
  serves is unverified until T0.2; Loyverse documents `created_at_min` with no lower bound.
- **Acceptance (met, synthetic):** choosing 12 months sets a start at least 12 months back and
  imports resumably through the existing windowed job; the UI shows no percentage.
- **Tests:** `test_payments.ImportRangeTests`; window resumption is already covered by
  `test_sync_pg`.

---

## Stage 3 — WooCommerce connector

### T3.1 — Auth and store binding — **done (2026-12-22, Batch 5)**
- **Goal:** link a WooCommerce store in the fewest merchant steps, read-only.
- **Files:** new `api/app/services/pos/woocommerce_auth.py`, new
  `api/app/services/pos/net_guard.py` (the outbound guard), new
  `api/db/migrations/023_woocommerce.sql` (`pos_wc_credentials` keyed by the normalised store
  origin, plus `pos_wc_intents`), `app/routers/integrations.py`, `registry.py`, new callback page
  under `web/src/app/[locale]/app/integrations/woocommerce/callback/`, `connect/pending.ts`.
- **Flow as built:** `begin` validates the address through the guard, refuses a store already bound
  to another business, confirms a WooCommerce store by its unauthenticated API index, and records a
  signed intent (one organization, one user, one origin, ten minutes). The owner approves at
  `https://{store}/wc-auth/v1/authorize` with **`scope=read`**. The store posts the key to the
  unauthenticated callback, which claims the intent in the same statement that reads it, refuses
  anything but `read` — and because refusing means not answering 200, WooCommerce deletes that key
  itself — and stores the pair Fernet-encrypted. `finish`, under the owner's session, re-checks the
  intent, reads the store's currency, refuses a mismatch, binds the origin to this organization
  only and creates the connection.
- **SSRF controls (net_guard):** https only, no userinfo, no path/query/fragment, public host only
  (single-label and `.internal`/`.local`/`.localhost`/`.home.arpa`/`.lan` names refused by name,
  metadata names and addresses refused twice over), every resolved address validated — a name that
  answers with one public and one private address is refused whole — and the connection made to an
  address validated in the same call by a network backend that resolves, checks and connects as one
  step, which is what closes the rebinding race while TLS still verifies the merchant's hostname.
  No redirects, bounded connect/read/total timeouts, a 4 MB response cap enforced while reading,
  the credential refused for any origin but the bound store, and failure closed throughout.
- **Acceptance (met, synthetic):** a store links in one approval with a read-only key; no secret
  appears in a log, an API response or the browser; a second business cannot bind the same store.
- **Tests:** `test_woocommerce.py` (51, including the guard and intent suites),
  `test_woocommerce_pg.py` (32).
- **Still blocked by T0.2:** no real store has been linked, so "WooCommerce really deletes the key
  when the callback is not 200" is the reference's word, not an observation.

### T3.2 — Order mapping and the reconciliation gate — **done (2026-12-22, Batch 5)**
- **Goal:** orders, line items, taxes, discounts, payments, refunds → IDRAK sales.
- **Files:** new `api/app/services/pos/woocommerce.py`; `registry.py`; `pos_providers` seed in
  migration 023; `model.py` (`SaleLine.cost_known`).
- **Mapping as built:** realised only when `date_paid_gmt` is set *and* the status is `processing`
  or `completed`; `cancelled` → void, `refunded` → returned; `pending`, `on-hold`, `failed`,
  `trash` and `checkout-draft` map to nothing at all. `prices_include_tax` honoured both ways, so
  the same order comes to the same money either way. Line discount = `subtotal - total`, with
  `Sale.discount = 0`, so a coupon is never deducted twice. Shipping and fees stay out of
  `sale_items` and inside the reconciliation sum. The gate refuses to import an order whose parts
  do not come to `order.total` within tolerance. A refund becomes a `returned` sale of its own, and
  a refund that names no line item is reported rather than spread across the order by guesswork.
  Only gateway ids WooCommerce itself ships are named (`cod`, `cheque`, `bacs`, `paypal`); any
  other id is `other`, never `card`, with the gateway's own id and title kept beside it.
- **Acceptance (met, synthetic):** a paid order imports once with correct totals; an unpaid order
  is not realised; a refund becomes a `returned` sale; a mismatching order is raised for review
  rather than imported.
- **Deviation, deliberate:** WooCommerce core keeps no cost of goods, and `sale_items.unit_cost` is
  `not null` with `gross_profit` computed from it, so every available option either fabricates
  margin (a zero or today's cost) or changes a financial formula. The mapping therefore states
  `cost_known=False` and **no WooCommerce order is written to `sales` in this batch**: the write
  path waits for T3.3 and for the owner's decision on historical cost (HANDOFF §15.5).
- **Tests:** the mapping, payment, refund and eligibility suites in `test_woocommerce.py`.

### T3.3 — Incremental sync and webhooks — **done (2026-12-22, Batch 6), sales held back**
- **Goal:** keep a store in sync continuously.
- **Files:** `woocommerce.py` (`fetch_changes`, `verify_webhook`), `jobs.py`, `pipeline.py`.
- **As built:** orders are read on the store's own `date_modified_gmt` axis with
  `modified_after`/`modified_before` + `dates_are_gmt`, `orderby=modified&order=asc`, pages read to
  the count the store reports, in windows of seven days re-entered five minutes before the
  checkpoint; a boundary order is read twice and settled by content hash. `has_more` requeues
  rather than running past a lease. An order is asked for in the realised, cancelled **and**
  refunded statuses, because an order that stops being a sale shows that only as a status change.
  A refund is read from `/orders/{id}/refunds` only when the order says it has one, and only once
  per pass.
- **Webhooks, within the read-only model:** IDRAK registers none. Creating a webhook is
  `POST /webhooks`, a write, which a `read` key cannot do, and the scope is deliberately not
  widened. What is implemented is the receiving half: `verify_webhook` checks
  `X-WC-Webhook-Signature` (base64 HMAC-SHA256 of the raw body) against a secret the merchant
  supplies, accepts only the three documented order topics, and refuses everything when no secret
  is held, so no open receiver exists. There is **no refund topic** in WooCommerce, so a refund is
  always found by polling or reconciliation.
- **Acceptance:** an order edited at the source updates without duplicating — met for the mapping
  and the checkpoint. **Not met, deliberately:** the edited order does not reach `sales`, because
  T3.2's cost question is unresolved (§15.5 / §16). The gate is in `pipeline`, not in the adapter.
- **Tests:** windows, overlap, the import-since floor, resumption, refund retrieval and its single
  call, update detection, auth and temporary failures, signature verification, topic filtering.

### T3.4 — Catalogue and inventory — **done (2026-12-22, Batch 6)**
- **Goal:** products, variations, SKU, `global_unique_id` (barcode), categories, stock.
- **Files:** `woocommerce.py` (`product_event`, `stock_quantity`, `stock_event`, `fetch_catalog`,
  `fetch_inventory`), `pipeline.py`, `jobs.py`.
- **As built:** a variable product is a container, not a thing to sell — it is skipped and its
  variations are read from `/products/{id}/variations`, keyed by the same `variation_id` an order
  line carries, named from the parent plus its attributes, with the parent's category. A draft or
  pending product is not in the catalogue. **No cost is ever written:** `ProductUpdate.cost` is
  None, so the pipeline leaves `products.cost` alone and a product matched to an Excel item keeps
  the cost its owner recorded.
- **Stock:** `manage_stock` is the whole question. True → `stock_quantity` is authoritative and the
  balance is set, keyed by (store, product). The string `parent` on a variation → the parent's
  number, and only if the parent manages stock. False → **nothing at all**: `stock_status` is a
  status, and reading `outofstock` as zero would invent a count the store never kept (rule 14).
  Managed but with no number given is likewise unknown, not zero.
- **Acceptance (met):** stock appears only where the store manages it; barcode populates from
  `global_unique_id`; a variation maps as its own product; a replayed balance is a duplicate and a
  changed one an update, never a second adjustment.
- **Tests:** mapping, variations, drafts, the three stock cases, replay, the catalogue cursor's
  independence from the order checkpoint, tenant isolation, the fence, and scheduling.

---

## Stage 4 — Safety across platforms

### T4.1 — Cross-platform deduplication and the conflict queue
- **Goal:** data-safety rules 1, 2 and 4.
- **Files:** `api/db/migrations/024_connect_dedup.sql` (`pos_sale_identity`, extend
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
- **Status (Batch 7): done.** `dedup.py` (fingerprints from strong evidence only),
  `pipeline._linked_duplicate` / `_claim_identity` / `_flag_near_match`, migration 024, the
  `/integrations/conflicts` endpoints and the review screen at `app/integrations/review`.
  `test_dedup.py` (23) and `test_dedup_pg.py` (28).

### T4.2 — Inventory authority
- **Goal:** rules 5 and 6.
- **Files:** `api/db/migrations/024_connect_dedup.sql` (`pos_inventory_authority`,
  `pos_inventory_observed`), `pipeline.py`, the review screen.
- **Deviation, deliberate (Batch 7):** the plan suggested a per-connection scalar plus a partial
  unique index, but one Loyverse connection maps many stores to many branches, so a scalar cannot
  express per-branch authority. `pos_inventory_authority(org_id, branch_id)` with that pair as its
  primary key gives exactly the uniqueness the plan asks for and handles multi-store connections.
  No row means no authority declared, so every existing connection keeps writing stock as before.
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
- **Status (Batch 8, 2026-12-22): done, with one deviation.** Two platforms only; the six
  "coming soon" cards and the `ComingSoon` component are gone; Lab and the API-key store are behind
  `?internal=1` for QA, with every existing Lab connection untouched; WooCommerce was added to the
  wizard, which T3.1/T3.2 had never wired to the client path. **Deviation:** there is no component
  test runner in this repository and adding one was out of scope, so the "snapshots" are source
  invariants run by Node's own runner (`web/scripts/connect-ui.test.mjs`, in CI) plus `tsc`,
  `eslint` and a production build. A layout and RTL inspection in a browser is **not done**: it
  needs a signed-in session against a running API, which this environment does not have.

### T5.2 — Connection status and data coverage
- **Goal:** the four honest states and visible data limits (rules 13, 14).
- **Files:** `model.ts`, status endpoint, per-connection `coverage` derivation.
- **Changes:** derive coverage from granted scopes and probe results — never hard-code; mark
  dependent analytics *unavailable* rather than zero; show `last_success_at` only.
- **Blocked by:** T5.1, T1.1.
- **Acceptance:** no progress percentage anywhere; a connection without `INVENTORY_READ` shows
  stock as unavailable, not zero.
- **Tests:** state derivation for each of the four states; coverage reflects real scopes.
- **Status (Batch 8, 2026-12-22): done.** `app/services/pos/coverage.py` derives both; every
  connection carries `status_detail`; 27 unit tests and 5 endpoint tests, including that no token,
  cursor or percentage reaches the browser and that a cashier sees the state but not the scope list.

### T5.3 — Engine wiring check
- **Goal:** confirm the existing engines consume the new data unchanged.
- **Files:** none expected — this is verification, not change.
- **Blocked by:** Stages 2–4.
- **Acceptance:** financial and report parity against a frozen dataset (see TEST_PLAN §4); no
  formula modified.
- **Status (Batch 8, 2026-12-22): done.** `app/routers/test_engine_parity.py` reuses the Phase 2
  shop, reads every report and the Dashboard, imports Connect data through the real pipeline and
  reads them again: 14 tests, in the CI guard. No formula, engine or report was changed.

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
