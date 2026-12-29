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

## What the measurements showed after building

Old and new code were run in turns on the same computer, because it was slower than on the day of the baseline.

| Item | Before | After | Kept |
|---|---:|---:|---|
| A1, A2. Dashboard, 30 days, first load | 457 ms | 115 ms | yes |
| Dashboard, one year | 3,649 ms | 715 ms | yes |
| Forecast | 1,624 ms | 493 ms | yes |
| Branches | 432 ms | 298 ms | yes |
| Business overview report | 707 ms | 391 ms | yes |
| Profitability report | 445 ms | 279 ms | yes |
| A6. 25 rows of a stored file | 438 to 509 ms | 202 to 239 ms | yes |
| A7. Others' worst wait while a PDF is drawn | 1,415 ms | 87 to 193 ms | yes |
| U1. Others' worst wait, one 100 MB file | 2,274 ms | 235 ms | yes |
| U1. Others' worst wait, ten 2 MB files | 804 ms | 821 ms | no gain there |
| P1. All nine files | 149 s | 104.6 s | yes |
| P3. Others' worst wait while a 21 MB file is cleaned | 10,298 ms | 659 ms | yes. The file itself takes about 7 % longer |
| P4, P5. A file with 5,000 products and codes | 211 s | 5.3 s | yes |
| P6. Others' worst wait while six files queue | 4,163 ms | 71 ms | yes |
| P2. Import step of 5,000 customers | 4.4 s | 1.05 s | yes |

With statistics that never saw the shop, branches (371 to 448 ms) and business overview (647 to 685 ms) got no faster. The dashboard (2,736 to 631 ms) and the forecast (1,604 to 1,080 ms) did.

**Changed after measuring**

| Item | First decision | Now | Why |
|---|---|---|---|
| A3. Cache for branches | Do, if every write is noticed | Not done | Another server could show the old branch for up to 2 s, just after someone edits it. A1 already made the page faster |
| A8. Indexes | One at a time, as a migration | None proposed | `sale_items(product_id)`: no gain for product pages, undo, clearing or deleting, and money leaks goes from 556 to 609 ms up to 1,354 to 1,407 ms. Text search on invoice numbers and names: no gain with today's search, which looks in three tables at once (438 and 471 ms against 405 and 472 ms). Not tried: indexes on `sales(upload_id)` and `sales(employee_id)`, and one on `sale_items(sale_id)` that also holds the line total |
| W1. Preload of Fraunces | Stop it | Kept | No clear gain on `/ar` in two rounds of five runs, and `/en` on a desktop moves while loading (0 to 0.032). Only the unused softness setting went: 118 to 67 KB |
| W5. Home page animation | Trace, then decide | Done | Only a wide screen with motion allowed downloads it. Six scroll positions in two languages show no differing pixel |

## Phase 6: delivery and the server

**Problem.** The API takes over 5 s to start here, much of it loading the PDF and Excel libraries. One heavy page can take all 4 database connections, so everybody else on that server waits.

**Already handled by Vercel.** HTTP/2 and 3, compression, keep-alive, and long caching of scripts and fonts. Region and preflight caching were checked in phase 0.

| Item | Options | The Critic's objections | Answer with evidence | Decision |
|---|---|---|---|---|
| D1. PDF and Excel libraries | (a) load at start, (b) load when a file needs them | The prototype never called its new function, so every export would fail. Some callers read files on the main thread, so the first Excel file would make others wait | Both true. Rewritten, each kind loads only its own library, and every caller now works in a thread. Start 5.4 to 3.3 s, memory 104 to 70 MB. The first CSV or PDF on a server takes 0.3 to 0.8 s longer, and others wait no more than before (122 and 194 ms against 66 and 183) | (b) |
| D2. Leave one connection free | (a) nothing, (b) limit each group of reads, (c) limit each single read, (d) also two per page, (e) a fifth connection that only others may use | (b) misses reports and can block itself for ever when groups are nested | True, so (c): a place is held for one read only, and dashboards, insights and reports all count. Tested with groups inside groups. The sign-in check and pages ready in the cache don't queue. (d) made every dashboard opened alone 40 % slower (240 to 340 ms). (c) with three of four connections made three reports slower when opened alone: branch performance 1.6 times, sales channels 1.55, profitability 1.24. Found in the final check and replaced by (e) | (c) with (e): heavy pages share four, the fifth is for others |
| D3. Open the connection to the API early | (a) one line in the app pages, (b) leave | The best of the delivery ideas, but unproven | Can't be measured on one computer | Not now. Try it on a preview first |
| D4. Longer caching of logos and samples | (a) add, (b) leave | Old files could stay after a change, to save 113 KB that few people load | Agreed | Not done |
| D5. API under the website's address | (a) proxy, (b) leave | Long imports, uploads and the assistant would pass through one more step | Agreed | Not done |

