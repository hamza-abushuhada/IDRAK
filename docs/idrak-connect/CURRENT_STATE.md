# IDRAK Connect — current state (targeted audit)

Audited on branch `feature/idrak-connect-expansion`, base commit `a22c382`, 2026-12-20.
Scope: only files and functions directly tied to IDRAK Connect and the flow of its data into the
rest of the platform. **No full-project audit.** Evidence is a file path plus a symbol or table
name; the presence of a UI card or a function name was never treated as proof that the function
works.

Classification used throughout:
- **IV** — Implemented and verified (automated test or recorded QA evidence in this repo).
- **IU** — Implemented but not verified (code exists, no test/evidence found).
- **P** — Partially implemented.
- **M** — Missing.
- **X** — Requires external verification (real Loyverse / WooCommerce account).

## 1. Architecture

Vendor-independent connector layer that normalises external events into the **same legal business
tables the manual import writes** (`sales`, `sale_items`, `products`, `inventory_levels`), with
tenant isolation, idempotency and full audit.

```
vendor API ──► adapter (per vendor)  ──► model.Event (unified) ──► pipeline ──► legal tables
                 loyverse.py                model.py               pipeline.py   sales/sale_items/
                 lab.py, demo.py                                                 products/inventory_levels
```

| Layer | File | Lines | Class |
|---|---|---|---|
| Adapter protocol | `api/app/services/pos/adapter.py` | 78 | IV |
| Provider registry | `api/app/services/pos/registry.py` | 30 | IV |
| Unified event model + normalisation | `api/app/services/pos/model.py` | 228 | IV |
| Pure idempotency/ordering logic | `api/app/services/pos/sync_logic.py` | 95 | IV |
| Write pipeline | `api/app/services/pos/pipeline.py` | 627 | IU/P |
| Loyverse connector | `api/app/services/pos/loyverse.py` | 298 | IU (X for live API) |
| Loyverse OAuth + webhooks | `api/app/services/pos/loyverse_oauth.py` | 348 | IU (X) |
| Lab pairing (test POS) | `api/app/services/pos/pairing.py` | 295 | IU |
| Store API-key connector (Lab store) | `api/app/services/pos/store_key.py` | 441 | IU |
| Webhook-triggered auto sync | `api/app/services/pos/autosync.py` | 132 | IU |
| Demo connector | `api/app/services/pos/demo.py` | 173 | IV |
| HTTP routes | `api/app/routers/integrations.py` | 493 | IU |
| Wizard UI | `web/src/components/app/connect/ConnectWizard.tsx` | 419 | IU |
| Vendor cards | `web/src/components/app/connect/vendors.tsx` | 38 | IV |
| View model | `web/src/components/app/connect/model.ts` | 113 | IV |
| Pending-auth storage | `web/src/components/app/connect/pending.ts` | 75 | IU |
| Loyverse OAuth callback page | `web/src/app/[locale]/app/integrations/loyverse/callback/page.tsx` | — | IU |

Tests present in-repo: `test_pos.py` (279), `test_loyverse.py` (298), `test_pairing.py` (262),
`test_store_key.py` (219), `test_autosync.py` (135), `test_lab.py` (138),
`api/app/routers/test_integrations.py`. These are unit/mapping tests with injected
`httpx.MockTransport`; **they are not proof of commercial readiness** against a live account.

## 2. Database schema

| Migration | Contents |
|---|---|
| `api/db/migrations/007_pos_connect.sql` | `pos_providers`, `pos_connections`, `pos_sync_jobs`, `pos_source_records`, `pos_sync_errors`; `sales.pos_connection_id`, `products.pos_connection_id` |
| `api/db/migrations/013_loyverse_oauth.sql` | `pos_oauth_credentials` (encrypted tokens, `webhook_ids`), Loyverse catalog row |
| `api/db/migrations/014_connect_remove_and_store_keys.sql` | `pos_connections.removed_at` + clearing trigger, `pos_store_key_credentials`, `pos_notify_nonces` (replay protection) |
| `api/db/check_connect_readonly.sql` | read-only verification script |

