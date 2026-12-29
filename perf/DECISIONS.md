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

## Phase 1: what to fix first

**Problem.** The baseline shows five large costs: importing and cleaning big files, the first load of long periods, exports, fonts and scripts on phones, and one person's heavy work freezing everybody else on the same server.

**Options.** (a) Work through the phases in order. (b) Start with the largest measured cost. (c) Start with what the most people wait for.

**The Critic's objections**

| Objection | Answer |
|---|---|
| Moving only the cleaning engine to a worker thread leaves the import's own 7.8 s of processor time freezing the server | Accepted. The import is included. |
| One dashboard asks 10 questions at once and the pool has 4 connections, so it blocks everybody | Accepted. Others' waiting time during a dashboard is now measured too. |
| Every PDF is drawn twice, only to learn how many pages it has | Checked, true. Added. |
| The rewritten queries may only look equal because the invented shop has no awkward rows | Accepted. The awkward cases (lines without a product, returns, voids, connected registers) get their own test. |
| A deep page of the sales list is slow but nobody clicks "next" 4,000 times | Accepted. Dropped. |
| Sending file parts in parallel can't be judged on one computer | Accepted. Dropped. |
| One Lighthouse run per page is not enough | Accepted. Medians of five for every page that changes. |

**Decision.** (b) and (c) together: work that freezes everybody first, then what each person waits for. Each change is its own commit.

**The safety net built before any change.** `tools/answers.py` stores 225 answers of the unchanged API and compares every field. Two runs of the unchanged code give no difference. `tools/totals.py` does the same for the data an import writes. A second copy of the database has statistics that never saw the shop, because that is where queries hung before.

**Expected gain.** See each phase. **Risk.** None yet. **Rollback.** Not needed.

## Phase 2: web

| Proposal | The Critic's objection | Decision | Expected gain | Risk |
|---|---|---|---|---|
| W4. Keep the sign-in library (56 KB) out of public pages | The cause is one import: `Providers.tsx` takes `ApiError` from `lib/api`. Keep one `ApiError` class or the retry rule breaks. Leave login and invite pages alone | Do: move the error class and the public call to their own file | 56 KB less on every public page | Low |
| W1. Fonts | Don't drop the `opsz` axis: browsers use it by themselves. The preload switch is per font, not per language. Figures use Plex Mono, so test it alone. Charts don't redraw when a font arrives late | Do in steps, each with screenshots: first stop preloading Fraunces | 120 KB less before the first text in Arabic | Low to medium |
| W2. Charts library (212 KB) | Colours are imported from the same file, so it would stay in the bundle. Start loading at once, not after the data, or charts appear later | Do: colours to their own file, load beside the data request, same height | 212 KB less before the page can be used | Medium |
| W3. Markdown (52 KB) | Load when the person starts writing or opens a chat | Do | 52 KB less on the assistant page | Low |
| W7. Jump of the page on the analysis screen (0.555) | The stated cause is wrong: that tab is not loaded late | Find the source first | No jump | Low |
| W5. Home page animation | Trace first. It is pinned to the scroll position, so late loading can make the page jump | Trace, then decide | Unknown | Medium |
| W6. Import settings | No evidence. Next.js already does it for the icons | Don't | | |

**Rollback.** Revert the commit of the item. No data is involved.