**D2 in numbers** (live is `7319242`, old is the code just before this change)

| Case | Live | Old | New |
|---|---:|---:|---:|
| Others' worst wait, three yearly dashboards | 4,305 ms | 1,002 to 2,064 ms | 37 ms |
| Others' worst wait, a yearly sales report | 1,650 ms | 666 to 1,466 ms | 28 ms |
| Ten pages opened alone, asked in turns with the old code | | 1 | 0.79 to 1.10 |

**The price.** Each server may hold five database connections instead of four. The fifth opens only when somebody needs it and closes after a minute without use. The number of connections the Supabase plan allows must be checked before this goes live.

**Risk.** Low to medium. **Rollback.** Revert the commit of the item. No data is involved.

**Not measured.** Cold starts on Vercel itself. The 2 s saved here come from a Windows computer.

**An error found on the way.** The first timing of "a month's dashboard" asked for an invalid date and only timed the sign-in check. It was thrown away and measured again.

## The final check: live code and new code side by side

This computer changes speed by a factor of two while it is in use, so timings from different minutes can't be compared. For the last check both servers ran at once and were asked in turns, request by request (`tools/pair.py`). That is how the three slower reports above were found.

**Every page**, live version and new version in alternating groups, medians of five Lighthouse runs, simulated slow 4G on phones. The blocking time (TBT) moved both ways from group to group and is not used.

| Page | LCP ms | | Downloaded KB | | Layout shift |
|---|---:|---:|---:|---:|---:|
| `/ar` | 1490 → 1221 | -18% | 881 → 783 | -11% | 0.000 → 0.000 |
| `/en` | 1347 → 1210 | -10% | 835 → 737 | -12% | 0.000 → 0.000 |
| `/ar/login` | 5644 → 5311 | -6% | 825 → 742 | -10% | 0.005 → 0.005 |
| `/ar/pricing` | 1067 → 1072 | +0% | 832 → 734 | -12% | 0.000 → 0.000 |
| `/ar/app` | 1062 → 1060 | +0% | 976 → 711 | -27% | 0.000 → 0.000 |
| `/ar/app/dashboard` | 7300 → 7377 | +1% | 957 → 906 | -5% | 0.078 → 0.014 |
| `/ar/app/sales` | 6431 → 6207 | -3% | 753 → 701 | -7% | 0.013 → 0.013 |
| `/ar/app/products` | 6578 → 6428 | -2% | 764 → 712 | -7% | 0.009 → 0.009 |
| `/ar/health-check` | 1060 → 1068 | +1% | 829 → 731 | -12% | 0.001 → 0.001 |
| `/ar/app/customers` | 6391 → 6499 | +2% | 747 → 695 | -7% | 0.012 → 0.012 |
| `/ar/app/insights` | 6488 → 6490 | +0% | 759 → 708 | -7% | 0.603 → 0.016 |
| `/ar/app/reports` | 6482 → 6346 | -2% | 732 → 680 | -7% | 0.000 → 0.000 |
| `/ar/app/data` | 6684 → 6373 | -5% | 757 → 705 | -7% | 0.000 → 0.000 |
| `/ar/app/suppliers` | 6459 → 6317 | -2% | 730 → 678 | -7% | 0.000 → 0.000 |
| `/ar/app/reorder` | 7110 → 6957 | -2% | 841 → 789 | -6% | 0.000 → 0.000 |
| `/ar/app/settings` | 6360 → 6212 | -2% | 768 → 716 | -7% | 0.000 → 0.000 |
| `/ar` (desktop) | 433 → 389 | -10% | 901 → 855 | -5% | 0.000 → 0.000 |
| `/ar/app/dashboard` (desktop) | 1495 → 1523 | +2% | 1177 → 1082 | -8% | 0.029 → 0.012 |
| `/ar/app/sales` (desktop) | 1304 → 1287 | -1% | 1174 → 865 | -26% | 0.007 → 0.007 |
| `/ar/app/insights` (desktop) | 1319 → 1233 | -7% | 1166 → 858 | -26% | 0.555 → 0.002 |

