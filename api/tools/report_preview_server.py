from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import uvicorn
from fastapi import FastAPI, HTTPException, Response
from fastapi.middleware.cors import CORSMiddleware

from app.services import reports as R
from app.services.reports import render_pdf, render_sheets
from app.services.reports.samples import ORG, synthetic_business

PORT = 8099
ORG_ID = "preview-org"

BRANCHES = [
    {"id": "b1", "name": "Downtown", "name_ar": "وسط البلد"},
    {"id": "b2", "name": "Sweifieh", "name_ar": "الصويفية"},
    {"id": "b3", "name": "Irbid Centre", "name_ar": "إربد المركز"},
    {"id": "b4", "name": "Zarqa (new)", "name_ar": "الزرقاء (جديد)"},
]

app = FastAPI(title="IDRAK reports preview", docs_url=None, redoc_url=None)
app.add_middleware(CORSMiddleware, allow_origins=["http://localhost:3000",
                                                  "http://127.0.0.1:3000"],
                   allow_methods=["*"], allow_headers=["*"],
                   expose_headers=["Content-Disposition"])


async def _build(report_id: str, *, period: str, start=None, end=None, compare: str,
                 branch_id: str | None, page: int, granularity: str, stock_view: str):
    spec = R.BY_ID.get(report_id)
    if spec is None:
        raise HTTPException(404, "No such report")
    if not spec.supports_branch:
        branch_id = None
    if not spec.supports_compare:
        compare = "none"
    f = await R.resolve(ORG_ID, preset=period, start=start, end=end,
                        compare=compare, branch_id=branch_id)
    return await R.BUILDERS[report_id](ORG_ID, f, page=max(1, page),
                                       granularity=granularity, stock_view=stock_view)


@app.get("/reports/catalog")
async def catalog():
    return {"org": dict(ORG), "branches": BRANCHES,
            "data_range": {"first_day": "2026-01-02", "last_day": "2026-12-18"},
            "reports": [s.card() for s in R.SPECS]}


@app.get("/reports/view/{report_id}")
async def view(report_id: str, period: str = "last_30", start: str | None = None,
               end: str | None = None, compare: str = "previous", branch_id: str | None = None,
               page: int = 1, granularity: str = "day", stock_view: str = "all"):
    import datetime as dt
    doc = await _build(report_id, period=period,
                       start=dt.date.fromisoformat(start) if start else None,
                       end=dt.date.fromisoformat(end) if end else None,
                       compare=compare, branch_id=branch_id, page=page,
                       granularity=granularity, stock_view=stock_view)
    return doc.as_json()


@app.get("/reports/export/{report_id}.{fmt}")
async def export(report_id: str, fmt: str, period: str = "last_30", compare: str = "previous",
                 branch_id: str | None = None, granularity: str = "day",
                 stock_view: str = "all", locale: str = "ar"):
    if fmt not in ("pdf", "xlsx", "csv"):
        raise HTTPException(404, "Unknown format")
    doc = await _build(report_id, period=period, compare=compare, branch_id=branch_id,
                       page=1, granularity=granularity, stock_view=stock_view)
    body, media = {
        "pdf": (lambda: (render_pdf.to_pdf(doc, locale), "application/pdf")),
        "xlsx": (lambda: (render_sheets.to_xlsx(doc, locale),
                          "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet")),
        "csv": (lambda: (render_sheets.to_csv(doc, locale), "text/csv; charset=utf-8")),
    }[fmt]()
    name = f"idrak-{report_id}-{locale}.{fmt}"
    return Response(content=body, media_type=media,
                    headers={"Content-Disposition": f'attachment; filename="{name}"'})


def main() -> None:
    from unittest import mock

    from app.services.reports import filters as F

    async def branch_row(_sql, branch_id, _org_id):
        return next((b for b in BRANCHES if b["id"] == branch_id), None)

    with synthetic_business(), mock.patch.object(F.db, "fetchrow", branch_row):
        print(f"  reports preview on http://127.0.0.1:{PORT} — invented data, loopback only")
        uvicorn.run(app, host="127.0.0.1", port=PORT, log_level="warning")


if __name__ == "__main__":
    main()