Key columns for Phase 3:
- `pos_connections(org_id, provider_code, account_ref, display_name, status, config jsonb, credential_ref, cursor jsonb, last_sync_at, last_success_at, last_error, sync_count, removed_at)` — `status ∈ pending|connected|paused|error|disconnected`.
- `pos_source_records(connection_id, event_type, external_id, entity, internal_id, content_hash, source_version, occurred_at)` with **`unique (connection_id, event_type, external_id)`** — the identity/idempotency backbone.
- `pos_sync_jobs(trigger ∈ manual|scheduled|webhook|initial, status ∈ running|success|partial|failed, counts jsonb, cursor_before, cursor_after, error)`.
- `pos_sync_errors(status ∈ open|retried|resolved, payload, error)` — failed records survive for review and retry.

RLS is enabled with **no policies** on all Connect tables and privileges revoked from `anon` /
`authenticated`, so only the application role reaches them (same pattern as migrations 001/002/004). **IV** (pattern), **IU** (not re-verified in this session).

`pos_providers` seed currently marks `loyverse` as `status='coming_soon', is_implemented=false`
*deliberately*: the wizard only offers it when the server is configured. **The catalog row is
therefore not the source of truth for availability — the server env is.**

## 3. Loyverse OAuth — as implemented

`api/app/services/pos/loyverse_oauth.py`

| Item | Value in code | Class |
|---|---|---|
| Authorize URL | `https://api.loyverse.com/oauth/authorize` | IV (matches official docs) |
| Token URL | `https://api.loyverse.com/oauth/token` | IV (matches docs) |
| Scopes requested | `SCOPES = ('MERCHANT_READ', 'STORES_READ', 'RECEIPTS_READ')` | IV — least privilege, **all read-only** |
| State/CSRF | HMAC-SHA256-signed `intent` bound to org + user + `sha256(state)`, 10-min TTL (`TTL = 600`) | IU |
| Token storage | Fernet-encrypted (`IDRAK_CONNECT_ENCRYPTION_KEY`) in `pos_oauth_credentials.credentials_encrypted`; never reaches browser or logs | IU |
| Token refresh | Under `pg_advisory_xact_lock('loyverse-token:'+account)`, handles refresh-token rotation | IU |
| Account binding | `(provider_code, account_ref=merchant_id)` primary key → **one Loyverse account belongs to exactly one organization**, enforced with `FOR UPDATE` + advisory lock; rebinding to another org returns 409 | IU |
| Currency guard | Merchant currency must equal `organizations.currency`, else 409 | IU |
| Initial history | `IMPORT_DAYS = 30` → `config.import_since` = now − 30 days | IU — **Phase 3 must make this client-chosen** |
| Webhook registered | `receipts.update` only, via `POST /webhooks/`, stored in `pos_oauth_credentials.webhook_ids`; failure is non-fatal and surfaces a secret-free message | IU (X) |
| Disconnect | Deletes our webhooks at Loyverse (best effort), wipes tokens, keeps the binding | IU |
| Server config (all-or-nothing) | `LOYVERSE_ENABLED=on`, `LOYVERSE_CLIENT_ID`, `LOYVERSE_CLIENT_SECRET`, `LOYVERSE_REDIRECT_URI` (https), `LOYVERSE_WEBHOOK_URL` (https) | IU |

Scopes **used in practice**: `MERCHANT_READ` (currency, business name, merchant id),
`STORES_READ` (branch names, allowed store ids), `RECEIPTS_READ` (receipts). Nothing else is
requested, so items, variants, inventory, customers, suppliers, taxes, payment types, employees
and shifts are **currently unreachable** — Phase 3 must widen the scope set (see
DATA_COVERAGE_MATRIX).

## 4. Webhooks and signature verification

- Loyverse: `verify_signature()` in `loyverse.py` — lowercase hex **HMAC-SHA1** of the raw body
  keyed with the **client secret**, constant-time compare, 40-char length check. This matches the
  official documentation exactly (OAuth-app-owned webhooks are the only signed ones). **IV**
  against the docs, **IU** against a live delivery.
