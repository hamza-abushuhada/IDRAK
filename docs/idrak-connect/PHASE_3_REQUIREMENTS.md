# Phase 3 — IDRAK Connect Expansion: Requirements

Status: **approved scope, not yet implemented.** Written 2026-12-20 on branch
`feature/idrak-connect-expansion`, base commit `a22c382`. Documentation only — no code,
schema, environment or production change was made in the session that produced it.

## 1. Vision

Turn IDRAK Connect from a way to import a narrow slice of data into an integrated system that
feeds **every** IDRAK function automatically with whatever commercial data the linked systems
actually expose.

## 2. Supported platforms — exclusive

| Type | Platform | Notes |
|---|---|---|
| POS | **Loyverse** | Only POS offered to clients. |
| Online store | **WooCommerce** | Only online store offered to clients. |

No other platform. **No universal connector** in this phase. The adapter protocol stays generic
(it already is, see `api/app/services/pos/adapter.py`), but no third vendor is exposed.

Required: **several accounts of the same platform inside one organization**, and **Loyverse and
WooCommerce linked together** in the same organization.

## 3. Client experience

Keep: the current design and visual identity, the AR/EN translation system, RTL/LTR, mobile
responsiveness, and **system type chosen before platform**.

Approved copy, verbatim:

**العربية**
- العنوان: اربط أعمالك بإدراك
- الوصف: ربط مرة واحدة، ومزامنة تلقائية لبيانات أعمالك.
- نظام نقاط البيع (POS): اربط نظام محلك بإدراك.
- المتجر الإلكتروني: اربط متجرك الإلكتروني بإدراك.

**English**
- Title: Connect your business to IDRAK
- Description: Connect once and keep your business data in sync automatically.
- Point of Sale (POS): Connect your POS to IDRAK.
- Online Store: Connect your online store to IDRAK.

After the type is chosen:
- POS shows **Loyverse only**.
- Online Store shows **WooCommerce only**.

Removals from the client interface:
- **IDRAK Connect Lab** disappears from the client UI. Internal test tooling and any existing data
  stay (the Lab remains available to operators / staging; see CURRENT_STATE §6).
- **All "Coming soon" cards and unsupported platforms** disappear from the client UI
  (`web/src/components/app/connect/vendors.tsx` currently lists five `status: "soon"` vendors).

Target linking sequence:
1. Choose system type.
2. Choose platform.
3. Authenticate and grant permissions.
4. Automatic discovery of the available data.
5. Choose the historical import range; resolve conflicts where needed.
6. Client approves the link and the import.
7. Initial import in the background.
8. Continuous sync.
9. Connection status and last successful update are shown.

The interface stays simple; technical detail appears only on demand.

## 4. Data-safety rules (binding)

1. The same order moving between WooCommerce and Loyverse is **never counted twice**.
2. **No automatic merging on name similarity alone.**
3. Matching uses external IDs, SKU, barcode and other trustworthy evidence.
4. Unresolvable conflicts go to review, not to a guess.
5. Shared inventory is **never doubled**.
6. When several sources report stock, one **authoritative source** is chosen per product/branch.
7. **Data source and sales channel are separate concepts.**
8. Historical data previously imported from Excel is protected.
9. **Historical unit cost is protected**; cost of past sales is never recomputed from today's cost.
10. Refunds, cancellations, discounts and taxes are handled correctly.
11. Orders that are not financially qualified are not counted as realised sales.
12. Currencies and differing tax treatments are never silently mixed.
13. Missing data is never invented.
14. Unavailable data is never displayed as a real zero.
15. Existing financial formulas and analysis engines are preserved.
16. Excel and CSV remain **complementary** sources.
17. **Nothing is ever modified in the external systems** (read-only at the source).

## 5. Continuous sync requirements

Initial historical import · incremental sync · webhooks where supported · periodic
reconciliation · durable background jobs · checkpoints · idempotency · retry with backoff ·
rate-limit handling · missed-event recovery · partial-failure recovery · connection health ·
data freshness · data coverage · disconnect and reconnect · tenant isolation · encrypted
credentials · audit logs.

Sync must continue **after the browser is closed**.

Client-facing connection states, simplified to four:
- متصل / Connected
- جاري المزامنة / Syncing
- تأخر التحديث / Update delayed
- يتطلب إعادة الاتصال / Needs reconnection

No progress percentages and no update times that are not backed by real data.

## 6. Integration with IDRAK functions

Imported data must feed the **existing** engines without rebuilding them or changing their
formulas: Dashboard, Sales, Products & Stock, Reorder Planner, Bought Together, Price Simulator,
Customers, Suppliers, Operations, Money Leaks, Forecast, Goals & Alerts, Reports, IDRAK AI.

Where an analysis needs data the external platform does not provide, the limitation must be
visible to the user (see TECHNICAL_DESIGN §8 for the coverage surface).

## 7. Out of scope for this phase

Universal connector · any third platform · reopening the finance phases, Data Cleaning, Platform
Simplification or the Reports Centre · changing analysis formulas · writing to external systems ·
new paid external services without written approval.

## 8. Session constraints honoured

No change to `main`, production, Supabase migrations, environment variables, CORS, Docker or
staging. No pull request. No secrets, tokens, credentials or customer data committed.
