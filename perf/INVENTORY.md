# Idrak inventory (Phase 0)

Taken from `origin/main` at `7319242`. No code was changed for this file.

## 1. Stack

| Part | What runs |
|---|---|
| Web | Next.js 16.4.6 (App Router), React 19.3.1, react-query, zustand, Tailwind 4, ECharts 6, GSAP, supabase-js. Vercel project `idrak-web`, built from `web/`. |
| API | FastAPI 0.115.6, asyncpg 0.30, pydantic 2, openpyxl, rapidfuzz, fpdf2. One Python function, entry `api/index.py`. Vercel project `idrak-api`, built from the repository root. |
| Database | Supabase Postgres. The API connects through the pooler with asyncpg. `deploy/deploy.py` uses the transaction pooler (port 6543), where asyncpg's statement cache is off. Pool: 1 to 4 connections on Vercel, 5 locally, `command_timeout` 60 s. |
| Sign-in | Supabase Auth in the browser. The API checks the token and reads the membership from the database on every request, on purpose. |
| Storage | Supabase Storage, for profile photos only. Import files and WhatsApp files are kept in Postgres. |
| Cache | In-process only (`db.cached`), keyed on the shop and a data version. Each server instance has its own copy. No Redis or CDN caching of API answers. |
| Deploys | Started by hand. Merging does not deploy. |

`vercel.json` in the repository root asks for region `sin1`. The project's own setting already allows 300 s per request with fluid compute on, and the live response headers show the function running in `sin1`.

## 2. Pages

"Heavy libraries" are those reachable from the page's imports, including ones loaded later on demand. The bundle numbers are in `BASELINE.md`.
Every `/app` page also calls `/me`, `/notifications?limit=1` (every 60 s), `/integrations/catch-up` (4 s after opening, then every 3 minutes) and, when a cashier folder is linked, `/integrations/folder/...` every minute.
`/app/assistant` and `/app/settings/compliance` still have a page file, but `next.config.ts` redirects them.