- `handle_webhook()` treats the payload as a **trigger only** and re-fetches through the API — the
  right design; payload data is never trusted into the legal tables.
- Lab notifications: `autosync.py` — HMAC-SHA256 over `b'idrak-lab-notify:' + raw`, 300-second
  clock-skew window, nonce regex, 1 KiB body cap, `pos_notify_nonces` replay table,
  `MAX_RUNS_PER_MINUTE = 30`. **IU** (tested with `test_autosync.py`).
- WooCommerce: **M** — no connector, no signature verification, no topics. Would be
  base64 HMAC-SHA256 in `X-WC-Webhook-Signature`.
- There is also a generic `POST /integrations/webhooks/{provider_code}/{conn_id}` route; the base
  adapter raises `NotImplementedError` for `verify_webhook`, so no unverified receiver exists.

## 5. Initial import and incremental sync

`LoyverseAdapter.initial_events()` returns `[]` **by design** — history is pulled through
`fetch_changes` starting from the cursor set at connect time. So there is **one** code path, which
is good, but it means:

- The import window is governed by `config.import_since` (30 days, server-chosen). **P**
- `fetch_changes` walks bounded time windows: `INITIAL_WINDOW = 1 day`, `PAGE_LIMIT = 250`,
  `MAX_PAGES_PER_WINDOW = 40` (10,000 receipts), window quartered on overflow down to a 5-minute
  floor then `SourceTemporaryError`, widened back gradually; `OVERLAP = 5 minutes` re-read each
  run so late-indexed receipts are not lost; max 30 windows per run, cursor resumes. **IV** (unit
  tests), **X** (never run against a real high-volume account).
- Cursor shape: `{'updated_at_min': ..., 'window_seconds': ...}` in `pos_connections.cursor`.

Receipt mapping (`map_receipt`) decisions, all deliberate and tested:
- invoice number = `receipt_number`; identity = (org, `loyverse`, merchant_id, receipt_number).
- line unit price = `gross_total_money / quantity`; line discount = line `total_discount`;
  **sale-level discount forced to 0** because receipt-level discounts are already inside line
  discounts — prevents double counting.
- tax added = **ADDED** taxes only; INCLUDED taxes are already in prices.
- **Reconciliation gate**: if `sale.total()` differs from `total_money − tip − surcharge` by more
  than `TOLERANCE = 0.011`, the receipt is **not imported** and is reported for review
  (`UnimportableReceipt` → `pos_sync_errors`). No silent mismatch. **IV**
- `REFUND` receipts become their own `returned` invoice; `cancelled_at` becomes `void` (an already
  imported invoice is voided, never deleted).
- `occurred_at = receipt_date`, `version = updated_at`.
- Only receipts from `config.allowed_store_ids` are imported.

## 6. What the system actually imports today

| Data | State | Evidence |
|---|---|---|
| Sales / receipts (Loyverse) | **IU** (mapping IV, live X) | `loyverse.map_receipt`, `pipeline._apply_sale` |
| Refunds and cancellations | **IU** | `EVENT_REFUND`, `EVENT_SALE_VOID` |
| Line items with unit cost | **IU** | `SaleLine.unit_cost` ← Loyverse `line_items[].cost` |
| Branches / stores | **IU** | `config.store_names`, `pipeline._resolve_branch` |
| Payment method (cash/card only) | **P** | `loyverse._payment()` collapses everything non-CASH to `card`; `model.VALID_PAYMENTS` has cash/card/cliq/wallet/online |
| Products (created on demand from sale lines) | **P** | `pipeline._resolve_product` creates a product when a sale line has no match |
| Product catalogue import (items/variants) | **M** | no `ITEMS_READ` scope, no items adapter |
| Inventory levels | **M** for Loyverse (`capabilities.inventory=False`); pipeline supports it | `_set_inventory`, `_move_inventory`, `EVENT_INVENTORY` |
| Inventory movements from source | **P** | pipeline moves stock as a side effect of sales/refunds, with prior-effect reversal (`_reverse_prior_sale_inventory`) — no source movement feed |
| Customers | **P** | `_resolve_customer` matches by phone only; Loyverse customer data not fetched (no scope) |
| Employees / cashiers | **P** | `_resolve_employee` creates from a name; Loyverse employees not fetched |
| Categories, taxes, payment types, suppliers, shifts, POS devices, discounts, modifiers, variants | **M** | no scope, no adapter |
| WooCommerce — everything | **M** | no connector at all |