Pages behind the sign-in download less, but the largest text still appears at about the same moment on a slow phone. It waits for the scripts, then for the sign-in check, then for the data. Shortening that chain is the largest thing left for the web.

**Every read of the API**, first load, asked in turns with the live code. "Same" means a difference inside the noise.

| Endpoint | Before ms | After ms | Change |
|---|---:|---:|---:|
| `/me` | 5 | 4 | same |
| `/org` | 7 | 5 | same |
| `/team` | 5 | 5 | same |
| `/notifications` | 5 | 5 | same |
| `/audit` | 6 | 6 | same |
| `/goals` | 6 | 6 | same |
| `/alerts` | 5 | 5 | same |
| `/compliance` | 143 | 129 | -5% |
| `/insights/dashboard?days=30` | 240 | 128 | -50% |
| `/insights/dashboard?start=2025-12-28&end=2026-12-27` | 1679 | 711 | -58% |
| `/insights/leaks` | 214 | 217 | same |
| `/insights/forecast` | 642 | 479 | -27% |
| `/insights/reorder` | 83 | 83 | same |
| `/insights/customers` | 161 | 157 | same |
| `/ws/sales?limit=25` | 12 | 13 | same |
| `/ws/sales?q=SWF-2024&limit=25` | 173 | 171 | same |
| `/ws/sales?offset=100000&limit=25` | 435 | 442 | same |
| `/ws/products?limit=25` | 134 | 134 | same |
| `/ws/customers?limit=25` | 161 | 160 | same |
| `/ws/suppliers` | 9 | 9 | same |
| `/ws/employees` | 49 | 50 | same |
| `/ws/branches` | 185 | 146 | -23% |
| `/ws/purchases` | 25 | 24 | same |
| `/ws/sales/{id}` | 6 | 7 | same |
| `/ws/products/{id}` | 105 | 97 | same |
| `/ws/customers/{id}` | 159 | 161 | same |
| `/ws/suppliers/{id}` | 7 | 8 | same |
| `/data/uploads/{id}` | 112 | 108 | same |
| `/data/runs/{id}` | 11 | 11 | same |
| `/data/runs/{id}/grid` | 202 | 110 | -45% |
| `/data/runs/{id}/grid?offset=500` | 194 | 108 | -44% |
| `/data/uploads` | 6 | 6 | same |
| `/data/rules` | 5 | 5 | same |
| `/integrations/connections` | 5 | 5 | same |
| `/whatsapp/orders` | 9 | 7 | same |
| `/assistant/sessions` | 4 | 4 | same |
| `/reports/catalog` | 6 | 5 | same |
| `/reports/view/business_overview` | 414 | 328 | -9% |
| `/reports/view/sales_performance` | 245 | 187 | -23% |
| `/reports/view/profitability` | 252 | 175 | -29% |
| `/reports/view/inventory` | 195 | 195 | same |
| `/reports/view/customers` | 472 | 471 | same |
| `/reports/view/branch_performance` | 64 | 63 | same |
| `/reports/view/employee_performance` | 59 | 60 | same |
| `/reports/view/suppliers` | 14 | 15 | same |
| `/reports/view/money_leaks` | 227 | 233 | same |
| `/reports/view/sales_channels` | 105 | 112 | same |
| `/reports/export/sales_performance.pdf` | 1906 | 1729 | -8% |
| `/reports/export/sales_performance.xlsx` | 507 | 470 | -7% |
| `/reports/export/inventory.csv` | 227 | 222 | same |

**Import, last run.** All nine files: live code 103.0 s, new code 77.3 s, in the same half hour. The data is identical to the fingerprint of every table. Importing everything a second time adds no sale, line, customer or product.

**Answers.** 225 stored answers of the live code, compared field by field: 0 different.

**Tests.** 1,758 run, 11 skipped, 0 failed. `tsc`, `eslint`, 51 interface tests and `next build` pass.
