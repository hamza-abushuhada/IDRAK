# Reports Centre — samples and screenshots

Everything in this folder is **invented**. Not one figure, name, product or
branch here comes from a real business. The shop is "Al Nashama Market / سوق
النشامى", a fictional Amman minimarket defined in
`api/app/services/reports/samples.py`, and the files were produced by the
shipped code reading it.

## `samples/` — 60 files

Ten reports × two languages × three formats, written by:

```
cd api
python tools/report_preview.py ../qa/reports-center/samples
```

That command needs no database. It runs the real filter resolution, the real
builders and the real PDF, workbook and CSV renderers, so these files are the
actual output format a merchant would download — only the numbers are fiction.

What to look at:

* **PDF** — `*-ar.pdf` for Arabic shaping and right-to-left layout: joined
  letters, columns reversed, dates and page numbers still reading left to
  right inside Arabic text, tables repeating their headings across pages.
* **XLSX** — figures are real numbers with number formats, not text. One
  summary sheet plus one sheet per detail table; the Arabic workbooks open
  right-to-left with Arabic sheet names.
* **CSV** — UTF-8 with a byte-order mark so Excel opens Arabic correctly, and
  any value that begins `=`, `+`, `-`, `@` or a control character is prefixed
  with an apostrophe so a product name cannot execute as a formula.

The same files are rebuilt and attached to every CI run of the
`reports center` workflow, so they never go stale against the code.

## `screenshots/` — the centre and a report, both languages

Taken from a local Next.js dev server against
`api/tools/report_preview_server.py`, through
`/[locale]/dev/reports-preview` — a development-only page that renders the
same components the signed-in centre uses.

| file | what it shows |
| --- | --- |
| `01-centre-en.jpg` | the catalogue: ten cards, no figures loaded |
| `02-business-overview-en-top.jpg` | report header, filters, executive summary, KPIs |
| `03-business-overview-en-tables.jpg` | detail tables, one decimal rule per money column |
| `04-centre-ar.jpg` | the catalogue in Arabic, right-to-left |
| `05-business-overview-ar-top.jpg` | Arabic header: dates isolated so bidi cannot reorder them |
| `06-business-overview-ar-chart.jpg` | Arabic KPI grid and chart, Arabic axis and legend |
| `07-business-overview-ar-branches.jpg` | branch table with a real zero for a branch that sold nothing, and the findings list |
| `08-inventory-en-top.jpg` | a snapshot report saying the period filter does not move its figures |
| `09-inventory-en-unavailable.jpg` | "Not available from this data", with the reason |

## What these files do **not** prove

They prove the shape, the layout, the typography and the export plumbing.
They prove nothing about whether the SQL is right, because there is no SQL
behind them. That is answered by
`api/app/routers/test_reports_integration.py`, which builds a throwaway
PostgreSQL from `db/migrations`, invents a shop in it, and checks the figures
against the Dashboard's own query — it runs in the `reports center` workflow
and fails the build if it is skipped.