| Page | Rendered | Heavy libraries | API calls reachable from it |
|---|---|---|---|
| `/(auth)/forgot-password` | in the browser | supabase-js | none |
| `/(auth)/login` | in the browser | supabase-js | none |
| `/(auth)/reset-password` | in the browser | supabase-js | none |
| `/(auth)/signup` | in the browser | supabase-js | none |
| `/(marketing)/about` | static, server | none | none |
| `/(marketing)/blog/[slug]` | static, server | none | none |
| `/(marketing)/blog` | static, server | none | none |
| `/(marketing)/changelog` | static, server | none | none |
| `/(marketing)/contact` | static, server | supabase-js | `/public/contact` `/public/waitlist` |
| `/(marketing)/health-check` | static, server | supabase-js | `/public/health-check` |
| `/(marketing)/links` | static, server | none | none |
| `/(marketing)` | static, server | gsap | none |
| `/(marketing)/pricing` | static, server | none | none |
| `/(marketing)/privacy` | static, server | none | none |
| `/(marketing)/solutions/[slug]` | static, server | none | none |
| `/(marketing)/solutions` | static, server | none | none |
| `/(marketing)/terms` | static, server | none | none |
| `/(marketing)/waitlist` | static, server | supabase-js | `/public/contact` `/public/waitlist` |
| `/admin` | in the browser | echarts, supabase-js | `/admin/overview` |
| `/app/assistant` | in the browser | supabase-js, react-markdown, echarts | `/assistant/chat` `/assistant/sessions/…` |
| `/app/customers/[id]` | in the browser | echarts, supabase-js | `/ws/customers/…` `/ws/sales` |
| `/app/customers` | in the browser | supabase-js | `/insights/customers` `/ws/customers` |
| `/app/dashboard` | in the browser | supabase-js, echarts | `/goals` `/insights/dashboard` `/org` |
| `/app/data/batches/[id]` | in the browser | supabase-js | `/data/batches/…` |
| `/app/data` | in the browser | supabase-js | `/data/batches` `/data/batches/…` `/data/batches/…/finalize` `/data/fields` `/data/rules` `/data/rules/…` `/data/runs/…` `/data/uploads` `/data/uploads/…` `/integrations` `/integrations/conflicts/summary` `/integrations/connections` `/integrations/connections/…` `/integrations/connections/…/remove` `/integrations/connections/…/stores` `/integrations/connections/…/sync` `/integrations/connections/…/test` `/integrations/connections…` `/integrations/lab/authorize` `/integrations/lab/pair` `/integrations/lab/pairing-intents` `/integrations/loyverse/authorize` `/integrations/providers…` `/integrations/status` `/integrations/store-api` `/integrations/store-api/…` `/integrations/store-api/…/key` `/integrations/store-key/connect` `/integrations/store-key/test` `/integrations/woocommerce/begin` `/org` `/whatsapp` `/whatsapp/connection` `/whatsapp/connection/check` `/whatsapp/connection/name` |
| `/app/data/runs/[id]` | in the browser | supabase-js | `/data/batches/…` `/data/runs/…` `/data/runs/…/apply` `/data/runs/…/decide` `/data/runs/…/edit` `/data/runs/…/grid` `/data/runs/…/skipped.csv` `/data/runs/…/undo` |
| `/app/data/uploads/[id]` | in the browser | supabase-js | `/data/batches/…` `/data/uploads/…` `/data/uploads/…/clean` `/data/uploads/…/mapping` |
| `/app/insights` | in the browser | supabase-js, echarts | `/insights/dashboard` `/insights/forecast` `/insights/leaks` `/org` `/org/branches/…/merge` `/ws/branches` `/ws/employees` |
| `/app/integrations/callback` | in the browser | supabase-js | `/integrations/connections/…/test` `/integrations/lab/pair` |
| `/app/integrations/loyverse/callback` | in the browser | supabase-js | `/integrations/loyverse/connect` |
| `/app/integrations/review` | in the browser | supabase-js | `/integrations/conflicts` `/integrations/conflicts/…` `/integrations/conflicts/…/product` `/integrations/connections/…/stores` `/integrations/inventory-authority` `/org` `/ws/products` |
| `/app/integrations/woocommerce/callback` | in the browser | supabase-js | `/integrations/woocommerce/connect` |
| `/app/notifications` | in the browser | supabase-js | `/alerts` `/alerts/run` `/alerts/…` `/notifications` `/notifications/read` `/notifications/…/send` `/whatsapp/connection` |
| `/app` | in the browser | supabase-js, react-markdown, echarts | `/assistant/chat` `/assistant/sessions` `/assistant/sessions/…` |
| `/app/products/[id]` | in the browser | echarts, supabase-js | `/org` `/ws/products` `/ws/products/…` |
| `/app/products` | in the browser | supabase-js | `/ws/products` |
| `/app/reorder` | in the browser | supabase-js | `/insights/leaks` `/insights/reorder` `/insights/reorder/send` `/org` |
| `/app/reports` | in the browser | supabase-js, echarts | `/org` `/reports/catalog` `/reports/digest` `/reports/export/….…` `/reports/share/…` `/reports/view/…` |
| `/app/sales` | in the browser | supabase-js | `/insights` `/notifications` `/org` `/reports` `/whatsapp` `/whatsapp/connection` `/whatsapp/connection/check` `/whatsapp/connection/name` `/whatsapp/orders` `/whatsapp/orders/paste` `/whatsapp/orders/…` `/whatsapp/orders/…/files/…` `/whatsapp/orders/…/read` `/whatsapp/orders/…/reply` `/whatsapp/orders/…/sale` `/whatsapp/orders/…/status` `/ws/` `/ws/customers` `/ws/sales` `/ws/sales/…` |
| `/app/settings/audit` | in the browser | supabase-js | `/audit` |
| `/app/settings/billing` | in the browser | supabase-js | `/org` |
| `/app/settings/compliance` | in the browser | supabase-js | `/compliance` `/org` |
| `/app/settings` | in the browser | supabase-js | `/data/clear-all` `/data/uploads` `/insights` `/insights/dashboard` `/org` `/org/branches` `/org/branches/…` `/org/branches/…/merge` `/ws` `/ws/branches` `/ws/sales` |
| `/app/settings/team` | in the browser | supabase-js | `/org` `/team` `/team/invite` `/team/invites/…` `/team/…` |
| `/app/suppliers/[id]` | in the browser | echarts, supabase-js | `/ws/products` `/ws/purchases` `/ws/suppliers/…` |
| `/app/suppliers` | in the browser | supabase-js | `/ws/suppliers` |
| `/dev/reports-preview` | in the browser | supabase-js, echarts | `/org` `/reports/export/….…` |
| `/invite/[token]` | in the browser | supabase-js | `/invitations/…` `/invitations/…/accept` |
| `/onboarding` | in the browser | supabase-js | `/data` `/me/invitations` `/me/join-demo` `/orgs` |

## 3. API endpoints (157)

"Permission" is the one the endpoint asks for. Any endpoint that needs a member also reads `memberships`, `organizations` and `profiles`; those three are left out of the last column.
The tables were found by reading the code three calls deep, so treat the list as a guide. The report endpoints pick their queries at run time: they read `sales`, `sale_items`, `products`, `inventory_levels`, `inventory_batches`, `purchases`, `customers` and `employees`, depending on the report.


### `api/app/main.py`

| Method | Path | Line | Permission | Tables |
|---|---|---|---|---|
| GET | `/health` | 167 | none | - |

### `api/app/routers/admin.py`