Partially supported in code but unreachable for Loyverse: `EVENT_PRODUCT` (price/cost update) and
`EVENT_INVENTORY` are fully implemented in `model.py` and `pipeline.py` and exercised by the Demo
and Lab adapters — Phase 3 can light them up for Loyverse/WooCommerce without new pipeline
primitives.

## 7. Automatic sync today

- Webhook-driven pull: `autosync.handle_lab_notify` / `loyverse_oauth.handle_webhook` →
  `pipeline.run_sync(trigger='webhook')`. Gated by **`POS_AUTOSYNC_WEBHOOKS=on`** (global, default
  `off`) **and** per-connection `config.autosync == 'webhook'`. **IU**
- Scheduled: one Vercel cron only — `api/vercel.json` → `{"path": "/integrations/cron/store-catch-up", "schedule": "15 3 * * *"}`, `maxDuration: 300`. It is the **store** catch-up; there is **no scheduled Loyverse reconciliation**. **P**
- Deployment diagnostics in `.diagnostics/idrak1-production-rollout/*.json` report `"crons": []` for the production project — **X: confirm whether the cron is actually registered in production.**
- Manual: `POST /integrations/connections/{id}/sync` ("Sync now"), `POST /integrations/catch-up`.
- No durable job queue, no worker, no retry scheduler: a failed sync waits for the next webhook or
  a manual Sync now. **M**

## 8. Error handling and retry

- `SourceAuthError` (401/402/403 → reconnect needed) vs `SourceTemporaryError` (429/5xx/network →
  retry next run, **cursor not advanced**). **IV** by design in `adapter.py`/`loyverse.py`.
- Per-record failures land in `pos_sync_errors` with payload and reason; the batch is not dropped
  (`model.InvalidEvent` is caught per event). **IV**
- Job outcome `partial` when some records succeed and some fail (`sync_logic.SyncCounts.status`). **IV**
- **Missing**: automatic retry with backoff, dead-letter replay, and any scheduled reconciliation
  of `pos_sync_errors`. Retry today is "the next webhook or a human". **M**
- `sync_logic.reconcile(expected, present)` exists as pure logic but **is not wired to any source
  count**. **P**

## 9. Multi-account and multi-branch

- Multi-account: the schema allows it — `pos_connections` is keyed by id with
  `(org_id, provider_code, account_ref)` lookups, and `pos_oauth_credentials` is keyed by
  `(provider_code, account_ref)`. But `loyverse_oauth.connect()` does
  `... ORDER BY created_at LIMIT 1 FOR UPDATE` on `(org_id, provider_code, account_ref)` — correct
  per account, so **two different Loyverse merchants in one org should work**; never tested. **P/X**
- The wizard offers a single Loyverse card and no account picker. **P**
- Multi-branch: `config.allowed_store_ids` + `store_names`, branch resolved/created by name in
  `pipeline._resolve_branch`. **IU** — branch matching is **by name**, which Phase 3 must replace
  with store-id mapping (rule 2 of the data-safety rules).

## 10. External IDs, identity mapping, deduplication

- Identity: `pos_source_records.unique(connection_id, event_type, external_id)`.
- Decision function `sync_logic.decide(existing, incoming_hash, incoming_version)` →
  `insert | update | skip_duplicate | skip_stale`, with numeric-aware version comparison. **IV**
