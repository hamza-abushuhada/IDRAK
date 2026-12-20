# Phase 3 — Test plan

Governing rule: **mock tests alone are not evidence of commercial readiness.** Every test below is
labelled with what it can and cannot prove.

- **M** — mock/unit (injected `httpx.MockTransport`, pure logic). Proves mapping and decisions.
- **PG** — real-PostgreSQL integration in GitHub Actions. Proves persistence, isolation, concurrency.
- **R** — needs a **real** Loyverse or WooCommerce account. The only thing that proves the
  integration works commercially.
- **UI** — browser test (AR/EN, RTL/LTR, desktop and mobile).

## 1. Infrastructure — reuse what exists

The repo already has the correct pattern: `.github/workflows/import-safety.yml` and
`reports-center.yml` each start a `postgres:16` **service container**, create their own database,
apply `api/db/migrations`, run on synthetic data and drop it. The container is reachable on
localhost only, holds nothing and needs **no secret**.

Add `.github/workflows/idrak-connect.yml` on the same model, triggered on
`paths: ["api/app/services/pos/**", "api/app/routers/integrations.py", "api/db/migrations/**", ".github/workflows/idrak-connect.yml"]`.

The existing suites skip when no server is given, and **a skipped test proves nothing** — the new
workflow must fail, not skip, when the database is absent in CI.

Real-account tests (**R**) are **not** run in CI: they need credentials, which never enter the
repository. They are run manually against the test accounts from T0.1 and their results are
recorded in `qa/` with the date, exactly as previous phases did.

## 2. Test matrix

### 2.1 Connector authentication

| # | Test | Kind |
|---|---|---|
| A1 | Loyverse signed intent: bound to org + user + `sha256(state)`, 10-minute expiry, tamper rejected | M |
| A2 | Loyverse token exchange, refresh under lock, refresh-token rotation preserved | M |
| A3 | Loyverse account bound to a second org → 409; binding survives disconnect | PG |
| A4 | Loyverse currency mismatch → 409, nothing written | PG |
| A5 | Loyverse: wider scopes requested; 403 from the source → connection shows **needs reconnection**, not a generic error | M + R |
| A6 | Full Loyverse OAuth round trip, real merchant | **R** |
| A7 | WooCommerce `/wc-auth/v1/authorize` with `scope=read`; callback returns HTTP 200; key stored encrypted | M |
| A8 | WooCommerce callback: replay rejected, expired intent rejected, intent bound to the signing org | PG |
| A9 | WooCommerce **SSRF**: private, link-local, loopback and redirecting hosts rejected at connect **and on every later request** | M |
| A10 | WooCommerce secret never appears in any log line or API response | M |
| A11 | Real store links with one approval; `read` key confirmed sufficient (or not) for webhooks | **R** |

### 2.2 Webhook signature verification

| # | Test | Kind |
|---|---|---|
| B1 | Loyverse `X-Loyverse-Signature`: lowercase hex HMAC-SHA1 of the **raw** body with the client secret; wrong length, wrong case, wrong key and empty body all rejected | M |
| B2 | Unsigned webhook (personal-access-token-owned) rejected — never processed | M |
| B3 | Payload treated as a trigger only: no field from the payload reaches the legal tables | M |
| B4 | Lab notify: HMAC-SHA256, 300 s skew window, nonce replay rejected via `pos_notify_nonces` | PG |
| B5 | WooCommerce `X-WC-Webhook-Signature`: base64 HMAC-SHA256 over the raw body | M |
| B6 | Real webhook delivery verifies on both platforms (the exact signed input is **undocumented** for WooCommerce) | **R** |
| B7 | Webhook health: a webhook deleted or disabled at the source is recreated on the next run | M + R |

### 2.3 Historical import

