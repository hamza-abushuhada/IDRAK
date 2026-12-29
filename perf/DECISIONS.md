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

### Round 2, on the points that were still open

| Point | Evidence shown | Final decision |
|---|---|---|
| Writing sale attributes (phase 5) | Same file, three rounds: a middle table then insert 5.45, 5.43, 3.81 s; inside COPY 2.97, 2.86, 3.83 s; today 9.88 s. Same data each time | Inside COPY. The JSON setting it needs is its own commit |
| Today's update after COPY can hang | When the statistics say "empty table" the plan compares 98,287 lines with 147,355 rows one by one. Seen running past 170 s | Raises its priority: a first large import can fail |
| Window instead of a lookup per line (phase 3) | Joining products after the window is slow with stale statistics (4.4 s against 1.6); grouping first is fast (0.4 s) | Do, group before joining. The forecast of a single product keeps today's query |
| One pass for the dashboard's money figures | Default 30 days: 380 to 140 ms. One year: 3,886 to 1,874 ms | Do. The Critic withdrew its objection |
| Drawing each PDF once | The library's own page-count placeholder would shift the Arabic line | Rejected. Keep two passes, in a thread. One-page reports need only one pass |
| Reading 25 rows out of a huge stored file | Unpacking the stored value probably costs the most | Try. Drop it if there is no gain |

## Phase 3: reading (API and database)

**Problem.** The first load of a long period is slow: dashboard for one year 3,783 ms, forecast 1,746 ms, customers report 1,044 ms, branches 437 to 490 ms on every open.

| Item | Options | The Critic's objections | Decision and reason | Expected gain | Risk | Rollback |
|---|---|---|---|---|---|---|
| A1. Each sale line looks up its receipt's total one by one | (a) keep, (b) window over the receipt, (c) store the total | A filter on the lines at that level changes the total. Joining products there is slow with stale statistics | (b), over all lines of a receipt, grouped before products are joined. Reads of one product or one customer keep today's query. (c) needs a migration | Categories 3,032 to 1,408 ms, forecast query 2,195 to 929 ms (prototype) | Medium: every money figure passes here | Revert the commit |
| A2. The dashboard reads the same lines three times for money and twice for products | (a) run together (today), (b) one pass each | Voids belong to the headline only. Counts must stay whole numbers. Lists must keep their order | (b) for both | 30 days 380 to 140 ms, one year 3,886 to 1,874 ms (prototype) | Medium | Revert the commit |
| A3. Branches are worked out on every open | (a) keep, (b) the existing cache | Every write must be noticed by the cache on all servers | (b), once every write path is shown to be noticed | About 450 ms to a few ms on repeat opens | Low | Revert the commit |
| A5. Text search index | (a) add, (b) leave | Needs a migration and slows writes | Not done. Listed for approval | Not measured | Medium | Not applicable |
| A6. Reading 25 rows out of a stored file | (a) keep, (b) cut in the database | Unpacking may cost the most | Try, drop without a gain | Unknown | Low | Revert the commit |
| A7. A PDF blocks everyone while it is drawn | (a) keep, (b) draw in a thread | Sharing fonts between threads is unsafe | (b), fonts loaded for each PDF. A one-page report is drawn once | Others stop waiting | Low | Revert the commit |
| A8. Indexes | (a) all, (b) one at a time with numbers | Each one slows importing | (b), as a migration that waits for approval | To be measured | Low | The migration's own rollback |

## Phase 4: uploads

**Problem.** A 96 MB file takes 17.2 s, memory goes from 144 to 857 MB, and other people wait up to 2.5 s.

| Item | Options | The Critic's objections | Decision and reason | Risk | Rollback |
|---|---|---|---|---|---|
| U1. Reading and checking the file blocks everyone | (a) keep, (b) work in a thread, one large file at a time | Several large files together could fill the memory | (b) with the limit | Low | Revert the commit |
| U2. Read the file in pieces | (a) now, (b) later | Changes how bad files are reported | Later, only if U1 leaves memory a problem | High | Not applicable |
| U3. Send the file in resumable pieces | (a) build, (b) leave | Large files already go straight to storage with a signed link and show progress | Not done, no evidence it is needed | High | Not applicable |

## Phase 5: processing files

**Problem.** The nine files take 149 s to import. For the 2026 file: cleaning 11.7 s, of which 10.8 s freezes the server, and importing 36.3 s, of which 16.7 s is one kind of update.

| Item | Options | The Critic's objections | Decision and reason | Risk | Rollback |
|---|---|---|---|---|---|
| P1. Sale attributes are written, then updated | (a) keep, (b) middle table, (c) inside COPY | COPY refuses JSON with today's setting. The setting is shared by the whole API | (c), in two commits: the setting, then the import | Medium | Revert either commit |
| P3. Cleaning and matching freeze the server | (a) a queue service, (b) worker threads | (a) is new infrastructure. Threads share memory, so large files need a limit | (b) with the limit | Medium | Revert the commit |
| P4. Reading numbers in cells is slow | (a) keep, (b) a short way for plain text numbers | Odd inputs must give the same answer | (b), compared with the old function on many inputs | Low | Revert the commit |
| P5. Every product name is compared with every other | (a) keep, (b) group equal names first | Names with several barcodes must stay in their groups | (b), tested with 5,000 names | Medium | Revert the commit |
| P2. Customers are written one by one | (a) keep, (b) in bulk, customers only | The same customer twice in one file. Today's date must come from the database | (b), products left alone | Medium | Revert the commit |
| P6. A waiting import holds a database connection | (a) keep, (b) let go between tries | The file may have been imported meanwhile | (b), checked again on each try, same messages | Medium | Revert the commit |

**Order.** P1, P3, U1, then A1. After those, measure again before the rest.
