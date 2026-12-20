# Data Coverage Matrix — Loyverse and WooCommerce

Built 2026-12-20 from the official documentation:
- Loyverse API v1.0 reference — https://developer.loyverse.com/docs/ (read in full; the page is
  JavaScript-rendered, so a plain HTTP fetch returns only a shell — it must be read in a real
  browser).
- WooCommerce REST API v3 — https://developer.woocommerce.com/docs/apis/rest-api/ and
  https://woocommerce.github.io/woocommerce-rest-api-docs/

**Documented** = stated in the official docs. **Needs real-account test** = not stated, or stated
ambiguously, and must be proven against a live account before it is relied on. Nothing in this
file is an assumption presented as fact.

---

## Part A — Loyverse

### A.1 Authentication (documented)

| Item | Value |
|---|---|
| Base URL | `https://api.loyverse.com/v1.0` |
| Methods | Personal access token (full account access) **or** OAuth 2.0 authorization code |
| Authorize | `https://api.loyverse.com/oauth/authorize?client_id=&scope=&response_type=code&redirect_uri=&state=` — scopes separated by a space (`%20`) |
| Token | `POST https://api.loyverse.com/oauth/token`, `application/x-www-form-urlencoded`, `grant_type=authorization_code` with `client_id`, `client_secret`, `redirect_uri`, `code` |
| Token response | `access_token`, `token_type: Bearer`, `expires_in` (example **43200 s = 12 h**), `refresh_token`, `scope` |
| Refresh | Same token URL with `grant_type=refresh_token` + `client_id`, `client_secret`, `refresh_token` |
| OpenID Connect | Supported — `OPENID` scope yields an RS256 `id_token`; `/userinfo`, `/.well-known/jwks.json`, `/.well-known/openid-configuration` |
| Times | **All API dates and times are UTC** |
| Soft deletion | Most records soft-delete; hidden unless `show_deleted=true`, carry `deleted_at`. Customers are **not** soft-deleted (personal-data rules) |

**Read scopes available (exact strings):** `CUSTOMERS_READ`, `EMPLOYEES_READ`, `ITEMS_READ`
(items, categories, discounts and modifiers), `INVENTORY_READ`, `MERCHANT_READ`,
`PAYMENT_TYPES_READ`, `POS_DEVICES_READ`, `RECEIPTS_READ`, `SHIFTS_READ`, `STORES_READ`,
`SUPPLIERS_READ`, `TAXES_READ`. (Write scopes exist and are **not** requested.)

IDRAK requests today: `MERCHANT_READ`, `STORES_READ`, `RECEIPTS_READ` only.

### A.2 Pagination, rate limits, errors (documented)

- Cursor pagination: response carries `cursor`; pass it back to get the next batch; **no `cursor`
  field = last page.** `limit` default **50**, **maximum 250**.
- Rate limit: **300 requests per 300 seconds per account**, plus unspecified "additional
  resource-based rate limits"; over the limit returns **429 RATE_LIMITED**. Apps "should be
  prepared to implement retry behavior".
- Error codes that matter: `401 UNAUTHORIZED`, **`402 PAYMENT_REQUIRED` — "The subscription of
  account has lapsed"**, `403 FORBIDDEN` (permission), `404`, `429`, `400 INVALID_CURSOR`,
  `400 INVALID_RANGE`, `500`.

### A.3 Webhooks (documented)

| Item | Value |
|---|---|
| Events | `receipts.update` (receipt created or updated), `items.update`, `inventory_levels.update`, `customers.update`, `shifts.create` |
| Registration | `GET/POST /webhooks/`, `GET/DELETE /webhooks/{webhook_id}`, or the dashboard |
| Uniqueness | One event per webhook; `(event type, url)` must be unique; URL must be HTTPS and reachable |
| **Signature** | **Only webhooks created by an OAuth 2.0 application are signed.** `X-Loyverse-Signature` = lowercase hex **HMAC-SHA1** over the **raw request body**, keyed with the application's **Client Secret**; compare in constant time. Personal-access-token webhooks are **unsigned** |
| Other header | `X-Loyverse-API-version` (e.g. `v1.0`) |
| Batching | Batch updates arrive as several requests with **max 100 objects per array** |
| Retries | Non-2xx (and redirects) count as failure; Loyverse retries **200 times over 48 hours**, then sets the webhook to **Disabled** and emails the developer |

