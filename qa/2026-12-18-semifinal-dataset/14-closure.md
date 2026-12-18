# 14 · Financial accuracy and historical repair — closed

**2026-12-19 · applied to production and verified · nothing is pending in this file.**

## The result

The repair was executed on the production database by the project owner, from
`repair/local/08-backfill.sql`, after `08a-rehearsal.sql` passed every check and
kept nothing. Reported by the script's own run log and confirmed on the live
dashboard:

| | measured | required |
|---|---|---|
| rows backed up | 3,854 | 3,854 ✅ |
| rows written | 3,854 | 3,854 ✅ |
| net sales | 483,400.550 | 483,400.550 ✅ |
| gross profit before returns | 118,667.158 | 118,667.158 ✅ |
| gross profit net of returns | 117,348.015 | 117,348.015 ✅ |
| **gap vs the independent calculation** | **0.000** | — |
| receipts | 24,000 | 24,000 ✅ |
| returns | 950 | 950 ✅ |
| dashboard margin | 24.3% | 24.28% ✅ |

Three independent routes — the figures computed from the CSVs before any import,
the arithmetic in `combined.py`, and what the platform now serves from PostgreSQL
— agree to the fils. The assertions inside the script would have aborted the
transaction on any disagreement, so the numbers above are not a reading taken
afterwards: they are the condition the write was allowed under.

## What was fixed, end to end

| | defect | fix | state |
|---|---|---|---|
| A1 | the sale discount was never taken off revenue in 9 analytics queries | `c5e189e` | live |
| A2 | a sale line stored the catalogue cost of the day, not its own | `9599ab2` | live, forward |
| A2-repair | 3,854 stored rows still carried the catalogue cost | `08-backfill.sql` | **applied** |
| A3 | the product margin column was the catalogue margin, not the earned one | `ac46e7b` | live |
| Leaks | a missing-stock figure accused merchants of ~1,000,000 JOD/year of theft | `953d6cc` | live |

Merged as [#53](https://github.com/hamza-abushuhada/IDRAK/pull/53) → `2cc701c`,
deployed 2026-12-19, and the repair applied the same day. The A1 and A3 fixes are
read-path and took effect on deployment; A2 governs new imports; the repair closed
the history behind it.

## Emergency rollback

Kept, not deleted:

- **`repair_a2.sale_items_unit_cost_backup`** — 3,854 rows, each with the cost it
  held before the repair and the cost written, stamped with the run id. Own
  schema, RLS on with no policy, revoked from `public`, `anon` and
  `authenticated`.
- **`repair_a2.run_log`** — the run's counts and the three verified figures.
- **`repair/local/09-rollback-backfill.sql`** — restores every recorded value,
  and only where the row still carries exactly the repaired cost, so it cannot
  overwrite anything written later. It keeps the backup.

For emergencies only. Nothing routine should touch either table.

## Still open — registered, not being worked

| | issue | why it is parked |
|---|---|---|
| BUG-02 | the import discards the file's tax column | the tax mode was removed upstream; the fix needs rewriting as a detection warning, not a setting |
| BUG-03 | the e-invoice readiness check passes with no tax stored | follows BUG-02 |
| BUG-UNDO-001 | undoing a customer import silently detaches invoices | needs the follow-up query first |
| BUG-UNDO-002 | no database constraint prevents duplicate invoices | the proposed index must be checked against live data first |
| BUG-UNDO-003 | deleting an upload destroys the only stored copy of the file | the UI never says so |
| — | a POS sale with no cost is stored as zero cost | no POS data to test against |
| — | Vercel auto-deploy from GitHub is disconnected | needs the repository owner; deploys are manual until then |
| — | `repair/05-phase-a-followups.sql` | written, never run |

## Not published

The organization UUID, the pinned scripts, the dashboard captures and every
per-row figure stay out of this repository, which is public. The pinned scripts
live in `repair/local/`, excluded by `.gitignore`.
