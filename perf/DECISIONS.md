# Decisions

One debate per phase with "The Critic", a separate reviewer whose only job is to attack the plan.
Every decision lists: problem, options, objections, decision, reason, expected gain, risk, rollback.

## Phase 0: what to measure

**Problem.** Twelve suspected slow spots came from reading the code. None had a number.

**Options.** (a) Fix the suspects straight away. (b) Measure only the suspects. (c) Measure every page, endpoint and import step, then choose.

**The Critic's objections, and what checking them showed**

| Objection | Checked | Result |
|---|---|---|
| The cleaning engine compares every product name with every other one when the file has a barcode or SKU column (`cleaning/engine.py`) | read the loop | True, and missing from my list. Now the first thing to measure. |
| `sale_items` has no index that starts with `product_id`, and `sales` has none on `employee_id` | listed every index in the migrations | True. Some queries also leave out `org_id`, which an existing index needs. |
| A waiting import holds a database connection for up to about 45 s, and the pool has 4 | read `imports/apply.py` | True. Added to the list. |
| The bench would not see COPY time, waiting for a connection, or the pooler's switched-off statement cache | read asyncpg's logger | True. The tools now record all three. |
| Row counts alone would miss a line linked to the wrong product | read my own check | True. The check now compares each line by invoice, product, customer, branch and cashier. |
| Running awaits in parallel is not worth much when the database is close | response headers: a request with one query takes as long as one with none | Accepted. Only where a measurement shows a gain. |
| `sales_customer_idx` is not redundant | the other index is partial and starts with `org_id` | Accepted. Only `cleaning_changes_run_idx` stays on the list. |
| Six mistakes in the inventory (undo, edit, import order, timers, limits) | read each place | True. Corrected. |

**Already settled by a look at the live response headers**

- The API runs in Singapore, next to the database region named in the deploy script. `bom1` in the logs is only the entry point. No region change is needed.
- Vercel already compresses the API's answers with Brotli. Compressing in the API would only add work.

**Decision.** (c). Measure everything, on a local copy, with the corrected tools. Report ratios between before and after, because this computer is faster than the live server.

**Reason.** Two of the twelve suspects were already wrong, and one of the largest problems was not on the list.

**Expected gain.** None by itself. **Risk.** None, no product code changed. **Rollback.** Not needed.

**Cannot be measured locally:** the live server's own speed, cold starts on Vercel, the real network between a shop and the server, and Supabase's disk.