**Consequence for IDRAK:** webhooks must be created with the OAuth token (as the code already
does) or they arrive unsigned and must be rejected. A 48-hour outage **disables** the webhook —
Phase 3 needs a scheduled re-assert of webhook existence and status.

### A.4 Endpoint inventory (documented — the complete v1.0 surface)

`/categories` · `/customers` · `/discounts` · `/employees` (read only) · `/inventory` ·
`/items` (+ `/items/{id}/image`) · `/merchant/` · `/modifiers` · `/payment_types` (read only) ·
`/pos_devices` · `/receipts` (+ `/receipts/{receipt_number}`, `POST /receipts/{receipt_number}/refund`) ·
`/shifts` (read only) · `/stores` (read only) · `/suppliers/` · `/taxes` · `/variants` · `/webhooks/`

**There is no purchase-order endpoint, no expense endpoint, no inventory-movement/history
endpoint, and no batch/expiry endpoint in the v1.0 API.**

### A.5 Coverage by data type — Loyverse

| Data type | Available? | Endpoint / mechanism | Scope | Webhook | Polling needed | Fits IDRAK model? |
|---|---|---|---|---|---|---|
| Sales / receipts | **Yes** | `GET /receipts` (`updated_at_min/max`, `store_id`, `limit`≤250, cursor); `receipt_type SALE\|REFUND` | `RECEIPTS_READ` | `receipts.update` | Yes, for reconciliation | **Yes — already mapped** → `sales` |
| Receipt line items | **Yes** | `line_items[]`: `quantity`, `price`, `gross_total_money`, `total_money`, `total_discount`, **`cost`**, **`cost_total`**, `item_name`, `variant_name`, `sku`, `line_note`, `line_discounts` | `RECEIPTS_READ` | same | — | **Yes** → `sale_items` |
| Refunds / returns | **Yes** | `receipt_type = REFUND` with `refund_for`; cancellations via `cancelled_at` | `RECEIPTS_READ` | `receipts.update` | — | **Yes** → status `returned` / `void` |
| **Historical unit cost** | **Yes — per receipt line** | `line_items[].cost` and `cost_total` are the cost **at the time of the receipt** | `RECEIPTS_READ` | — | — | **Yes** → `sale_items.unit_cost`. This is why rule 9 holds |
| Products / items | **Yes** | `GET /items` | `ITEMS_READ` | `items.update` | Yes | Yes → `products` |
| Variants | **Yes** | `GET /variants`: `item_id`, `sku`, `barcode`, **`cost`**, **`purchase_cost`**, `option1..3_value`, `default_pricing_type`, `primary_supplier_id`, `tax_ids`, `reference_variant_id` | `ITEMS_READ` | `items.update` | Yes | Yes — but IDRAK `products` has no variant dimension (**gap**) |
| SKU / barcode | **Yes** | `sku`, `barcode` on variants; `sku` on receipt lines | `ITEMS_READ` | — | — | Yes → `products.sku`, `products.barcode` |
| Categories | **Yes** | `GET /categories` (`name`, `color`) | `ITEMS_READ` | `items.update` | Yes | Yes |
| Prices | **Yes** | variant pricing / item `price`; `default_pricing_type` (e.g. `FIXED`) | `ITEMS_READ` | `items.update` | Yes | Yes → `products.price` |
| Discounts | **Yes** | `GET /discounts`; per-line `line_discounts`, `total_discount`; receipt `total_discount` | `ITEMS_READ` / `RECEIPTS_READ` | — | — | Partly — IDRAK stores discount amounts, not discount definitions |
| Current cost | **Yes** | variant `cost`, `purchase_cost` | `ITEMS_READ` | `items.update` | Yes | Yes → `products.cost` |
| Historical cost series | **No** | Only the cost embedded in each receipt line | — | — | — | Acceptable: receipt lines give the historical truth |
| Inventory balances | **Yes** | `GET /inventory` → `{variant_id, store_id, in_stock, updated_at}` (`in_stock` ≤ 9 999 999.999) | `INVENTORY_READ` | `inventory_levels.update` | Yes | Yes → `inventory_levels` (per branch) |
| Inventory movements | **No** | No movement/history endpoint. Only balances, plus sale-derived movement | — | — | — | Must be **derived**; never presented as a source feed |
| Purchase orders | **No** | Not in v1.0 | — | — | — | Reorder Planner cannot get real POs from Loyverse |
| Suppliers | **Yes** | `GET /suppliers/`; variants carry `primary_supplier_id` | `SUPPLIERS_READ` | — | Yes | Yes → suppliers + product→supplier link |
| Customers | **Yes** | `GET /customers` (`created_at_min/max`, `updated_at_min/max`, cursor) — `name`, `email`, `phone_number`, address fields, `customer_code`, `first_visit`, `last_visit`, `total_visits`, `total_spent`, `total_points`; **not soft-deleted**, `permanent_deletion_at` ≈ 24 h | `CUSTOMERS_READ` | `customers.update` | Yes | Yes → `customers`. **Personal data: needs a privacy decision** |
| Employees | **Yes (read only)** | `GET /employees` | `EMPLOYEES_READ` | — | Yes | Yes → `employees` |
| Stores / branches | **Yes** | `GET /stores` | `STORES_READ` | — | Yes | Yes → `branches` (map by **store_id**, not name) |
| POS devices | **Yes** | `GET /pos_devices` | `POS_DEVICES_READ` | — | — | Not needed |
| Shifts | **Yes** | `GET /shifts` | `SHIFTS_READ` | `shifts.create` | Yes | Useful for Operations (cash handling) — optional |
| Taxes | **Yes** | `GET /taxes`; receipts carry `total_taxes[{type: INCLUDED\|ADDED, money_amount}]`, `total_tax` | `TAXES_READ` | — | Yes | Yes — the INCLUDED/ADDED distinction is already handled |
| Payment methods | **Yes** | `GET /payment_types`; receipt `payments[{type, money_amount}]`, `CASHROUNDING` type exists | `PAYMENT_TYPES_READ` | — | Yes | **Partly** — IDRAK collapses to cash/card today |
| Payment status | **Implicit** | A receipt exists = the sale happened; no separate unpaid state | — | — | — | Fine for POS |
| Shipping | **No** | Not a POS concept | — | — | — | N/A |
| Operating expenses | **No** | Not in v1.0 | — | — | — | Money Leaks keeps using manual/Excel expenses |
| Batch / expiry | **No** | Not in v1.0 | — | — | — | Unavailable — must not be shown as zero |
| Currency | **Yes** | `GET /merchant/` → `currency{code, decimal_places}` | `MERCHANT_READ` | — | — | Yes — already guarded against org currency |
| Timezone | **Needs real-account test** | Docs state all API times are UTC; a merchant timezone field was not confirmed | `MERCHANT_READ` | — | — | IDRAK normalises to UTC and displays Amman time |
| Historical availability | **Needs real-account test** | No documented limit on how far back `/receipts` goes; `updated_at_min` has no stated floor | — | — | — | Assume "as far as the account has data" **only after testing** |