| Method | Path | Line | Permission | Tables |
|---|---|---|---|---|
| GET | `/admin/overview` | 10 | super_admin | ai_usage, branches, contact_messages, health_checks, sales, uploads, waitlist |

### `api/app/routers/assistant.py`

| Method | Path | Line | Permission | Tables |
|---|---|---|---|---|
| POST | `/assistant/chat` | 35 | member of the shop | ai_budget_day, ai_usage, branches, categories, chat_messages, chat_sessions, customers, employees, goals, inventory_batches, inventory_levels, products, purchase_items, purchases, sale_items, sales, suppliers |
| GET | `/assistant/sessions` | 91 | member of the shop | chat_messages, chat_sessions |
| GET | `/assistant/sessions/{sid}` | 102 | member of the shop | chat_messages, chat_sessions |
| DELETE | `/assistant/sessions/{sid}` | 108 | member of the shop | chat_sessions |

### `api/app/routers/data.py`

| Method | Path | Line | Permission | Tables |
|---|---|---|---|---|
| GET | `/data/fields` | 26 | none (static list) | - |
| POST | `/data/uploads` | 31 | upload_data | cleaning_rules, cleaning_runs, mapping_fingerprints, upload_data, uploads |
| POST | `/data/transfers/{transfer_id}/parts/{seq}` | 43 | upload_data | upload_parts |
| POST | `/data/transfers/{transfer_id}/finish` | 64 | upload_data | cleaning_rules, cleaning_runs, import_batches, mapping_fingerprints, upload_data, upload_parts, uploads |
| POST | `/data/batches` | 92 | upload_data | cleaning_runs, import_batches, uploads |
| POST | `/data/batches/{batch_id}/finalize` | 101 | clean_data | cleaning_runs, import_batches, upload_data, uploads |
| GET | `/data/batches/{batch_id}` | 116 | view_finance | cleaning_runs, import_batches, uploads |
| GET | `/data/uploads` | 127 | view_finance | cleaning_runs, upload_data, uploads |
| GET | `/data/uploads/{upload_id}` | 141 | view_finance | cleaning_runs, upload_data, uploads |
| PUT | `/data/uploads/{upload_id}/mapping` | 152 | upload_data | cleaning_rules, import_batches, mapping_votes, upload_data, uploads |
| POST | `/data/uploads/{upload_id}/clean` | 197 | clean_data | branches, cleaning_changes, cleaning_rules, cleaning_runs, employees, mapping_fingerprints, product_aliases, products, upload_data, uploads |
| GET | `/data/runs/{run_id}` | 247 | view_finance | cleaning_changes, cleaning_runs, uploads |
| GET | `/data/runs/{run_id}/grid` | 270 | view_finance | cleaning_changes, cleaning_runs, upload_data, uploads |
| POST | `/data/runs/{run_id}/decide` | 317 | clean_data | cleaning_changes |
| POST | `/data/runs/{run_id}/edit` | 344 | clean_data | branches, cleaning_changes, cleaning_rules, cleaning_runs, employees, product_aliases, products, upload_data, uploads |
| POST | `/data/runs/{run_id}/apply` | 349 | clean_data | branches, cleaning_changes, cleaning_rules, cleaning_runs, employees, goals, inventory_batches, inventory_levels, notifications, purchases, sales, upload_data, uploads |
| POST | `/data/runs/{run_id}/undo` | 354 | clean_data | alert_rules, branches, categories, cleaning_runs, customers, employees, goals, inventory_batches, inventory_levels, pos_inventory_authority, pos_inventory_observed, product_aliases, products, purchase_items, purchases, sale_items, sales, suppliers, uploads |
| POST | `/data/clear-all` | 359 | upload_data | branches, categories, customers, employees, goals, import_batches, notifications, products, report_shares, sales, uploads, whatsapp_orders |
| DELETE | `/data/uploads/{upload_id}` | 364 | upload_data | alert_rules, branches, categories, cleaning_runs, customers, employees, goals, import_batches, inventory_batches, inventory_levels, mapping_fingerprints, pos_inventory_authority, pos_inventory_observed, products, purchase_items, purchases, sale_items, sales, suppliers, uploads |
| DELETE | `/data/batches/{batch_id}` | 369 | upload_data | cleaning_runs, customers, import_batches, mapping_fingerprints, products, purchase_items, purchases, sale_items, sales, suppliers, uploads |
| GET | `/data/runs/{run_id}/skipped.csv` | 374 | view_finance | cleaning_runs, uploads |
| GET | `/data/rules` | 413 | view_finance | cleaning_rules |
| DELETE | `/data/rules/{rule_id}` | 423 | clean_data | cleaning_rules |

### `api/app/routers/folder.py`

