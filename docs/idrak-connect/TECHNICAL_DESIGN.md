# Phase 3 — Technical design

Builds on the existing architecture wherever possible. Nothing here has been implemented.
Read CURRENT_STATE.md first; this document only describes the **delta**.

## 1. Principles

1. **Reuse the pipeline.** `adapter.py` → `model.Event` → `pipeline.py` → legal tables already
   gives idempotency, out-of-order handling, tenant isolation, per-record error capture and
   audit. WooCommerce becomes a second adapter, not a second pipeline.
2. **The engines do not change.** Connect writes `sales`, `sale_items`, `products`,
   `inventory_levels`. No analysis formula is touched.
3. **Read-only at the source.** Only `*_READ` scopes (Loyverse) and `scope=read` (WooCommerce).
   The one exception considered is webhook creation on WooCommerce — see §4.
4. **Nothing is invented.** Where a platform does not expose a data type, the matrix says so and
   the UI says so (§8). Unavailable is never rendered as `0`.

## 2. Platform catalogue and the client UI

- `pos_providers`: add `woocommerce` (`category='cloud_api'`); set `loyverse` and `woocommerce`
  to `status='available', is_implemented=true` **only once the server config is proven**. The
  server env remains the real gate (`loyverse_oauth.available()` pattern), so the catalog row
  stays advisory.
- `web/src/components/app/connect/vendors.tsx`: reduce `POS_VENDORS` to Loyverse alone and add a
  `STORE_VENDORS = [{ code: "woocommerce", ... }]`. **Delete all five `status: "soon"` entries**
  and the `"soon"` branch of the card renderer.
- `ConnectWizard.tsx`: `Choice` becomes `"loyverse" | "woocommerce"`; the `lab` and `storekey`
  branches are removed from the **client** path. `options` becomes
  `{ loyverse: type === "pos" && loyverseAvailable, woocommerce: type === "store" && wooAvailable }`.
  Lab/Demo remain reachable for internal testing behind an operator-only condition (an existing
  pattern: `labLinking` is already server-driven and false outside staging) — **not** a new flag
  if `labLinking` suffices.
- Keep `phaseOf`/`PHASES = 4` and the type-then-platform order. Only the strings and the card list
  change; the approved AR/EN copy is in PHASE_3_REQUIREMENTS §3.

**Multi-account:** the wizard must allow "Connect another account" for an already-connected
platform. `pos_connections` already keys on `account_ref` (Loyverse `merchant_id`; WooCommerce the
normalised store origin), and `pos_oauth_credentials` / the new WooCommerce credential table are
keyed by `(provider_code, account_ref)` — so the data model needs no change, only the UI and the
`_account_ref_for` helper in `api/app/routers/integrations.py`.

## 3. Loyverse — widening the connector

Scopes move from `(MERCHANT_READ, STORES_READ, RECEIPTS_READ)` to add, in this order of value:
`ITEMS_READ` (items, variants, categories, discounts — gives SKU, barcode, cost, price),
`INVENTORY_READ` (balances), `TAXES_READ`, `PAYMENT_TYPES_READ`, `SUPPLIERS_READ`,
`CUSTOMERS_READ`, `EMPLOYEES_READ`.

> Widening scopes **invalidates existing consent**: already-connected merchants must re-authorize.
> Plan a reconnect prompt; do not silently fail with 403.

New adapter methods (same `model.Event` envelope, no new pipeline primitives):
- `fetch_catalog()` → `EVENT_PRODUCT` events from `/items` + `/variants` (`sku`, `barcode`, `cost`,
  `price`, category, `primary_supplier_id`).
- `fetch_inventory()` → `EVENT_INVENTORY` events from `/inventory`, **`absolute=True`**
  (`model.InventoryMovement.absolute` already exists and `pipeline._set_inventory` already
  implements the absolute branch).
- Webhook subscriptions extend from `receipts.update` to also `items.update` and
  `inventory_levels.update` — each a separate webhook (Loyverse allows one event per webhook).

Payment fidelity: replace `loyverse._payment()`'s cash/card collapse with a mapping from
`/payment_types`, widening `model.VALID_PAYMENTS` only if a value is genuinely new. Keep ignoring
`CASHROUNDING`.

Branch matching: stop resolving branches by **name**. Store `store_id → branch_id` in
`pos_connections.config.branch_map` at connect time and resolve from it;
`pipeline._resolve_branch` gains an id-first path and keeps the name path only as a fallback for
the file-import flow.

## 4. WooCommerce — new connector

New module `api/app/services/pos/woocommerce.py` mirroring `loyverse.py`
(pure mapping + injectable `httpx` transport), plus `woocommerce_auth.py` mirroring
`loyverse_oauth.py`.