### A.6 Loyverse — open questions (must be answered with a real account)

1. **Is API/webhook access gated by a paid plan?** `402 PAYMENT_REQUIRED` ("subscription of account
   has lapsed") is documented as an error, and personal access tokens are described as available
   "in the back office", but **no pricing or plan requirement for API access is stated anywhere in
   the reference**. Loyverse sells paid add-ons (e.g. advanced inventory, employee management) —
   whether `INVENTORY_READ`, `SUPPLIERS_READ` or `EMPLOYEES_READ` return data on a free account is
   **unknown and commercially important**.
2. How far back `/receipts` actually serves data, and whether a very old `updated_at_min` is
   accepted or rejected with `INVALID_RANGE`.
3. Whether the "additional resource-based rate limits" bite before 300/300 s on `/receipts` with
   `limit=250`.
4. Whether `/inventory` returns rows for a merchant without the inventory add-on.
5. Real `X-Loyverse-Signature` verification against a live delivery (the code is written to the doc).
6. Whether a merchant timezone is exposed on `/merchant/`.

---

## Part B — WooCommerce

### B.1 Authentication — fewest merchant steps, read-only (documented)

**Recommended: the Auth Endpoint.**
`GET https://{store}/wc-auth/v1/authorize?app_name=&scope=read&user_id=&return_url=&callback_url=`

- `scope` ∈ `read` | `write` | `read_write` — **mandatory**. Use **`read`**.
- `user_id` is **the app's own user identifier**, not a WooCommerce user id (the docs say this in
  capitals).