| Method | Path | Line | Permission | Tables |
|---|---|---|---|---|
| POST | `/integrations/folder` | 62 | manage_integrations | branches, pos_connections |
| GET | `/integrations/folder/{connection_id}` | 75 | send_invoices | cleaning_runs, folder_files, pos_connections, uploads |
| POST | `/integrations/folder/{connection_id}/check` | 80 | send_invoices | folder_files, pos_connections, uploads |
| POST | `/integrations/folder/{connection_id}/files` | 86 | send_invoices | branches, customers, folder_files, pos_connections, pos_entity_map, pos_source_records, pos_sync_errors, products, sale_items, sales |
| POST | `/integrations/folder/{connection_id}/retry` | 101 | send_invoices | folder_files, pos_connections, uploads |
| POST | `/integrations/folder/{connection_id}/all` | 107 | manage_integrations | folder_files, pos_connections, uploads |
| POST | `/integrations/folder/{connection_id}/imports` | 113 | clean_data | cleaning_changes, cleaning_runs, folder_files, pos_connections, uploads |
| POST | `/integrations/folder/{connection_id}/imports/{upload_id}` | 122 | clean_data | branches, cleaning_changes, cleaning_rules, cleaning_runs, employees, folder_files, goals, inventory_batches, inventory_levels, mapping_fingerprints, notifications, pos_connections, product_aliases, products, purchases, sales, upload_data, uploads |

### `api/app/routers/insights.py`

| Method | Path | Line | Permission | Tables |
|---|---|---|---|---|
| GET | `/insights/dashboard` | 22 | view_dashboard | branches, categories, goals, pos_connections, products, sale_items, sales |
| GET | `/insights/leaks` | 29 | view_finance | branches, categories, employees, inventory_batches, inventory_levels, pos_connections, products, purchase_items, purchases, sale_items, sales, suppliers |
| GET | `/insights/forecast` | 38 | view_finance | categories, pos_connections, products, sale_items, sales |
| GET | `/insights/reorder` | 49 | view_finance | branches, inventory_levels, pos_connections, products, purchase_items, purchases, sale_items, sales, suppliers |
| POST | `/insights/reorder/send` | 69 | send_supplier_email | branches, products, purchase_items, purchases, suppliers |
| GET | `/insights/customers` | 136 | view_dashboard | customers, pos_connections, sales |
| GET | `/compliance` | 142 | view_finance | branches, sales |
| GET | `/goals` | 147 | view_finance | branches, goals, pos_connections, sales |
| POST | `/goals` | 169 | manage_alerts | branches, goals |
| GET | `/alerts` | 181 | view_finance | alert_rules, inventory_batches, inventory_levels, pos_connections, products, sale_items, sales |
| POST | `/alerts` | 197 | manage_alerts | alert_rules, whatsapp_connections |
| PATCH | `/alerts/{aid}` | 214 | manage_alerts | alert_rules |
| DELETE | `/alerts/{aid}` | 220 | manage_alerts | alert_rules |
| POST | `/alerts/run` | 226 | manage_alerts | alert_rules, auth.users, inventory_batches, inventory_levels, notifications, pos_connections, products, sale_items, sales |

### `api/app/routers/integrations.py`