**Linking flow (fewest merchant steps):**
1. Client enters the store URL. Validate: HTTPS, resolvable host, no credentials in the URL
   (reuse the `_https()` guard from `loyverse_oauth.py`), and reject known-internal hosts (SSRF —
   this is a **user-supplied URL**, unlike Loyverse's fixed host, and is the single biggest new
   security surface).
2. Probe `GET /wp-json/wc/v3` (unauthenticated) to confirm WooCommerce and read the version.
3. Redirect to `https://{store}/wc-auth/v1/authorize` with `app_name=IDRAK`, **`scope=read`**,
   `user_id=<our signed intent id>`, `return_url=<IDRAK callback page>`,
   `callback_url=<IDRAK API endpoint>` (HTTPS, required).
4. The callback endpoint receives `consumer_key` / `consumer_secret` as a **POST body** and must
   return **HTTP 200** or WooCommerce deletes the key. It stores them Fernet-encrypted and
   **never logs them**. Because this endpoint receives credentials unauthenticated, it must be
   bound to the signed `user_id` intent (same HMAC pattern as `loyverse_oauth.new_authorization`),
   be single-use, and expire in 10 minutes.
5. `return_url` lands on the IDRAK callback page, which confirms and continues the wizard.

**Decision required (blocked on a real-store test):** a `read` key probably cannot create
webhooks. Two options:

| Option | Merchant steps | Trade-off |
|---|---|---|
| **A — `scope=read` + polling only** | Fewest; truly read-only | Freshness limited by the polling interval; no near-real-time |
| **B — `scope=read_write`, used only to create webhooks** | Same number of clicks, but the consent screen says "write" | Near-real-time; contradicts "read-only" in spirit, and a write-capable key is a bigger liability |

**Recommended: start with A.** Polling with `modified_after` + `orderby=modified&order=asc` meets
the "Connected / Syncing / Delayed" contract without asking a merchant for write access.
Revisit B only if freshness proves inadequate. Do not implement B silently.