- `callback_url` **must be HTTPS**. WooCommerce POSTs JSON to it:
  `key_id`, `user_id`, `consumer_key`, `consumer_secret`, `key_permissions`.
- The callback **must return HTTP 200**, or WooCommerce deletes the key and shows an error.
- The browser is then redirected to `return_url` with `success` (1 approved, 0 denied) and `user_id`.
- Merchant steps: open one link, log in to WP admin, approve. **No copying or pasting of keys.**

Alternatives (worse for the client): manually created REST API keys (WooCommerce → Settings →
Advanced → REST API; secret shown once, must be pasted), Basic Auth over HTTPS with
`consumer_key:consumer_secret`, or OAuth 1.0a one-legged (HMAC-SHA1/SHA256) for non-HTTPS stores.
Query-string credentials are documented as **not recommended**.

Requests then use **Basic Auth over HTTPS** against `https://{store}/wp-json/wc/v3/...`.

**Can a `read` key manage webhooks? Not documented — needs a real-store test.** The docs say REST
access "conform[s] to that user's WordPress roles and capabilities" and that webhooks are created
with `POST /wp-json/wc/v3/webhooks`; a read-only key is *expected* to be refused. **This is a
design fork: see TECHNICAL_DESIGN §4.**

### B.2 Pagination, filters, limits (documented)

- `per_page` default **10**; **no documented maximum for list endpoints** (the 100-object cap
  applies to `/batch` endpoints) — **test it**. `page` (1-based), `offset`.
- `X-WP-Total`, `X-WP-TotalPages`, and a `Link` header with `next`/`prev`/`first`/`last` (the docs
  recommend following the `Link` header).
- Incremental filters: `after` / `before` (publish date, ISO 8601), `dates_are_gmt`, and
  **`modified_after` / `modified_before`** on orders and products, with `orderby=modified`.
  Recommended polling shape: `orders?modified_after=<ts>&orderby=modified&order=asc`.
- **No rate limits documented.** Host-level protection (e.g. ModSecurity) can still interfere.
- Minimum versions: **WooCommerce 3.5+, WordPress 4.4+, pretty permalinks required.**
  `Authorization` header supported from WooCommerce 3.0+.

### B.3 Webhooks (documented)

| Item | Value |
|---|---|
| Endpoint | `GET/POST/PUT/DELETE /wp-json/wc/v3/webhooks[/{id}]`, `/webhooks/batch` (≤100) |
| Core topics | `order.created`, `order.updated`, `order.deleted`; `product.created/updated/deleted`; `customer.*`; `coupon.*`; custom `action.{hook}` |
| **No refund, stock or variation topic** | Refund changes presumably surface as `order.updated` — **not documented, needs a real-store test** |
| Status | `active` \| `paused` \| `disabled`; `secret` is write-only (set it explicitly — the default is derived from an MD5 of user id + username) |
| Headers | `X-WC-Webhook-Source`, `-Topic`, `-Resource`, `-Event`, `-Signature`, `-ID`, `-Delivery-ID` |
| **Signature** | `X-WC-Webhook-Signature` = **base64** HMAC-**SHA256** of the payload keyed with the webhook secret. Whether the exact raw body is the signed input is **not stated — verify against a real delivery** |
| Delivery | HTTP POST via `wp_remote_post()`, processed by WP-Cron in the background |
| Failure | **5 consecutive non-2xx responses → the webhook is set to `disabled`** and must be re-enabled via the API |

**Consequence:** WooCommerce disables a webhook after only 5 failures (Loyverse tolerates 200 over
48 h). A scheduled health check that re-asserts webhook status is **mandatory**, not optional.