| Method | Path | Line | Permission | Tables |
|---|---|---|---|---|
| POST | `/integrations/lab/pairing-intents` | 33 | manage_integrations | pos_connections |
| POST | `/integrations/lab/authorize` | 43 | manage_integrations | pos_connections |
| POST | `/integrations/loyverse/authorize` | 64 | manage_integrations | - |
| POST | `/integrations/loyverse/connect` | 69 | manage_integrations | branches, employees, inventory_batches, inventory_levels, pos_connections, pos_jobs, pos_oauth_credentials, pos_sync_jobs, pos_webhook_deliveries, purchases, sales |
| POST | `/integrations/woocommerce/begin` | 90 | manage_integrations | pos_wc_credentials, pos_wc_intents |
| POST | `/integrations/woocommerce/callback` | 96 | one-time intent | pos_wc_credentials, pos_wc_intents |
| POST | `/integrations/woocommerce/connect` | 112 | manage_integrations | branches, pos_connections, pos_jobs, pos_source_records, pos_sync_jobs, pos_wc_credentials, pos_wc_intents, pos_webhook_deliveries, sales |
| POST | `/integrations/woocommerce/webhook/{conn_id}` | 126 | signature | pos_connections, pos_jobs, pos_wc_credentials, pos_webhook_deliveries |
| POST | `/integrations/loyverse/webhook` | 140 | signature | pos_connections, pos_jobs, pos_oauth_credentials, pos_webhook_deliveries |
| POST | `/integrations/lab/notify` | 154 | signature | pos_connections, pos_lab_bindings, pos_sync_jobs |
| POST | `/integrations/lab/pair` | 168 | manage_integrations | pos_connections, pos_lab_bindings |
| GET | `/integrations/status` | 259 | view_dashboard | pos_scheduler_heartbeat |
| PATCH | `/integrations/connections/{conn_id}` | 272 | manage_integrations | pos_connections, pos_jobs, pos_oauth_credentials, pos_providers, pos_scheduler_heartbeat, pos_sync_errors, pos_sync_jobs, sales |
| GET | `/integrations/providers` | 297 | view_dashboard | pos_providers |
| GET | `/integrations/connections` | 326 | view_dashboard | pos_connections, pos_jobs, pos_oauth_credentials, pos_providers, pos_scheduler_heartbeat, pos_sync_errors |
| POST | `/integrations/connections` | 384 | manage_integrations | inventory_levels, pos_conflicts, pos_connections, pos_jobs, pos_oauth_credentials, pos_providers, pos_scheduler_heartbeat, pos_source_records, pos_sync_errors, pos_sync_jobs, sales |
| GET | `/integrations/connections/{conn_id}` | 436 | view_dashboard | pos_connections, pos_jobs, pos_oauth_credentials, pos_providers, pos_scheduler_heartbeat, pos_sync_errors, pos_sync_jobs, sales |
| POST | `/integrations/connections/{conn_id}/sync` | 444 | manage_integrations | pos_connections, pos_jobs, pos_oauth_credentials, pos_providers, pos_scheduler_heartbeat, pos_sync_errors, pos_sync_jobs, pos_webhook_deliveries, sales |
| GET | `/integrations/conflicts` | 484 | view_dashboard | pos_conflicts, pos_connections, pos_sync_errors, products |
| GET | `/integrations/conflicts/summary` | 492 | view_dashboard | pos_conflicts, pos_connections, pos_sync_errors |
| POST | `/integrations/conflicts/{conflict_id}` | 501 | manage_integrations | pos_conflicts, pos_connections, pos_sync_errors |
| POST | `/integrations/conflicts/{conflict_id}/product` | 526 | manage_integrations | pos_conflicts, pos_connections, pos_entity_map, pos_jobs, pos_sync_errors, pos_sync_jobs, pos_webhook_deliveries, products |
| GET | `/integrations/connections/{conn_id}/stores` | 542 | view_dashboard | branches, pos_conflicts, pos_connections |
| POST | `/integrations/connections/{conn_id}/stores` | 571 | manage_integrations | branches, pos_conflicts, pos_connections, pos_jobs, pos_sync_jobs, pos_webhook_deliveries |
| GET | `/integrations/inventory-authority` | 621 | view_dashboard | branches, pos_connections, pos_inventory_authority, pos_inventory_observed |
| POST | `/integrations/inventory-authority` | 634 | manage_integrations | branches, pos_connections, pos_inventory_authority |
| DELETE | `/integrations/connections/{conn_id}` | 663 | manage_integrations | pos_connections, pos_jobs, pos_oauth_credentials, pos_store_key_credentials, pos_wc_credentials, store_api_keys |
| POST | `/integrations/connections/{conn_id}/remove` | 696 | manage_integrations | pos_connections, pos_jobs, pos_oauth_credentials, pos_store_key_credentials, pos_wc_credentials, sales, store_api_keys |
| POST | `/integrations/store-key/test` | 716 | manage_integrations | pos_connections, pos_lab_bindings, pos_store_key_credentials |
| POST | `/integrations/store-key/connect` | 724 | manage_integrations | inventory_levels, pos_conflicts, pos_connections, pos_jobs, pos_lab_bindings, pos_oauth_credentials, pos_providers, pos_scheduler_heartbeat, pos_source_records, pos_store_key_credentials, pos_sync_errors, pos_sync_jobs, sales |
| POST | `/integrations/store/notify` | 738 | signature | pos_connections, pos_notify_nonces, pos_store_key_credentials, pos_sync_jobs |
| GET | `/integrations/cron/connect-sync` | 752 | cron secret | alert_rules, auth.users, customers, inventory_batches, inventory_levels, notifications, pos_connections, pos_jobs, pos_reconcile_runs, pos_scheduler_heartbeat, products, sale_items, sales, whatsapp_connections, whatsapp_files, whatsapp_messages, whatsapp_order_items, whatsapp_orders |
| GET | `/integrations/cron/connect-maintenance` | 781 | cron secret | pos_connections, pos_jobs, pos_reconcile_runs, pos_webhook_deliveries |
| GET | `/integrations/cron/store-catch-up` | 793 | cron secret | pos_connections, pos_sync_jobs |
| POST | `/integrations/catch-up` | 802 | view_dashboard | pos_connections, pos_jobs, pos_sync_jobs, pos_webhook_deliveries |
| POST | `/integrations/connections/{conn_id}/test` | 810 | manage_integrations | pos_connections, pos_scheduler_heartbeat |
| POST | `/integrations/webhooks/{provider_code}/{conn_id}` | 821 | signature | pos_conflicts, pos_connections, pos_jobs, pos_source_records, pos_sync_errors, pos_sync_jobs, pos_wc_credentials, pos_webhook_deliveries, sales |