| # | Test | Kind |
|---|---|---|
| C1 | Client-chosen range sets `config.import_since`; the import is enqueued, not run inline | PG |
| C2 | Bounded windows: overflow quarters the window to the 5-minute floor, then raises `SourceTemporaryError` | M |
| C3 | Cursor resumption: an interrupted import resumes from `cursor` and imports **no duplicate** | PG |
| C4 | Boundary receipts (inside `OVERLAP`) are re-read and skipped by content hash | PG |
| C5 | A 12-month import on a real merchant completes, resumably, within the function ceiling per invocation | **R** |
| C6 | How far back the API actually serves (Loyverse Q2) | **R** |

### 2.4 Incremental sync

| # | Test | Kind |
|---|---|---|
| D1 | `sync_logic.decide`: insert / update / skip_duplicate / skip_stale, including numeric version comparison | M |
| D2 | Out-of-order delivery: an older `updated_at` never overwrites a newer record | PG |
| D3 | WooCommerce `modified_after` + `orderby=modified&order=asc` pagination follows the `Link` header to the end | M |
| D4 | An order edited at the source updates the existing sale rather than creating a second one | PG + R |
| D5 | Reconciliation detects a deliberately skipped event and recovers it | PG |

### 2.5 Multiple accounts

| # | Test | Kind |
|---|---|---|
| E1 | Two Loyverse merchants in one organization: separate connections, separate cursors, no cross-contamination of sales | PG |
| E2 | Loyverse **and** WooCommerce in one organization simultaneously | PG |
| E3 | Same invoice number in two accounts does not collide (identity includes `account_ref`) | PG |
| E4 | Rate budget is per `account_ref`, so one busy account does not starve another | PG |
| E5 | Two real accounts linked at once | **R** |

### 2.6 Cross-platform deduplication

| # | Test | Kind |
|---|---|---|
| F1 | Deduplication is **off** by default; two platforms produce two honest sales | PG |
| F2 | With dedup on and strong evidence: the same order from both platforms yields one sale and one linked duplicate | PG |
| F3 | Two genuinely different orders with the same total stay separate | PG |
| F4 | A partial match creates a **conflict row**, not a merge | PG |
| F5 | **No merge ever occurs on name similarity alone** | PG |

### 2.7 Shared inventory

| # | Test | Kind |
|---|---|---|
| G1 | Two connections report stock; only the authoritative one writes `inventory_levels` | PG |
| G2 | Absolute balance and sale-derived delta do not both apply in one window | PG |
| G3 | Re-syncing a sale does not double the stock movement (prior effect reversed) | PG |
| G4 | `manage_stock=false` in WooCommerce → stock **unavailable**, never `0` | PG |

### 2.8 Excel overlap

| # | Test | Kind |
|---|---|---|
| H1 | A Connect sync cannot update or delete a sale whose `pos_connection_id IS NULL` | PG |
| H2 | An Excel-imported product is not overwritten by a catalogue import; the link is recorded in `pos_entity_map` instead | PG |
| H3 | Excel and Connect data coexist in the same period without double counting | PG |

### 2.9 Refunds and cancellations

| # | Test | Kind |
|---|---|---|
| I1 | Loyverse `REFUND` receipt → its own `returned` sale, linked by `refund_for` | M |
| I2 | `cancelled_at` → existing invoice set to `void`, **never deleted** | PG |
| I3 | WooCommerce full and partial refunds → correct `returned` amounts | M |
| I4 | A `cancelled` order never counts as a realised sale | PG |
| I5 | An unpaid order (`date_paid` absent) is not counted as realised | PG |
| I6 | Refund discovered through `order.updated` (there is **no refund webhook topic**) | M + R |

### 2.10 Historical cost preservation

| # | Test | Kind |
|---|---|---|
| J1 | `sale_items.unit_cost` is taken from the receipt line's own `cost`, not from `products.cost` | M + PG |
| J2 | **Changing `products.cost` leaves every existing `sale_items.unit_cost` unchanged** | PG |
| J3 | A catalogue import does not rewrite historical cost | PG |
| J4 | A WooCommerce sale with no available cost writes **no** cost and marks the gap — it does not write `0` | PG |

> J2 and J4 are release blockers. They encode data-safety rules 9 and 14.

### 2.11 Tenant isolation

