"""Produce every report's PDF, workbook and CSV from synthetic data.

    cd api
    python tools/report_preview.py ../qa/reports-center/samples

Needs no database and reaches no organisation: the figures come from
`app.services.reports.samples`, an invented shop. What it does exercise is the
shipped code — the ten builders, the filter resolution and all three
renderers — so the files it writes are the real output format, and the same
command serves the preview API that the web app is screenshotted against.
"""

from __future__ import annotations

import asyncio
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from app.services import reports as R                       # noqa: E402
from app.services.reports import render_pdf, render_sheets  # noqa: E402
from app.services.reports.samples import synthetic_business  # noqa: E402

RENDERERS = {"pdf": render_pdf.to_pdf, "xlsx": render_sheets.to_xlsx, "csv": render_sheets.to_csv}


async def build(report_id: str, locale: str, **kw):
    f = await R.resolve("sample-org", preset=kw.pop("period", "last_30"),
                        compare=kw.pop("compare", "previous"))
    return await R.BUILDERS[report_id]("sample-org", f, page=1,
                                       granularity=kw.pop("granularity", "day"),
                                       stock_view=kw.pop("stock_view", "all"))


async def main(out_dir: Path) -> None:
    out_dir.mkdir(parents=True, exist_ok=True)
    written = 0
    with synthetic_business():
        for report_id in R.BUILDERS:
            for locale in ("en", "ar"):
                doc = await build(report_id, locale)
                for ext, render in RENDERERS.items():
                    path = out_dir / f"{report_id}-{locale}.{ext}"
                    path.write_bytes(render(doc, locale))
                    written += 1
            print(f"  {report_id}: pdf/xlsx/csv in both languages")
    print(f"{written} files in {out_dir}")


if __name__ == "__main__":
    target = Path(sys.argv[1] if len(sys.argv) > 1 else "report-samples").resolve()
    asyncio.run(main(target))