### `api/app/routers/me.py`

| Method | Path | Line | Permission | Tables |
|---|---|---|---|---|
| GET | `/me` | 20 | signed in | branches, memberships, organizations, profiles |
| PATCH | `/me` | 34 | signed in | profiles |
| POST | `/me/avatar` | 40 | signed in | profiles |
| DELETE | `/me/avatar` | 56 | signed in | profiles |
| POST | `/orgs` | 80 | signed in | branches, memberships, organizations, profiles |
| POST | `/me/join-demo` | 98 | signed in | memberships, organizations, profiles |
| GET | `/org` | 107 | member of the shop | ai_usage, branches, memberships, organizations, profiles, sales, uploads |
| PATCH | `/org` | 131 | manage_org | memberships, organizations, profiles |
| POST | `/org/branches` | 142 | manage_org | branches, memberships, organizations, profiles |
| PATCH | `/org/branches/{branch_id}` | 149 | manage_org | branches, cleaning_rules, memberships, organizations, profiles |
| POST | `/org/branches/{branch_id}/merge` | 187 | manage_org | alert_rules, branches, cleaning_rules, employees, goals, inventory_batches, inventory_levels, memberships, organizations, pos_connections, pos_inventory_authority, profiles, purchases, sales |
| DELETE | `/org/branches/{branch_id}` | 227 | manage_org | branches, employees, goals, inventory_batches, inventory_levels, memberships, organizations, profiles, purchases, sales |
| GET | `/team` | 273 | view_finance | auth.users, invitations, memberships, organizations, profiles |
| POST | `/team/invite` | 288 | manage_team | auth.users, invitations, memberships, organizations, profiles |
| GET | `/me/invitations` | 319 | signed in | invitations, memberships, organizations, profiles |
| GET | `/invitations/{token}` | 331 | link token | invitations |
| POST | `/invitations/{token}/accept` | 340 | signed in | auth.users, invitations |
| PATCH | `/team/{membership_id}` | 368 | manage_team | auth.users, invitations, memberships, organizations, profiles |
| DELETE | `/team/{membership_id}` | 388 | manage_team | auth.users, invitations, memberships, organizations, profiles |
| DELETE | `/team/invites/{invite_id}` | 412 | manage_team | invitations, memberships, organizations, profiles |
| GET | `/notifications` | 421 | member of the shop | notifications |
| POST | `/notifications/read` | 432 | member of the shop | notifications |
| POST | `/notifications/{nid}/send` | 446 | view_finance | notifications |
| GET | `/audit` | 466 | view_audit | audit_log, auth.users |

### `api/app/routers/public.py`

| Method | Path | Line | Permission | Tables |
|---|---|---|---|---|
| POST | `/public/waitlist` | 25 | none (public form) | waitlist |
| POST | `/public/contact` | 48 | none (public form) | contact_messages |
| POST | `/public/health-check` | 63 | none (public form) | health_checks |

### `api/app/routers/reports.py`

| Method | Path | Line | Permission | Tables |
|---|---|---|---|---|
| POST | `/reports/digest` | 38 | view_finance | branches, categories, employees, goals, inventory_batches, inventory_levels, pos_connections, products, purchase_items, purchases, sale_items, sales, suppliers |
| GET | `/reports/catalog` | 89 | view_finance | branches, sales |
| GET | `/reports/view/{report_id}` | 102 | view_finance | branches, sales |
| GET | `/reports/export/{report_id}.{fmt}` | 119 | view_finance | branches |
| POST | `/reports/share/{report_id}` | 205 | view_finance | audit_log, branches, report_shares |
| GET | `/public/report/{token}` | 250 | link token (7 days) | auth.users, branches, report_shares |

### `api/app/routers/store_api.py`

| Method | Path | Line | Permission | Tables |
|---|---|---|---|---|
| POST | `/integrations/store-api` | 27 | manage_integrations | branches, pos_connections, store_api_keys |
| GET | `/integrations/store-api/{connection_id}` | 40 | manage_integrations | pos_connections, store_api_keys |
| POST | `/integrations/store-api/{connection_id}/key` | 49 | manage_integrations | pos_connections, store_api_keys |
| GET | `/v1/ping` | 97 | store key | pos_connections, pos_sync_jobs, store_api_keys |
| POST | `/v1/orders` | 102 | store key | customers, pos_connections, pos_entity_map, pos_source_records, pos_sync_errors, pos_sync_jobs, products, sale_items, sales, store_api_keys |
| POST | `/v1/products` | 107 | store key | pos_connections, pos_entity_map, pos_sync_errors, pos_sync_jobs, products, store_api_keys |

### `api/app/routers/whatsapp.py`