| # | Test | Kind |
|---|---|---|
| K1 | Every Connect query is filtered by `org_id`; a webhook for org A never writes org B | PG |
| K2 | New tables have RLS enabled with no policies and privileges revoked from `anon`/`authenticated` | PG |
| K3 | A job claimed for one org cannot touch another org's connection | PG |

### 2.12 Credential security

| # | Test | Kind |
|---|---|---|
| L1 | Tokens and consumer secrets are Fernet-encrypted at rest; plaintext appears nowhere in the database | PG |
| L2 | No credential appears in any log, error message or API response | M |
| L3 | Disconnect wipes the credential and keeps the binding | PG |
| L4 | Key rotation: a documented path re-encrypts without losing connections | PG |

### 2.13 Retry and recovery

| # | Test | Kind |
|---|---|---|
| M1 | 429 → `SourceTemporaryError`, cursor **not** advanced, retried with backoff | M |
| M2 | 401/402/403 → `SourceAuthError`, **no retry**, connection marked needs-reconnection | M |
| M3 | A crashed worker's lease expires and the job is reclaimed exactly once | PG |
| M4 | Partial failure: some records succeed, some land in `pos_sync_errors`, job status `partial` | PG |
| M5 | Loyverse rate budget of 300 requests / 300 s per account is respected under load | PG + R |
| M6 | A real 429 from Loyverse is handled without data loss | **R** |

### 2.14 Disconnect and reconnect

| # | Test | Kind |
|---|---|---|
| N1 | Disconnect removes our webhooks at the source (best effort) and wipes tokens | M + R |
| N2 | Sales, returns, sync history, source records and audit entries **survive** disconnect | PG |
| N3 | Reconnect clears `removed_at` via the existing trigger and resumes from the stored cursor without re-importing | PG |
| N4 | Reconnect after a scope widening works and does not duplicate history | PG + R |

### 2.15 Interface

| # | Test | Kind |
|---|---|---|
| O1 | AR and EN copy exactly as approved; RTL and LTR correct | UI |
| O2 | Desktop and mobile layouts | UI |
| O3 | Only Loyverse (POS) and WooCommerce (Online Store) are offered; **no "coming soon" card exists**; IDRAK Connect Lab is absent from the client path | UI |
| O4 | Type is chosen before platform; the 4-phase stepper is unchanged | UI |
| O5 | **No progress percentage and no unbacked update time appears anywhere** | UI |
| O6 | The four connection states render correctly, each driven by real data | UI |
| O7 | "Connect another account" works for an already-connected platform | UI |

### 2.16 Performance and parity

| # | Test | Kind |
|---|---|---|
| P1 | No regression in dashboard, sales and report query timings after Connect data lands | PG |
| P2 | Index coverage for the new tables under a realistic row count | PG |
| P3 | **Financial and report parity**: against a frozen dataset, totals, margins, taxes, refunds and every Reports Centre report match the pre-Phase-3 figures exactly, with no formula changed | PG |
| P4 | Engine coverage: each function reads the new data, and a function whose data the platform does not provide shows *unavailable*, not zero | PG + UI |

> P3 is the final gate. Reuse the frozen-dataset method from the Phase 2 Reports Centre work rather
> than inventing a new one.

## 3. Tests that require real accounts — the honest list

Nothing below can be proven in CI: **A6, A11, B6, B7, C5, C6, D4, E5, M5, M6, N1, N4**, plus every
question in DATA_COVERAGE_MATRIX §A.6 and §B.6 — above all whether Loyverse API access and the
inventory / supplier / employee scopes are gated by a paid plan, and whether a WooCommerce `read`
key can manage webhooks.

**The platform integration must not be declared commercially ready until these have been run
against a real Loyverse merchant and a real WooCommerce store, and the results recorded in `qa/`
with the date.**

## 4. Release gates

1. All M and PG tests green in CI.
2. J2, J4, H1, F5, K1 green — the data-safety blockers.
3. P3 financial and report parity exact.
4. The real-account list in §3 executed and recorded.
5. Open questions in the matrix answered or explicitly accepted as risks by the owner.