### B.4 Coverage by data type — WooCommerce

| Data type | Available? | Endpoint / field | Webhook | Polling | Fits IDRAK model? |
|---|---|---|---|---|---|
| Orders | **Yes** | `GET /orders` — `number`, `status`, `currency`, `total`, `total_tax`, `prices_include_tax`, `date_created`, **`date_paid`**, `date_completed`, `payment_method(_title)`, `transaction_id`, `customer_id`, `billing`, `shipping` | `order.created/updated` | Yes (`modified_after`) | Yes → `sales` |
| Order line items | **Yes** | `line_items[]`: `name`, `product_id`, `variation_id`, `quantity`, `subtotal`, `total`, `total_tax`, `taxes`, **`sku`**, `price`, `meta_data` | same | — | Yes → `sale_items` |
| Order statuses | **Yes (enum)** | `pending`, `processing`, `on-hold`, `completed`, `cancelled`, `refunded`, `failed`, `trash` | — | — | **Which count as realised sales is not documented** — use `date_paid` and decide explicitly (rule 11) |
| Refunds / returns | **Yes** | `GET /orders/{id}/refunds`, `GET /refunds` (read-only across orders) — `amount`, `reason`, `line_items`, `tax_lines` | **No topic** | **Yes — required** | Yes → `returned` |
| Products | **Yes** | `GET /products` — `type`, `status`, `sku`, **`global_unique_id`**, `regular_price`, `sale_price`, `price`, `manage_stock`, `stock_quantity`, `stock_status`, `tax_status`, `tax_class`, `categories` | `product.*` | Yes | Yes → `products` |
| Variations | **Yes** | `GET /products/{id}/variations` | `product.updated` (**needs test**) | Yes | Yes — no variant dimension in IDRAK (**gap**) |
| SKU | **Yes** | `sku` on products, variations and order line items | — | — | Yes — **primary cross-platform matching key** |
| Barcode | **Yes (core)** | `global_unique_id` — documented as "GTIN, UPC, EAN or ISBN" | — | — | Yes → `products.barcode`. Store-side validation **needs test** |
| Categories | **Yes** | `GET /products/categories` | — | Yes | Yes |
| Prices / discounts | **Yes** | `regular_price`, `sale_price`, `date_on_sale_from/_to`; order `discount_total`, `discount_tax`, `coupon_lines[{code, discount, discount_tax}]`; `GET /coupons` | — | Yes | Yes |
| Cost of goods | **Not in core v3 product fields** | Absent from the documented product/variation property tables | — | — | **Missing → the single biggest WooCommerce gap.** Needs a plugin, or IDRAK's own cost (Excel / Loyverse) |
| Stock quantity | **Yes** | `stock_quantity` (when `manage_stock`), `stock_status ∈ instock\|outofstock\|onbackorder` | `product.updated` | Yes | Yes → `inventory_levels` |
| Stock movements | **No** | No stock-history endpoint documented | — | — | Derived only |
| Purchase orders | **No** | Not in core | — | — | Missing |
| Suppliers | **No** | Not in core | — | — | Missing |
| Customers | **Yes** | `GET /customers` (`orderby`: id, include, name, registered_date) | `customer.*` | Yes | Yes → `customers`. **Personal data** |
| Employees | **No (not WooCommerce)** | WP users via `/wp/v2/users` — outside the WooCommerce API | — | — | Not imported |
| Store locations / warehouses | **No** | Shipping zones (`/shipping_zones`) are **not** warehouses | — | — | One logical branch per store |
| Taxes | **Yes** | Order `tax_lines[]` (`rate_code`, `rate_id`, `label`, `compound`, `tax_total`, `shipping_tax_total`), per-line `taxes`, `prices_include_tax`; `GET /taxes` rates | — | Yes | Yes — `prices_include_tax` is the WooCommerce analogue of Loyverse INCLUDED/ADDED |
| Payment methods | **Yes** | `payment_method`, `payment_method_title`, `transaction_id`; `GET /payment_gateways` | — | — | Yes — richer than IDRAK's current cash/card |
| Payment status | **Yes** | `date_paid` (read-only), `status`, `set_paid` (write — never used) | — | — | Yes — the gate for rule 11 |
| Shipping | **Yes** | `shipping_lines[{method_title, method_id, total, total_tax}]` | — | — | **No IDRAK column** — decide: cost line or ignore |
| Operating expenses | **No** | Not in core | — | — | Missing |
| Batch / expiry | **No** | Not in core | — | — | Missing |
| Currency | **Yes** | `GET /system_status` → `settings.currency`; each order carries its own `currency` | — | — | Yes — must equal `organizations.currency` (rule 12) |
| Timezone | **Yes** | `GET /system_status` → `environment.default_timezone` | — | — | Yes |
| Historical availability | **Full** | Orders are posts; `after`/`before` reach the whole history | — | — | Yes — history limited only by import time, not by the API |

