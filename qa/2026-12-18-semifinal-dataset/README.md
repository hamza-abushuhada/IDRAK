# QA run — semifinal × IDRAK_Full_Synthetic_Dataset_2026

**Date:** 2026-12-18 · **Org:** semifinal · **Site:** https://idrak.online
**Scope:** resumed from `03_sales_part_01.csv`; files 01 and 02 were already imported and were
not re-imported.

## Reports

| File | Contents |
|---|---|
| `01-import-results.md` | Per-file import log, detected types, mappings, warnings, imported vs expected counts |
| `02-financial-accuracy.md` | Independent `Decimal` computation vs IDRAK, every discrepancy in JOD |
| `03-page-by-page-results.md` | All 19 pages + detail views, plus honest coverage statement |
| `04-bugs-and-issues.md` | 15 findings with severity, reproduction steps and evidence |
| `05-product-recommendations.md` | What to protect, what to fix, duplicate features |
| `06-executive-summary-ar.md` | Arabic summary for the project owner |
| `07-root-cause-analysis.md` | Code-level root cause of the profit gap, the lost tax and the leak |

## Artifacts

- `compute_expected.py` — the independent baseline script (stdlib `csv` + `Decimal`, no IDRAK code)
- `independent_totals.json` — its full output: totals, per-branch, per-cashier, per-month,
  per-product, per-customer breakdowns
- `rca.py` — reproduces IDRAK's profit arithmetic exactly (predicts 118,199.786 / 116,909.559)
- `leak.py` — reproduces the Money Leaks shrinkage figure exactly (997,079 across four branches)
- `evidence/` — screenshots of each import stage and each bug, plus two text captures

Re-run the baseline with:

    python -I compute_expected.py <dataset_dir> independent_totals.json

## Headline

All 10 remaining files imported with **zero rows lost** and every count matching the independent
figure exactly. **Revenue is correct to the fil** (net sales JD 483,401 vs 483,400.550).
**Profit is not** (JD 116,910 vs 117,347.890), **tax was dropped entirely** (JD 27,430.489), and
**Money Leaks reports JD 1,001,944/year of "missing stock" against a business with JD 483,401 of
lifetime sales**.

## Changes made to semifinal

Imports of files 03–12 only, plus two test scenarios created through the UI:
- one Goal: إربد - الحي الشرقي, December 2026, target JD 7,500
- one Alert rule: "QA test - items at or below reorder", in-app notification only

No code, env var, API key, migration or deployment was touched. No other organization was
accessed. No email, WhatsApp message or payment was sent.

## Diagnosis and fixes (added after the QA run)

| File | What it holds |
|---|---|
| `07-root-cause-analysis.md` | The profit gap proved to the fil: two opposing defects, A1 (+1,710.740) and A2 (−2,178.112). Plus the tax and Money Leaks diagnoses |
| `08-a1-fix-report.md` | A1 fix — the discount taken off revenue exactly once, across three storage conventions. Branch `fix/a1-discount-net-revenue` |
| `09-a2-fix-report.md` | A2 fix — a sale line records the cost on its own row. Branch `fix/a2-historical-unit-cost`. A1+A2 land on the truth with 0.000 residual |
| `10-historical-repair-plan.md` | **Plan only, nothing executed.** How to close A1 and A2 for data already stored |
| `11-phase-a-assessment.md` | **Phase A complete** — ran read-only against production 18 Dec 2026. A2's damage is confined to `semifinal`; every finding classified; BUG-UNDO-001..003 registered |
| `repair/` | Read-only assessment, reconciliation and validation SQL, plus the rollback script. **Start with `00-phase-a-one-query.sql`** |

Scripts for independent re-verification: `compute_expected.py`, `rca.py`, `leak.py`, `alloc.py`,
`beforeafter.py`, `combined.py`.

## 2026-12-18 — the branch was rebuilt on `origin/main`

The fixes were first written on a branch cut from `5aac24e`. `origin/main` had
moved 24 commits ahead, so `fix/financial-accuracy` was re-founded on it and the
fixes re-applied. The original commits remain on `fix/a2-historical-unit-cost`;
the hashes in reports 08 and 09 are that branch's, and the current ones are in
the status table in `04-bugs-and-issues.md`.

Three things changed in the re-application, each because main had moved:

- **A1 now covers nine queries, not eight.** Main's domain-adaptive import engine
  added `attribute_breakdown` (`services/insights.py`), written with gross
  `line_total` minus cost — the same defect, in new code. The guard test in
  `test_sales_money.py` fails without it.
- **The tax fix was dropped.** Main removed the tax setting it depended on. See
  the BUG-02 note in `04-bugs-and-issues.md`.
- **Two test harnesses were made robust.** They drove `apply_run` with a
  positional list of database rows; main dropped a lookup from its preamble and
  switched product creation to a bulk copy, so both now dispatch on the
  statement and read either writer.

`06-explain-fixed-queries.sql` was run against production on the first branch,
and the rewritten SQL is unchanged here. The rewritten `attribute_breakdown` is
newer than that run and is covered only by the pglast grammar check.