| Method | Path | Line | Permission | Tables |
|---|---|---|---|---|
| GET | `/whatsapp/connection` | 51 | view_finance | whatsapp_connections |
| POST | `/whatsapp/connection` | 64 | manage_integrations | whatsapp_connections |
| POST | `/whatsapp/connection/check` | 74 | manage_integrations | whatsapp_connections |
| GET | `/whatsapp/connection/name` | 85 | manage_integrations | whatsapp_connections |
| POST | `/whatsapp/connection/name` | 100 | manage_integrations | whatsapp_connections |
| DELETE | `/whatsapp/connection` | 113 | manage_integrations | whatsapp_connections |
| GET | `/whatsapp/webhook/{conn_id}` | 122 | verify token | whatsapp_connections |
| POST | `/whatsapp/webhook/{conn_id}` | 132 | signature | customers, notifications, products, whatsapp_connections, whatsapp_files, whatsapp_messages, whatsapp_order_items, whatsapp_orders |
| GET | `/whatsapp/orders` | 181 | manage_orders | customers, whatsapp_connections, whatsapp_messages, whatsapp_order_items, whatsapp_orders |
| GET | `/whatsapp/orders/{order_id}` | 229 | manage_orders | customers, products, whatsapp_connections, whatsapp_files, whatsapp_messages, whatsapp_order_items, whatsapp_orders |
| GET | `/whatsapp/orders/{order_id}/files/{message_id}` | 234 | manage_orders | whatsapp_files |
| POST | `/whatsapp/orders/paste` | 264 | manage_orders | ai_budget_day, customers, notifications, products, whatsapp_connections, whatsapp_files, whatsapp_messages, whatsapp_order_items, whatsapp_orders |
| PATCH | `/whatsapp/orders/{order_id}` | 302 | manage_orders | customers, products, whatsapp_connections, whatsapp_files, whatsapp_messages, whatsapp_order_items, whatsapp_orders |
| POST | `/whatsapp/orders/{order_id}/status` | 320 | manage_orders | customers, products, whatsapp_connections, whatsapp_files, whatsapp_messages, whatsapp_order_items, whatsapp_orders |
| DELETE | `/whatsapp/orders/{order_id}` | 334 | delete_orders | notifications, whatsapp_orders |
| POST | `/whatsapp/orders/{order_id}/read` | 342 | manage_orders | ai_budget_day, customers, notifications, products, whatsapp_connections, whatsapp_files, whatsapp_messages, whatsapp_order_items, whatsapp_orders |
| POST | `/whatsapp/orders/{order_id}/reply` | 358 | manage_orders | customers, products, whatsapp_connections, whatsapp_files, whatsapp_messages, whatsapp_order_items, whatsapp_orders |
| POST | `/whatsapp/orders/{order_id}/sale` | 386 | manage_orders | branches, customers, products, sale_items, sales, whatsapp_connections, whatsapp_files, whatsapp_messages, whatsapp_order_items, whatsapp_orders |

### `api/app/routers/workspace.py`

| Method | Path | Line | Permission | Tables |
|---|---|---|---|---|
| GET | `/ws/sales` | 17 | view_sales | branches, customers, employees, pos_connections, sale_items, sales |
| GET | `/ws/sales/{sale_id}` | 54 | view_sales | branches, customers, employees, pos_connections, pos_sale_payments, products, sale_items, sales |
| GET | `/ws/products` | 127 | view_sales | categories, inventory_batches, inventory_levels, pos_connections, products, sale_items, sales, suppliers |
| GET | `/ws/products/{pid}` | 151 | view_sales | branches, categories, inventory_batches, inventory_levels, pos_connections, product_aliases, products, sale_items, sales, suppliers |
| PATCH | `/ws/products/{pid}` | 186 | manage_inventory | products |
| GET | `/ws/customers` | 197 | view_sales | customers, pos_connections, sales |
| GET | `/ws/customers/{cid}` | 210 | view_sales | customers, pos_connections, products, sale_items, sales |
| GET | `/ws/suppliers` | 240 | view_finance | products, purchases, suppliers |
| GET | `/ws/suppliers/{sid}` | 250 | view_finance | products, purchase_items, purchases, suppliers |
| GET | `/ws/employees` | 266 | view_finance | branches, employees, sale_items, sales |
| GET | `/ws/branches` | 271 | view_finance | branches, employees, inventory_levels, pos_connections, products, sale_items, sales |
| GET | `/ws/purchases` | 304 | view_finance | branches, purchase_items, purchases, suppliers |

## 4. Upload flows

