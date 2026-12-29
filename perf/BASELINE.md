# Baseline

Measured on 29 December 2026 on code `7319242`, before any product change.
Everything ran on one Windows computer with a local PostgreSQL 17, so **compare ratios, not absolute times**: the live server is slower and has a network between it and the database.
The API was pinned to one processor core, with the pool of 4 connections and the switched-off statement cache it has on Vercel.
The shop is invented: 3 years, 125,573 receipts, 251,338 lines, 5,000 customers, 105 products.
"First" means with an empty cache, "repeat" with a warm one. Repeats: 3 first and 8 to 10 repeat reads, so p95 and p99 are the slowest of those.

## Tests before any change

| Check | Result |
|---|---|
| API tests, with the real-database ones | 1,722 run, 11 skipped, 0 failed |
| `tsc`, `eslint`, `connect-ui.test.mjs`, `next build` | pass (22 old lint warnings, 51 of 51 interface tests, build 56 s) |

## Pages, mobile (Lighthouse 13.9, simulated slow 4G and 4 times slower processor)

One run each. INP needs a real person tapping, so it can't be measured here: TBT is the laboratory stand-in.

| Page | Score | FCP ms | LCP ms | TBT ms | CLS | TTFB ms | Requests | JS KB | CSS KB | Fonts KB | All KB | Blocking | Main thread ms |
|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| `/ar` | 79 | 1628 | 1628 | 868 | 0.000 | 12 | 47 | 354 | 22 | 434 | 881 | 2 | 3986 |
| `/en` | 81 | 1484 | 1484 | 751 | 0.000 | 12 | 45 | 354 | 22 | 390 | 835 | 2 | 3870 |
| `/ar/login` | 73 | 1072 | 6398 | 245 | 0.005 | 10 | 46 | 354 | 22 | 416 | 825 | 2 | 1545 |
| `/ar/pricing` | 95 | 1069 | 1069 | 254 | 0.000 | 8 | 44 | 350 | 22 | 416 | 832 | 2 | 1977 |
| `/ar/health-check` | 92 | 1072 | 1072 | 334 | 0.001 | 9 | 43 | 354 | 22 | 416 | 829 | 2 | 2163 |
| `/ar/app/dashboard` | 50 | 1074 | 7622 | 1163 | 0.078 | 7 | 42 | 500 | 22 | 416 | 957 | 2 | 3321 |
| `/ar/app` | 87 | 1074 | 1074 | 494 | 0.000 | 82 | 38 | 546 | 22 | 401 | 976 | 2 | 1883 |
| `/ar/app/sales` | 63 | 1070 | 6556 | 550 | 0.000 | 103 | 44 | 287 | 22 | 416 | 753 | 2 | 1941 |
| `/ar/app/products` | 62 | 1072 | 6613 | 592 | 0.009 | 14 | 41 | 283 | 22 | 416 | 764 | 2 | 2118 |

| Page | Score | FCP ms | LCP ms | TBT ms | CLS | TTFB ms | Requests | JS KB | CSS KB | Fonts KB | All KB | Blocking | Main thread ms |
|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| `/ar/app/customers` | 68 | 1074 | 6564 | 388 | 0.010 | 5 | 42 | 282 | 22 | 416 | 746 | 2 | 1742 |
| `/ar/app/insights` | 62 | 1066 | 6798 | 595 | 0.000 | 6 | 44 | 299 | 22 | 416 | 759 | 2 | 2476 |
| `/ar/app/reports` | 64 | 1073 | 6552 | 519 | 0.000 | 7 | 40 | 283 | 22 | 416 | 732 | 2 | 1794 |
| `/ar/app/data` | 65 | 1068 | 6923 | 469 | 0.000 | 12 | 55 | 289 | 22 | 416 | 757 | 2 | 1985 |
| `/ar/app/suppliers` | 67 | 1076 | 6475 | 431 | 0.000 | 10 | 40 | 281 | 22 | 416 | 730 | 2 | 2046 |
| `/ar/app/reorder` | 59 | 1067 | 7137 | 699 | 0.000 | 6 | 51 | 289 | 22 | 416 | 841 | 2 | 2918 |
| `/ar/app/settings` | 68 | 1071 | 6330 | 387 | 0.000 | 11 | 51 | 305 | 22 | 416 | 768 | 2 | 2012 |