**Mapping decisions (to be written as explicitly as `loyverse.py`'s docstring):**
- Identity: `external_id = order.id`; `invoice_number = order.number`;
  `account_ref = normalised store origin`.
- **Realised sales (rule 11):** import an order as `completed` only when `date_paid` is set **and**
  `status ∈ {processing, completed}`. `pending`, `on-hold`, `failed`, `trash` are **recorded as
  not-yet-realised and not counted**; `cancelled` and `refunded` map to `void` / `returned`.
  The exact status set is a **business decision to confirm with the owner.**
- Tax: honour `prices_include_tax`. When true, `total` already contains tax → `Sale.tax = 0` and
  prices stay gross. When false, add `total_tax`. This is the WooCommerce analogue of Loyverse
  INCLUDED/ADDED and must be unit-tested both ways.
- Discounts: line `subtotal - total` is the line discount; order `discount_total` is already inside
  the lines → `Sale.discount = 0`, exactly as for Loyverse, so discounts are never double counted.
- Shipping: `shipping_lines[].total` is **not** a product line. Decide once — recommended: exclude
  from `sale_items`, keep out of product analytics, and surface separately or not at all rather
  than inflating product revenue.
- **Reconciliation gate, same as Loyverse:** recomputed line total + tax + shipping must match
  `order.total` within tolerance, else the order is **not imported** and is reported in
  `pos_sync_errors`.
- Refunds: `GET /orders/{id}/refunds` — there is **no refund webhook topic**, so refunds are
  discovered through `order.updated` and the reconciliation pass.
- Cost: WooCommerce core has **no COGS**. `sale_items.unit_cost` comes from IDRAK's own product
  cost **as at the sale date**, never from today's cost. Where no cost exists, write nothing and
  mark the coverage gap (§8) — **do not write 0**.

Webhook verification: `X-WC-Webhook-Signature` = base64 HMAC-SHA256 over the raw body with the
webhook secret; constant-time compare; treat the payload as a **trigger only** and re-fetch, as
`loyverse_oauth.handle_webhook` already does.

## 5. Data-safety design

### 5.1 Cross-platform deduplication (rule 1)

The real risk: a WooCommerce online order fulfilled through the Loyverse till appears as **both** a
WooCommerce order and a Loyverse receipt. `pos_source_records` is unique per `connection_id`, so
today both would be inserted.

Design — a new table `pos_sale_identity`:

```
org_id, fingerprint text, sale_id uuid, source_connection_id uuid, evidence jsonb,
unique (org_id, fingerprint)
```

`fingerprint` is computed from **strong evidence only**, in priority order:
1. An explicit cross-reference (WooCommerce `transaction_id`, or a Loyverse receipt `line_note` /
   `receipt_number` carrying the web order number — **store-specific, must be configured, never
   guessed**).
2. Exact match of (occurred_at within ±N minutes, total to the fils, customer phone or email,
   multiset of SKUs and quantities).

On collision the **first** source wins and the second is recorded as a **linked duplicate**, not a
sale. Anything that matches partially goes to a **conflict review queue** (`pos_conflicts`,
status `open|resolved|dismissed`) for a human. **Never auto-merge on name similarity (rule 2).**
When the owner has not declared that the two systems share orders, deduplication stays **off** —
inventing links is worse than two honest sales.

### 5.2 Identity mapping (rules 3, 4)

Product matching order, strictly: **external id for that connection → barcode → SKU → review**.
Name is removed as a matching key (it is currently the second step in
`pipeline._resolve_product`). A new table `pos_entity_map(org_id, connection_id, kind, external_id,
internal_id, unique(connection_id, kind, external_id))` makes "same product in two platforms" an
explicit, auditable fact rather than a re-derived guess.

### 5.3 Inventory (rules 5, 6)

- `pos_connections.config.inventory_authority` ∈ `none | this_connection`. **At most one
  connection per (org, branch) may be authoritative.** Enforce with a partial unique index.
- A non-authoritative connection's stock is stored for comparison but **never written to
  `inventory_levels`**.
- Absolute balances (`absolute=True`) overwrite; sale-derived movements apply deltas. The two must
  not both run for the same product/branch in the same window — the authoritative absolute feed
  wins, and `_reverse_prior_sale_inventory` already prevents double-counting on re-sync.

### 5.4 Protecting prior data (rules 8, 9, 15, 16)

- Rows written by the Excel/CSV import carry `upload_id` and no `pos_connection_id`.
  **Connect must never update a row it did not create**: every write is already filtered by
  `pos_source_records.internal_id`; add an explicit guard that refuses to touch a sale whose
  `pos_connection_id IS NULL`, and a regression test for it.
- `sale_items.unit_cost` is written **once**, from the receipt line's own cost. No backfill job may
  recompute historical cost from `products.cost`. A test must assert that changing `products.cost`
  leaves old `sale_items.unit_cost` untouched.
- Currency: both connectors already compare the source currency to `organizations.currency` and
  refuse on mismatch (409). Keep this for WooCommerce (`/system_status` + per-order `currency`).

## 6. Continuous sync

### 6.1 Jobs

Today there is no durable queue: a failure waits for the next webhook or a human. Phase 3 adds a
**database-backed job table** (no new infrastructure):

```
pos_jobs(id, org_id, connection_id, kind, run_after timestamptz, attempts int,
         max_attempts int, lease_until timestamptz, state, payload jsonb, last_error)
```

- `kind ∈ initial_import | incremental | catalog | inventory | reconcile | webhook_health`.
- Workers claim with `FOR UPDATE SKIP LOCKED` + a lease; a crashed worker's lease expires and the
  job is retried. Idempotency is already guaranteed downstream by `pos_source_records`.
- Backoff: `run_after = now() + min(cap, base * 2^attempts)` with jitter;
  `SourceAuthError` → do **not** retry, mark the connection `needs reconnection`;
  `SourceTemporaryError` → retry.
- Rate limiting: Loyverse's **300 requests / 300 s per account** is enforced per `account_ref`
  (counter row or a token bucket in `pos_connections.config`), shared by every job for that
  account — not per job.
- Checkpoints: `pos_connections.cursor` already persists `{updated_at_min, window_seconds}`;
  long initial imports persist progress after every window, so a timeout resumes.

### 6.2 Triggers

| Trigger | Mechanism |
|---|---|
| Webhook | Existing signed receivers → enqueue `incremental` (not a direct sync) so a burst collapses into one job |
| Scheduled incremental | Cron → claim due jobs |
| Reconciliation | Daily per connection: re-read a trailing window (e.g. 7 days) and compare counts via `sync_logic.reconcile`, which is written but **unwired** |
| Webhook health | Daily: confirm our webhooks still exist and are `ENABLED`/`active`, re-create if not — **mandatory**, because WooCommerce disables after 5 failures and Loyverse after 48 h |
| Manual | Existing "Sync now" |

### 6.3 Runtime — Vercel and Supabase suitability

Current facts in this repo: `api/vercel.json` sets `functions["**"].maxDuration = 300`
(5 minutes) and declares **one** cron, `/integrations/cron/store-catch-up` at `15 3 * * *`.
Deployment diagnostics under `.diagnostics/idrak1-production-rollout/` report `"crons": []` for the
production project — **verify whether the cron is actually registered in production.**

Assessment:
- **Sync surviving a closed browser: already satisfied** — all work is server-side.
- **5-minute ceiling:** a first import of a busy merchant will exceed it. This is why work must be
  chunked into jobs with checkpoints rather than one long request. The existing bounded-window
  loop (30 windows per run) is the right shape; it needs a job that re-enqueues itself.
- **Cron frequency** is a Vercel plan matter and is **not verified here**; check the project's plan
  before promising a 5- or 15-minute cadence. If the plan allows only daily crons, near-real-time
  depends on webhooks (available on both platforms) with the cron as a safety net — acceptable, and
  honest with the four client-facing states.
- **Supabase/Postgres as the queue** is adequate at this scale (`FOR UPDATE SKIP LOCKED` is the
  standard pattern) and adds **no new service, no new cost**.
- **If a dedicated worker later proves necessary** (sustained high-volume initial imports), the
  options are a Supabase Edge Function on a schedule, a small always-on container, or a managed
  queue. **Cost, reason and alternatives must be documented and approved before anything is
  provisioned.** Nothing is provisioned in Phase 3 without written approval.

## 7. Security and isolation

- Tenant isolation: every query is filtered by `org_id`; Connect tables keep RLS-enabled-no-policy
  with privileges revoked from `anon`/`authenticated`. New tables follow the same pattern.
- Credentials: Fernet, `IDRAK_CONNECT_ENCRYPTION_KEY`, never in logs, never returned to the
  browser. WooCommerce `consumer_secret` is handled exactly like a Loyverse refresh token.
  **Key rotation is currently undesigned — Phase 3 must add a documented rotation path.**
- Account binding: one external account belongs to exactly one organization, enforced by a primary
  key plus `FOR UPDATE` under an advisory lock (already implemented for Loyverse; replicate).
- SSRF: the WooCommerce store URL is user-supplied. Validate scheme/host, block private and
  link-local ranges, disable redirects (`follow_redirects=False`, already the house style), cap
  response size (the 20 MB cap in `loyverse.Client.get` is the precedent), and re-validate the host
  on every request, not only at connect time.
- Audit: `db.audit(...)` already records `pos.loyverse_connected`; add events for connect,
  disconnect, scope change, authority change, conflict resolution and manual sync.

## 8. Feeding the IDRAK engines, and showing the limits

No engine is rebuilt. Data arrives in the same tables, so Dashboard, Sales, Products & Stock,
Reorder Planner, Bought Together, Price Simulator, Customers, Suppliers, Operations, Money Leaks,
Forecast, Goals & Alerts, Reports and IDRAK AI read it unchanged.

What each function gains, and what it still cannot get:

| Function | Fed by | Still missing |
|---|---|---|
| Dashboard, Sales, Reports | Receipts/orders, refunds, taxes, payments, branches | — |
| Products & Stock | Items/variants/categories, SKU, barcode, prices, cost (Loyverse), stock balances | Variant dimension in IDRAK; WooCommerce cost |
| Reorder Planner | Sales velocity + stock balances | **Purchase orders and lead times — neither platform exposes them** |
| Bought Together, Price Simulator | Line items, prices, discounts | WooCommerce cost → margin simulation needs IDRAK cost |
| Customers | Loyverse + WooCommerce customers | Identity across platforms (email/phone only) |
| Suppliers | Loyverse suppliers + `primary_supplier_id` | WooCommerce has none |
| Operations | Shifts (Loyverse, optional) | — |
| Money Leaks, Forecast | Sales, refunds, discounts, stock | **Operating expenses — neither platform exposes them**; Excel stays the source |
| Goals & Alerts | All of the above | — |
| IDRAK AI | Whatever is in the tables | Must be told which fields are unavailable so it does not reason from zeros |

**Coverage surface.** A per-connection `coverage` record (derived from granted scopes and probe
results, not hard-coded) drives: a short "what this link brings" list in the UI, and an explicit
*unavailable* marker — never a zero — wherever an engine depends on a data type the link does not
provide. This is the mechanism for rules 13 and 14.

## 9. Connection status

Four client-facing states, each derived from real data only:

| State | Derivation |
|---|---|
| متصل / Connected | `status='connected'`, no `last_error`, no open errors, `last_success_at` within the freshness window |
| جاري المزامنة / Syncing | A `pos_jobs` row for this connection is leased, or a `pos_sync_jobs` row is `running` |
| تأخر التحديث / Update delayed | `last_success_at` older than the freshness window, or open `pos_sync_errors` |
| يتطلب إعادة الاتصال / Needs reconnection | `SourceAuthError` recorded, credentials wiped, scopes insufficient, or the account is bound elsewhere |

`last_success_at` is a real timestamp; nothing else is shown. **No progress percentages** — the
existing `model.ts` already refuses to show automatic sync unless the server confirms it
(`auto_sync_effective`), and that discipline carries over.