| Flow | Arrives at | Limit | In memory? | Kept in |
|---|---|---|---|---|
| Import file from the data page | browser gzips it, cuts it into 3.5 MB parts and sends them one after another to `/data/transfers/{id}/parts/{n}`, then `/finish` | 200 MB per file in the browser; 64 parts of 4 MB in the API; 150,000 rows | each part fully; at `/finish` the whole file is joined, unpacked and parsed in memory | parts in `upload_parts`; the parsed rows as one JSON value in `upload_data` |
| Small import file, direct | `/data/uploads` | 4 MB | yes | same as above, without the parts |
| Cashier folder, small files | base64 in JSON to `/integrations/folder/{id}/files`, up to 4 files a request | 3 MB a request | yes | rows only; `folder_files` remembers the name and state |
| Cashier folder, big files | the transfer flow above, then `/integrations/folder/{id}/imports` | 200 MB | as the transfer flow | as the transfer flow |
| Profile photo | `/me/avatar` | 2 MB; JPG, PNG, WebP | yes | Supabase Storage, bucket `avatars` |
| Assistant attachments | base64 in JSON to `/assistant/chat` | 4 files, 3 MB together | yes | not kept, sent to the AI provider |
| Pasted order files | base64 in JSON to `/whatsapp/orders/paste` | 4 files, 3 MB together | yes | `whatsapp_files` |
| WhatsApp message files | the API downloads them from Meta | set in `services/whatsapp.py` | yes | `whatsapp_files` |
| Free health check | `/public/health-check` | 2 MB in the API (the browser form allows 5 MB), first 1,000 rows | yes | nothing but the score |
| Store API | JSON to `/v1/orders` and `/v1/products` | 2 MB | yes | sales and products |

## 5. File processing

Everything runs inside the web request. There is no worker or queue for files.

| Step | Request | Where the time goes |
|---|---|---|
| Read | `/data/transfers/{id}/finish` or `/data/uploads` | join, unpack, parse CSV or XLSX, hash the rows, guess the columns (columns that stay unclear are sent to the AI), store all rows as one JSON value |
| Map columns | `PUT /data/uploads/{id}/mapping` | re-reads the rows for the preview; for a batch, rebuilds the batch report |
| Clean | `POST /data/uploads/{id}/clean` | loads all rows, runs the cleaning engine, saves the result and one row per change |
| Review | `GET /data/runs/{id}/grid`, `/decide`, `/edit` | expands the JSON rows for each page; an edit loads all rows and the catalogue, then checks its one row twice |
| Import | `POST /data/runs/{id}/apply` | loads rows and changes, applies and scores them, opens a transaction and takes the shop's lock, builds the records while holding it, writes with COPY |
| Undo | `POST /data/runs/{id}/undo`, `DELETE /data/uploads/{id}`, `DELETE /data/batches/{id}` | deletes what the file added and puts back the saved stock and prices |
| Folder import | `POST /integrations/folder/{id}/imports/{upload_id}` | one of the steps above per call, repeated by the browser until it is done |
| Report files | `GET /reports/export/{id}.{pdf,xlsx,csv}`, `/public/report/{token}`, `/reports/share/{id}` | builds the report, then draws the file |

Cleaning and parsing are plain Python in `async` endpoints, so while one file is processed the same instance answers nothing else.

## 6. Background work

| Work | Started by | What it does |
|---|---|---|
| `/integrations/cron/connect-sync` | Vercel schedule and a GitHub workflow, every 15 minutes | queues and runs sales syncs, reads waiting WhatsApp orders, sends reminders and alerts |
| `/integrations/cron/connect-maintenance` | both, 02:20 | reconcile runs, webhook health, clears old webhook records |
| `/integrations/cron/store-catch-up` | both, 03:15 | catches up linked online stores |
| `pos_jobs` queue | the cron routes, webhooks, `/integrations/catch-up`, manual sync | leased jobs in Postgres, 3 workers, retried with a delay |
| FastAPI background tasks | connecting a system, webhooks, WhatsApp messages | run in the same instance after the answer is sent |
| Local sync loop | only when not on Vercel | timed sync while the server runs |
| Browser timers | the app itself | unread notifications, dashboard and sales every 60 s; connections and WhatsApp orders every 15 s while open; folder state every 10 s on its card; catch-up every 3 minutes; folder check every minute |

## 7. Webhooks received

Loyverse, WooCommerce (own route and the general `/integrations/webhooks/...` route), WhatsApp Cloud API, the Idrak test shop and linked online stores. All are checked by signature before anything is saved.

## 8. Third-party calls

| Service | Used for | From |
|---|---|---|
| Google Gemini | assistant, reading WhatsApp orders, unclear column names | `services/ai.py`, one shared client, 60 s timeout |
| Resend | all email | `services/email.py`, new client per email |
| Supabase Auth and Storage | sign-in (browser), profile photos (API) | `web/src/lib/supabase.ts`, `services/avatars.py` |
| Meta Graph API | WhatsApp messages and files | `services/whatsapp.py`, new client per call |
| Loyverse, WooCommerce, linked stores | reading sales and products | `services/pos/*` |