## Pages, desktop

| Page | Score | FCP ms | LCP ms | TBT ms | CLS | TTFB ms | Requests | JS KB | CSS KB | Fonts KB | All KB | Blocking | Main thread ms |
|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| `/ar` | 84 | 429 | 429 | 353 | 0.000 | 11 | 54 | 360 | 22 | 434 | 900 | 2 | 1663 |
| `/ar/app/dashboard` | 95 | 302 | 1514 | 69 | 0.029 | 5 | 92 | 658 | 22 | 416 | 1177 | 2 | 785 |
| `/ar/app/sales` | 97 | 304 | 1294 | 5 | 0.007 | 14 | 83 | 658 | 22 | 416 | 1174 | 2 | 620 |
| `/ar/app/insights` | 70 | 309 | 1868 | 9 | 0.555 | 6 | 81 | 658 | 22 | 416 | 1164 | 2 | 582 |

## Bundle

| Chunk (compressed) | KB | Loaded by |
|---|---:|---|
| ECharts | 212 | `/app`, dashboard, detail pages |
| React and Next | 70 | every page |
| supabase-js | 56 | every page, public ones too |
| Markdown (remark, micromark) | 52 | `/app` |
| GSAP with ScrollTrigger | 49 | home page |
| core-js polyfills | 38 | old browsers only |

Fonts: 11 files are preloaded on every page in both languages, 416 KB. The largest (120 KB) is Fraunces, which Arabic pages don't use for text.

## API reads