- Content fingerprint: `model.Event.content_hash()` — stable `sha256` of the canonical payload.
- Product matching `pipeline._resolve_product`: barcode (validated by `_valid_barcode`) → then
  **name** → else create, with `pos_connection_id` stamped. **Name matching is a Phase 3 risk**
  (rule 2) and SKU is not used as a matching key even though Loyverse and WooCommerce both expose it.
- Customer matching: **phone only**. Employee matching: **name only**.
- **Cross-platform deduplication (same order in both WooCommerce and Loyverse): M.** Nothing today
  reconciles two connections against each other; `connection_id` is part of the uniqueness key, so
  the same order arriving from both platforms would create **two sales**. This is the single
  biggest correctness gap for Phase 3.

## 11. How Connect data reaches the IDRAK engines

Connect writes the same legal tables as the manual import, so every engine downstream reads it
with no change:
- `sales(id, org_id, branch_id, employee_id, customer_id, invoice_number, sold_at, status, channel, pos_connection_id, ...)`
- `sale_items(sale_id, product_id, quantity, unit_price, unit_cost, discount, line_total)`
- `products(..., sku, barcode, cost, price, pos_connection_id)`
- `inventory_levels(org_id, branch_id, product_id, quantity, updated_at)`

`pipeline._default_channel(provider_code)` writes `sales.channel`, so **data source
(`pos_connection_id`) and sales channel (`sales.channel`) are already separate columns** — data
safety rule 7 is structurally satisfied. **IV**

`sale_items.unit_cost` is written **from the receipt line's own cost at sale time**
(Loyverse `line_items[].cost`), not from today's product cost — data-safety rule 9 is structurally
satisfied for Loyverse sales. **IU — must be covered by an explicit regression test in Phase 3.**

Stock movement on a sale is applied once, with the prior effect reversed first when a sale is
updated (`_reverse_prior_sale_inventory`), so re-sync does not double stock. **IU**

## 12. Dependencies on Lab, store API keys and feature flags

| Dependency | Where | Phase 3 action |
|---|---|---|
| `POS_AUTOSYNC_WEBHOOKS` (default `off`) | `autosync.enabled_globally()` | must be `on` for continuous sync; decide per environment |
| `LOYVERSE_ENABLED` + 4 Loyverse vars | `loyverse_oauth.config()` | required in production |
| `IDRAK_CONNECT_ENCRYPTION_KEY` | `pairing.cipher()`, used by Loyverse + store keys | required; rotation plan missing (**M**) |
| `IDRAK_STORE_API_KEYS`, `IDRAK_STORE_API_KEYS_ORGS` | `store_key.py` | Lab store only — not needed by WooCommerce |
| `CRON_SECRET` | `/integrations/cron/store-catch-up` | reuse for the new reconciliation cron |
| Lab provider codes `lab_pos`, `lab_web` | `model.ts` `LAB_CODES`, `registry.REGISTRY`, `pairing.py` | remove from the **client** UI only; keep server-side for internal testing |
| `tools/idrak-connect-lab/*` (72 files) | separate app | untouched; stays an internal test system |
| Demo connector `demo` | `registry.py`, `pos_providers` seed | keep for internal tests; hide from client UI |

## 13. Summary of gaps that Phase 3 must close

**Missing (M):** WooCommerce connector entirely · cross-platform deduplication · durable
background jobs with retry/backoff · scheduled reconciliation for POS · inventory feed from
Loyverse · product/variant/category/tax/payment-type/supplier/customer/employee import ·
client-chosen historical range · encryption-key rotation · data-coverage surface in the UI ·
authoritative-stock-source selection · conflict review queue.

**Partial (P):** payment-method fidelity · product matching (name-based) · branch matching
(name-based) · multi-account UX · reconciliation wiring · cron coverage.

**Requires external verification (X):** every live Loyverse behaviour (OAuth round trip, webhook
delivery and signature, rate limiting at 300 req/300 s, pagination at scale, 402 on lapsed
subscription), the production cron registration, and all WooCommerce behaviour.