### B.5 WooCommerce — version-gated and plugin-only

- `compute_totals` on refunds and `POST /orders/{id}/refunds/preview`: **WooCommerce 11.1+**.
  On older stores `compute_totals` is **silently ignored**, so a quantity-only refund becomes
  `0.00` — a real financial trap if IDRAK ever computed refunds (it does not; it reads them).
- API keys authenticated only during REST requests: 11.2.2+. Keys not run as the key's user for
  Store API requests: 11.3.1+.
- **Plugin or custom, not core:** COGS, multi-warehouse inventory, purchase orders, suppliers,
  expenses, batch/expiry, stock history.

### B.6 WooCommerce — open questions (must be answered with a real store)

1. Can a **`read`-scope** key create/update/delete webhooks? (Decides whether the merchant must
   grant `read_write` or create webhooks by hand — a direct hit on "fewest steps".)
2. Which statuses the business treats as realised sales (`processing` vs `completed`), and whether
   `date_paid` is reliably set by the store's gateways.
3. Maximum `per_page` for list endpoints, and any host rate limit.
4. Exact signed input for `X-WC-Webhook-Signature` (raw body or re-serialised), and whether
   `secret` is truly mandatory.
5. Whether refunds really surface as `order.updated` (no refund topic exists).
6. Whether the store has a COGS plugin, and if so what its field/endpoint is.
7. Behaviour of `modified_before` on orders (a documentation typo was observed).

---

## Part C — Cross-platform summary

| Capability | Loyverse | WooCommerce | Phase 3 consequence |
|---|---|---|---|
| Historical unit cost at sale time | **Yes** (`line_items[].cost`) | **No** | WooCommerce sales must take cost from IDRAK's own product cost **as at the sale date**, never from today's cost; where no cost exists, show *unavailable*, not zero |
| Current product cost | Yes (`variant.cost`) | No (core) | Loyverse can seed cost for shared SKUs |
| Inventory balance | Yes (`/inventory`) | Yes (`stock_quantity`) | **Both** can report stock → an authoritative source per product/branch must be chosen (rule 6) |
| Inventory movements | No | No | Derived only; never shown as a source feed |
| Suppliers | Yes | No | Supplier view is Loyverse + manual |
| Purchase orders | No | No | Reorder Planner keeps using IDRAK's own data |
| Expenses | No | No | Money Leaks keeps using Excel/manual |
| Batch / expiry | No | No | Unavailable in both — never zero-filled |
| Refund representation | Separate REFUND receipt | Refund object under the order | Both normalise to a `returned` sale |
| Tax treatment | INCLUDED vs ADDED per tax | `prices_include_tax` per order | Must never be mixed silently (rule 12) |
| Signed webhooks | HMAC-SHA1 hex, OAuth-owned only | HMAC-SHA256 base64 | Two verifiers, both over the raw body |
| Webhook disable threshold | 200 retries / 48 h | **5 consecutive failures** | Scheduled webhook health re-assert is mandatory |
| Rate limit | 300 req / 300 s per account | Not documented | Loyverse needs a token-bucket limiter; WooCommerce needs politeness + backoff |
| Matching keys available | `sku`, `barcode` (variants) | `sku`, `global_unique_id` | **SKU + barcode are the only trustworthy cross-platform keys** — never name alone (rule 2) |