| Read | First p50 ms | First max | Repeat p50 | Repeat p95 | Repeat p99 | KB |
|---|---:|---:|---:|---:|---:|---:|
| `/me` | 10 | 18 | 6 | 8 | 8 | 0.4 |
| `/org` | 24 | 91 | 11 | 24 | 24 | 1.2 |
| `/team` | 8 | 14 | 8 | 9 | 9 | 0.2 |
| `/notifications?limit=1` | 9 | 16 | 6 | 9 | 9 | 0.3 |
| `/notifications` | 7 | 7 | 6 | 7 | 7 | 2.9 |
| `/audit` | 7 | 19 | 7 | 12 | 12 | 10.8 |
| `/goals` | 10 | 28 | 7 | 9 | 9 | 0.0 |
| `/alerts` | 7 | 11 | 5 | 9 | 9 | 0.0 |
| `/compliance` | 159 | 187 | 4 | 5 | 5 | 1.1 |
| `/insights/dashboard?days=30` | 524 | 558 | 6 | 10 | 10 | 9.9 |
| `/insights/dashboard?start=2026-11-01&end=2026-11-30` | 532 | 628 | 7 | 10 | 10 | 10.0 |
| `/insights/dashboard?start=2025-12-28&end=2026-12-27` | 3783 | 3907 | 10 | 58 | 58 | 36.7 |
| `/insights/leaks` | 519 | 522 | 8 | 12 | 12 | 10.6 |
| `/insights/forecast` | 1746 | 1882 | 10 | 13 | 13 | 27.8 |
| `/insights/reorder` | 192 | 194 | 12 | 14 | 14 | 94.4 |
| `/insights/customers` | 322 | 335 | 4 | 5 | 5 | 0.7 |
| `/ws/sales?limit=25` | 21 | 27 | 19 | 33 | 33 | 9.8 |
| `/ws/sales?start=2026-11-01&end=2026-11-30&limit=25` | 25 | 31 | 21 | 28 | 28 | 9.9 |
| `/ws/sales?q=SWF-2024&limit=25` | 399 | 416 | 399 | 482 | 482 | 9.6 |
| `/ws/sales?offset=100000&limit=25` | 1074 | 1090 | 1079 | 1330 | 1330 | 9.6 |
| `/ws/sales/{sale}` | 16 | 23 | 9 | 11 | 11 | 1.2 |
| `/ws/products?limit=25` | 373 | 400 | 6 | 9 | 9 | 18.0 |
| `/ws/products/{product}` | 231 | 269 | 142 | 163 | 163 | 18.2 |
| `/ws/customers?limit=25` | 359 | 480 | 6 | 24 | 24 | 9.4 |
| `/ws/customers?q=%D8%A7%D8%AD%D9%85%D8%AF&limit=25` | 424 | 428 | 7 | 8 | 8 | 0.6 |
| `/ws/customers/{customer}` | 351 | 386 | 14 | 17 | 17 | 1.4 |
| `/ws/suppliers` | 15 | 16 | 14 | 16 | 16 | 3.7 |
| `/ws/suppliers/{supplier}` | 23 | 29 | 12 | 21 | 21 | 2.1 |
| `/ws/employees` | 140 | 145 | 5 | 10 | 10 | 5.9 |
| `/ws/branches` | 437 | 478 | 490 | 537 | 537 | 6.3 |
| `/ws/purchases` | 55 | 70 | 44 | 71 | 71 | 8.1 |
| `/data/uploads` | 14 | 23 | 8 | 11 | 11 | 3.7 |
| `/data/uploads/{upload}` | 231 | 261 | 250 | 299 | 299 | 14.1 |
| `/data/rules` | 6 | 13 | 6 | 6 | 6 | 8.5 |
| `/integrations/connections` | 7 | 23 | 7 | 8 | 8 | 2.2 |
| `/integrations/status` | 4 | 4 | 5 | 7 | 7 | 0.1 |
| `/integrations/conflicts/summary` | 9 | 12 | 5 | 7 | 7 | 0.0 |
| `/whatsapp/orders` | 19 | 21 | 10 | 23 | 23 | 0.1 |
| `/assistant/sessions` | 5 | 9 | 4 | 6 | 6 | 0.0 |
| `/reports/catalog` | 7 | 8 | 6 | 6 | 6 | 4.6 |
| `/reports/view/business_overview` | 696 | 735 | 339 | 373 | 373 | 15.8 |
| `/reports/view/sales_performance` | 350 | 581 | 264 | 378 | 378 | 38.0 |
| `/reports/view/profitability` | 232 | 325 | 245 | 440 | 440 | 31.2 |
| `/reports/view/inventory` | 367 | 387 | 382 | 421 | 421 | 33.5 |
| `/reports/view/customers` | 1044 | 1077 | 1081 | 1232 | 1232 | 21.9 |
| `/reports/view/branch_performance` | 158 | 170 | 155 | 172 | 172 | 6.8 |
| `/reports/view/employee_performance` | 164 | 197 | 166 | 204 | 204 | 11.0 |
| `/reports/view/suppliers` | 29 | 40 | 24 | 26 | 26 | 7.5 |
| `/reports/view/money_leaks` | 547 | 553 | 11 | 14 | 14 | 21.5 |
| `/reports/view/sales_channels` | 217 | 236 | 198 | 210 | 210 | 5.5 |
| `/reports/export/sales_performance.pdf` | 2737 | 2907 | 2658 | 2894 | 2894 | 55.0 |
| `/reports/export/sales_performance.xlsx` | 1118 | 1138 | 1066 | 1140 | 1140 | 16.8 |
| `/reports/export/inventory.csv` | 364 | 365 | 352 | 396 | 396 | 34.8 |
| `/data/runs/{run}` | 15 | 24 | 14 | 16 | 16 | 49.6 |
| `/data/runs/{run}/grid` | 379 | 434 | 421 | 439 | 439 | 95.2 |
| `/data/runs/{run}/grid?offset=50000` | 393 | 399 | 426 | 485 | 485 | 97.2 |

Eight readers at once, warm: 290 answers per second, p50 24 ms, p95 48 ms, p99 58 ms.

### Slowest queries

| ms | Where | Query |
|---:|---|---|
| 2,859 | dashboard, one year | sales by category |
| 2,312 | dashboard, one year | top products |
| 1,860 | forecast | quantity per day |
| 1,484 | dashboard, one year | figures of the period |
| 1,313 | sales list, page 4,000 | one page of receipts |
| 1,203 | customers report | customers with their orders |

## Uploads

The browser's own steps: gzip, 3.5 MB parts, finish. "Others wait" is how long `/me` takes for somebody else in the meantime.

| File | Sent | Parts s | Finish s | Memory MB before, highest | Others wait, worst |
|---|---:|---:|---:|---|---:|
| 1 MB | 0.1 MB | 0.13 | 0.51 | 109, 122 | 223 ms |
| 10 MB | 1.5 MB | 0.08 | 2.27 | 119, 223 | 597 ms |
| 96 MB, 140,000 rows | 34.8 MB | 1.30 | 15.88 | 144, 857 | 2,508 ms |
| ten of 2 MB at once | 2.9 MB | 0.21 | 3.35 each | 197, 355 | 1,183 ms |

The whole file is held in memory. Requests may take 300 s on Vercel, one database command 60 s. The limit is 200 MB or 150,000 rows. A full 200 MB file was not tried: 96 MB already needs 857 MB.

## Processing

One file after another into an empty shop. "Frozen" is the longest time the server could answer nobody.

| File | MB | Send and read s | Clean s | Frozen s | Import s | Queries in the import | Total s |
|---|---:|---:|---:|---:|---:|---:|---:|
| products and stock | 0.1 | 0.27 | 0.26 | 0.1 | 1.64 | 1,933 | 2.16 |
| supplier prices | 0.0 | 0.07 | 0.10 | 0.1 | 0.13 | | 0.30 |
| purchases | 1.7 | 0.49 | 1.05 | 0.9 | 1.17 | 31 | 2.71 |
| customers, Excel | 0.2 | 0.83 | 1.38 | 0.6 | 4.59 | 5,031 | 6.80 |
| sales 2024 | 13.0 | 2.95 | 7.33 | 6.6 | 21.65 | 42 | 31.93 |
| sales 2025 | 17.2 | 3.98 | 9.46 | 8.6 | 28.41 | 46 | 41.85 |
| sales 2026, 11 months | 21.1 | 4.95 | 11.73 | 10.8 | 36.30 | 47 | 52.98 |
| December with mistakes | 2.1 | 0.70 | 2.71 | 1.4 | 4.43 | 48 | 7.84 |
| fixed rows | 0.0 | 0.07 | 0.10 | | 0.23 | | 0.39 |

Highest memory 479 MB. All nine files: 149 s.

Where the 36.3 s of the largest import go: 12.3 s writing sales, lines and customers; **16.7 s writing every sale and line a second time to add its attributes** (size, colour); 7.8 s processor time.

Cleaning is processor time only. For 98,287 rows it reads a number 982,870 times.

| Action | Time s |
|---|---:|
| clean the 2024 file again | 7.28 |
| import it a second time (adds nothing) | 2.27 |
| edit one cell of that file | 0.46 |
| undo the first 2024 import | 2.77 |
| clear all data | 9.33 |

## The figures an import must end with

115,434 sales, 10,139 returns, net 3,764,767.225 JD, 5,000 customers, 105 products, 10 suppliers, 16 cashiers, 5 branches, 1,236 purchases worth 1,637,554.294 JD. All correct on the baseline. `tools/totals.py` also prints a fingerprint of every table and of every line with its receipt, product, customer, branch and cashier.

## Not measured here

- Vercel's processor, cold starts and memory limit, and Supabase's disk: only the live system can show them, and load tests there are not allowed.
- INP and real phones.
- AI answers, WhatsApp and connected stores: they need outside services.
- Ten large files at once: this computer has 2 GB of free memory.
