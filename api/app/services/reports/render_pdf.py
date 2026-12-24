"""The printable report.

Built from the same `Document` as the screen, so the PDF repeats figures, it
never recomputes them. What it adds is paper: A4, IDRAK's own colours, the
business's name, numbered pages, headings that repeat when a table runs over,
and Arabic that is shaped and laid out right to left.

Charts are drawn here with plain rectangles and lines rather than rendered from
the browser's chart library: a report has to print the same on a server with no
browser on it, and a bar whose height is a number from the document cannot
disagree with the table under it.
"""

from __future__ import annotations

import re
from pathlib import Path

from fpdf import FPDF
from fpdf.enums import XPos, YPos
from fpdf.fonts import FontFace

from .document import Chart, Document, Section, Table, fmt_value, pick

FONT_DIR = Path(__file__).resolve().parent / "assets"
REGULAR = FONT_DIR / "IBMPlexSansArabic-Regular.ttf"
BOLD = FONT_DIR / "IBMPlexSansArabic-SemiBold.ttf"

INK = (43, 33, 27)
INK2 = (90, 76, 65)
INK3 = (138, 120, 106)
LINE = (226, 214, 195)
PAPER = (255, 252, 247)
TERRA = (194, 89, 58)
OLIVE = (107, 122, 58)
SAFFRON = (217, 154, 43)
DANGER = (179, 65, 46)
SERIES = [TERRA, OLIVE, SAFFRON, (79, 124, 138), (122, 75, 92), (169, 70, 42)]

A4_W, A4_H = 210.0, 297.0
MARGIN = 14.0
CONTENT_W = A4_W - 2 * MARGIN

# Unicode isolates. "2026-11-19" inside Arabic is three numbers joined by
# hyphens, and the bidi algorithm is right to lay those out right-to-left — it
# just turns the date into 19-11-2026. Isolating the run says "this is one
# left-to-right thing", and the date reads as written.
LRI, PDI = "\u2066", "\u2069"


def ltr(s: str, rtl: bool) -> str:
    return f"{LRI}{s}{PDI}" if rtl and s else s


def ltr_dates(s: str, rtl: bool) -> str:
    """The same for dates inside a sentence."""
    return re.sub(r"\d{4}-\d\d-\d\d(?: – \d{4}-\d\d-\d\d)?", lambda m: ltr(m[0], rtl), s)


def signed(s: str, rtl: bool) -> str:
    """A minus belongs in front of its number, also in an Arabic line."""
    return re.sub(r"^[−-]\d[\d,.]*%?", lambda m: ltr(m[0], rtl), s)


def shown(v, fmt, locale: str = "en", decimals: int | None = None) -> str:
    return signed(fmt_value(v, fmt, locale, decimals), locale == "ar")


TABLE_START = 22      # a table's header row and its first rows


class ReportPDF(FPDF):
    def __init__(self, doc: Document, locale: str, total_pages: int = 0):
        super().__init__(orientation="P", unit="mm", format="A4")
        self.doc = doc
        self.locale = locale
        self.total_pages = total_pages
        self.rtl = locale == "ar"
        self.set_margins(MARGIN, MARGIN, MARGIN)
        self.set_auto_page_break(True, margin=20)
        self.add_font("plex", "", str(REGULAR))
        self.add_font("plex", "B", str(BOLD))
        self.set_font("plex", "", 9)
        self._apply_direction()
        self.set_title(pick(doc.title, locale))
        self.set_creator("IDRAK")
        self.set_lang("ar" if self.rtl else "en")

    def _apply_direction(self) -> None:
        # Harfbuzz does the joining and the right-to-left run; without it
        # Arabic prints as separate letters in the wrong order.
        self.set_text_shaping(use_shaping_engine=True,
                              direction="rtl" if self.rtl else "ltr")

    # Page furniture ────────────────────────────────────────────────────────
    def header(self):
        if self.page_no() == 1:
            return
        self.set_y(8)
        self.set_font("plex", "", 7.5)
        self.set_text_color(*INK3)
        self.cell(CONTENT_W, 4, f"{pick(self.doc.title, self.locale)} · {self._org_name()}",
                  align=self._end(), new_x=XPos.LMARGIN, new_y=YPos.NEXT)
        self.set_draw_color(*LINE)
        self.line(MARGIN, self.get_y() + 1, A4_W - MARGIN, self.get_y() + 1)
        self.set_y(MARGIN + 4)

    def footer(self):
        self.set_y(-14)
        self.set_font("plex", "", 7.5)
        self.set_text_color(*INK3)
        # fpdf2's {nb} alias is replaced in the output as raw bytes, which
        # cannot work once the text is shaped into glyph ids — in Arabic it
        # printed a literal "{nb}". `to_pdf` renders twice instead and passes
        # the count it got the first time.
        total = self.total_pages or self.page_no()
        page = (f"صفحة {ltr(str(self.page_no()), True)} من {ltr(str(total), True)}" if self.rtl
                else f"Page {self.page_no()} of {total}")
        self.cell(CONTENT_W / 2, 5, page, align=self._start())
        self.cell(CONTENT_W / 2, 5, "IDRAK · إدراك", align=self._end())

    # Direction helpers ─────────────────────────────────────────────────────
    def _start(self) -> str:
        return "R" if self.rtl else "L"

    def _end(self) -> str:
        return "L" if self.rtl else "R"

    def _org_name(self) -> str:
        o = self.doc.org
        return ((o.get("name_ar") or o.get("name")) if self.rtl
                else (o.get("name") or o.get("name_ar"))) or ""

    def _tx(self, en: str, ar: str) -> str:
        return ar if self.rtl else en

    def _label(self, v) -> str:
        """A chart label is either plain text or a bilingual pair."""
        if isinstance(v, dict):
            return pick(v, self.locale)
        return str(v)

    # Blocks ────────────────────────────────────────────────────────────────
    def cover_header(self) -> None:
        self.set_y(MARGIN)
        self.set_font("plex", "B", 8)
        self.set_text_color(*TERRA)
        self.cell(CONTENT_W, 5, "IDRAK · إدراك", align=self._start(),
                  new_x=XPos.LMARGIN, new_y=YPos.NEXT)

        self.set_font("plex", "B", 20)
        self.set_text_color(*INK)
        self.multi_cell(CONTENT_W, 9, self._org_name(), align=self._start(),
                        new_x=XPos.LMARGIN, new_y=YPos.NEXT)

        self.set_font("plex", "B", 13)
        self.set_text_color(*INK2)
        self.multi_cell(CONTENT_W, 7, pick(self.doc.title, self.locale), align=self._start(),
                        new_x=XPos.LMARGIN, new_y=YPos.NEXT)

        self.ln(1)
        self.set_draw_color(*INK)
        self.set_line_width(0.6)
        self.line(MARGIN, self.get_y(), A4_W - MARGIN, self.get_y())
        self.set_line_width(0.2)
        self.ln(3)

        self.set_font("plex", "", 8.5)
        self.set_text_color(*INK3)
        for label, value in self._meta_lines():
            self.cell(CONTENT_W, 4.6, f"{label}: {value}", align=self._start(),
                      new_x=XPos.LMARGIN, new_y=YPos.NEXT)
        self.ln(3)

    def _meta_lines(self) -> list[tuple[str, str]]:
        f = self.doc.filters
        p, c = f["period"], f["compare"]
        b = f.get("branch")
        branch = ((b.get("name_ar") or b.get("name")) if self.rtl else (b.get("name") or b.get("name_ar"))) if b \
            else self._tx("All branches", "كل الفروع")
        dates = ltr(f"{p['start']} – {p['end']}", self.rtl)
        lines = [
            (self._tx("Period", "الفترة"), f"{dates} ({pick(p['label'], self.locale)})"),
            (self._tx("Branches", "الفروع"), branch),
        ]
        if c.get("start"):
            lines.append((self._tx("Compared with", "مقارنة بـ"),
                          ltr(f"{c['start']} – {c['end']}", self.rtl)))
        lines.append((self._tx("Prepared", "أُعدّ في"),
                      ltr(self.doc.generated_at[:16].replace("T", " "), self.rtl)))
        o = self.doc.org
        if o.get("tax_number"):
            lines.append((self._tx("Tax number", "الرقم الضريبي"), ltr(str(o["tax_number"]), self.rtl)))
        return lines

    def heading(self, text: str, size: float = 11.5, space: float = 3.0, keep: float = 0) -> None:
        """`keep` is the room what follows asks for, so a heading never ends a page alone."""
        self._break_if_needed(14 + keep)
        self.ln(space)
        self.set_font("plex", "B", size)
        self.set_text_color(*INK)
        self.multi_cell(CONTENT_W, 6, text, align=self._start(),
                        new_x=XPos.LMARGIN, new_y=YPos.NEXT)
        self.ln(0.5)

    def paragraph(self, text: str, size: float = 8.8, colour=INK2, space: float = 1.0) -> None:
        if not text:
            return
        self.set_font("plex", "", size)
        self.set_text_color(*colour)
        self.multi_cell(CONTENT_W, 4.6, text, align=self._start(),
                        new_x=XPos.LMARGIN, new_y=YPos.NEXT)
        self.ln(space)

    def _break_if_needed(self, needed: float) -> None:
        if self.get_y() + needed > A4_H - 20:
            self.add_page()

    def _kpi_foot(self, k) -> str:
        bits = []
        if k.delta is not None:
            # Not ▲/▼: the Arabic font has no glyph for them and they print as
            # nothing at all.
            sign = "+" if k.delta >= 0 else "−"
            bits.append(ltr(f"{sign}{abs(k.delta):.1f}%", self.rtl))
        if k.note:
            bits.append(pick(k.note, self.locale))
        return " · ".join(bits)

    def _kpi_height(self, k, width: float) -> float:
        """What the box needs, measured with the font it will be printed in."""
        if k.unavailable is not None or k.value is None:
            self.set_font("plex", "", 7.2)
            text, top, line = pick(k.unavailable, self.locale) if k.unavailable else "", 6.2, 3.4
        else:
            self.set_font("plex", "", 6.6)
            text, top, line = self._kpi_foot(k), 12.6, 2.9
        if not text:
            return 0.0
        return top + line * len(self.multi_cell(width, line, text, dry_run=True, output="LINES")) + 0.6

    # KPIs ──────────────────────────────────────────────────────────────────
    def kpi_grid(self) -> None:
        kpis = self.doc.kpis
        if not kpis:
            return
        per_row = 3
        box_w = CONTENT_W / per_row
        rows = [kpis[i:i + per_row] for i in range(0, len(kpis), per_row)]
        for row in rows:
            # Two lines fit under the figure; a longer note makes its row taller
            # instead of running over the neighbouring box.
            height = max([19.0] + [self._kpi_height(k, box_w - 6) for k in row])
            self._break_if_needed(height + 2)
            y = self.get_y()
            for i, k in enumerate(row):
                order = (per_row - 1 - i) if self.rtl else i
                x = MARGIN + order * box_w
                self.set_xy(x, y)
                self.set_draw_color(*LINE)
                self.set_fill_color(*PAPER)
                self.rect(x, y, box_w - 1.5, height, style="DF")

                self.set_xy(x + 2.5, y + 2)
                self.set_font("plex", "", 7.2)
                self.set_text_color(*INK3)
                self.cell(box_w - 6, 3.6, pick(k.label, self.locale), align=self._start())

                self.set_xy(x + 2.5, y + 6.2)
                if k.unavailable is not None or k.value is None:
                    self.set_font("plex", "", 7.2)
                    self.set_text_color(*INK3)
                    self.multi_cell(box_w - 6, 3.4,
                                    pick(k.unavailable, self.locale) if k.unavailable
                                    else self._tx("Not available", "غير متوفر"),
                                    align=self._start(), max_line_height=3.4)
                else:
                    self.set_font("plex", "B", 13)
                    self.set_text_color(*INK)
                    self.cell(box_w - 6, 6, shown(k.value, k.fmt, self.locale), align=self._start())
                    self.set_xy(x + 2.5, y + 12.6)
                    if k.delta is not None:
                        good = (k.delta < 0) if k.inverse else (k.delta >= 0)
                        self.set_text_color(*(OLIVE if good else DANGER))
                    else:
                        self.set_text_color(*INK3)
                    self.set_font("plex", "", 6.6)
                    foot = self._kpi_foot(k)
                    if foot:
                        self.multi_cell(box_w - 6, 2.9, foot, align=self._start())
            self.set_xy(MARGIN, y + height + 2)

    # Tables ────────────────────────────────────────────────────────────────
    def table_block(self, table: Table) -> None:
        cols = list(table.columns)
        if self.rtl:
            cols = list(reversed(cols))
        widths = self._column_widths(cols)

        self._break_if_needed(TABLE_START)
        # A chart just before this leaves the fill colour on a series colour,
        # and fpdf2 fills table cells with whatever is current: without this
        # the whole table comes out terracotta.
        self.set_fill_color(*PAPER)
        self.set_draw_color(*LINE)
        self.set_text_color(*INK)
        with self.table(
            col_widths=widths,
            text_align=[("RIGHT" if self.rtl else "LEFT") if c.fmt in ("text", "date")
                        else ("LEFT" if self.rtl else "RIGHT") for c in cols],
            headings_style=FontFace(emphasis="BOLD", color=(255, 252, 247),
                                    fill_color=INK, size_pt=7.4),
            line_height=4.8,
            padding=(1.4, 1.6, 1.4, 1.6),
            borders_layout="SINGLE_TOP_LINE",
            repeat_headings=1,
        ) as tb:
            head = tb.row()
            for c in cols:
                head.cell(pick(c.label, self.locale))
            self.set_font("plex", "", 7.6)
            self.set_text_color(*INK)
            for data in table.rows:
                r = tb.row()
                for c in cols:
                    r.cell(self._cell_text(data, c))
            if table.totals_row:
                r = tb.row()
                for c in cols:
                    r.cell(self._cell_text(table.totals_row, c))

        if table.page_size and table.total and table.total > len(table.rows):
            first = (table.page - 1) * table.page_size + 1
            last = first + len(table.rows) - 1
            self.ln(0.5)
            self.paragraph(self._tx(f"Rows {first}–{last} of {table.total:,}.",
                                    f"السطور {first}–{last} من {table.total:,}."), 7.2, INK3)

    def _cell_text(self, row: dict, col) -> str:
        v = row.get(col.key)
        if isinstance(v, dict) and ("en" in v or "ar" in v):
            return signed(pick(v, self.locale), self.rtl)
        if v is None:
            return "—"
        if col.fmt == "date":
            return ltr(str(v), self.rtl)
        if col.fmt == "text":
            return str(v)
        return shown(v, col.fmt, self.locale, col.decimals)

    def _column_widths(self, cols) -> list[float]:
        """Text columns get the room; a number column never needs 40mm, and a
        name that is squeezed to 12mm is what makes tables look broken."""
        weights = [3.4 if c.fmt == "text" else 1.6 if c.fmt in ("pct", "int") else 2.0 for c in cols]
        total = sum(weights)
        return [w / total * CONTENT_W for w in weights]

    # Charts ────────────────────────────────────────────────────────────────
    def chart_block(self, chart: Chart) -> None:
        if not chart.x:
            return
        height = 46.0
        self._break_if_needed(height + 10)
        x0, y0 = MARGIN, self.get_y()
        w, h = CONTENT_W, height
        if chart.kind in ("line", "bar"):
            self._xy_chart(chart, x0, y0, w, h)
        elif chart.kind == "hbar":
            self._hbar_chart(chart, x0, y0, w)
            return
        elif chart.kind == "donut":
            self._donut_chart(chart, x0, y0, w)
            return
        self.set_xy(MARGIN, y0 + h + 7)

    def _legend(self, names: list[str], x: float, y: float) -> None:
        self.set_font("plex", "", 6.8)
        cx = x
        for i, n in enumerate(names):
            self.set_fill_color(*SERIES[i % len(SERIES)])
            self.rect(cx, y, 2.4, 2.4, style="F")
            self.set_text_color(*INK3)
            self.set_xy(cx + 3.2, y - 0.6)
            width = self.get_string_width(n) + 1
            self.cell(width, 3.6, n, align="L")
            cx += 3.2 + width + 4

    def _xy_chart(self, chart: Chart, x0: float, y0: float, w: float, h: float) -> None:
        names = [pick(s["name"], self.locale) for s in chart.series]
        self._legend(names, x0, y0)
        top = y0 + 5
        plot_h = h - 10
        base = top + plot_h
        values = [v for s in chart.series for v in s["data"] if v is not None]
        if not values:
            return
        hi, lo = max(values), min(0.0, min(values))
        span = (hi - lo) or 1.0

        self.set_draw_color(*LINE)
        for i in range(4):
            gy = top + plot_h * i / 3
            self.line(x0, gy, x0 + w, gy)

        n = len(chart.x)
        step = w / max(1, n)
        for si, s in enumerate(chart.series):
            colour = SERIES[si % len(SERIES)]
            data = s["data"]
            if chart.kind == "bar" and si == 0:
                self.set_fill_color(*colour)
                bw = min(step * 0.6, 6.0)
                for i, v in enumerate(data):
                    if v is None:
                        continue
                    bh = plot_h * (float(v) - lo) / span
                    self.rect(x0 + i * step + (step - bw) / 2, base - bh, bw, max(bh, 0.3), style="F")
            else:
                self.set_draw_color(*colour)
                self.set_line_width(0.5)
                prev = None
                for i, v in enumerate(data):
                    if v is None:
                        prev = None
                        continue
                    px = x0 + i * step + step / 2
                    py = base - plot_h * (float(v) - lo) / span
                    if prev is not None:
                        self.line(prev[0], prev[1], px, py)
                    prev = (px, py)
                self.set_line_width(0.2)

        self.set_font("plex", "", 6.2)
        self.set_text_color(*INK3)
        every = max(1, n // 12)
        for i, label in enumerate(chart.x):
            if i % every:
                continue
            self.set_xy(x0 + i * step - 6, base + 1.2)
            self.cell(step + 12, 3.2, ltr(self._label(label)[-5:], self.rtl), align="C")
        # Always opposite the legend, which is drawn from the left edge —
        # in Arabic the two were landing on top of each other.
        self.set_xy(x0, top - 4)
        self.set_font("plex", "", 6.2)
        self.set_text_color(*INK3)
        self.cell(w, 3, shown(hi, "money0", self.locale), align="R")

    def _hbar_chart(self, chart: Chart, x0: float, y0: float, w: float) -> None:
        data = chart.series[0]["data"]
        fmt = chart.series[0].get("format", "money")
        pairs = [(self._label(lbl), float(v or 0)) for lbl, v in zip(chart.x, data)][:12]
        if not pairs:
            return
        hi = max((abs(v) for _, v in pairs), default=1.0) or 1.0
        label_w = CONTENT_W * 0.30
        value_w = CONTENT_W * 0.20
        bar_w = CONTENT_W - label_w - value_w - 4
        row_h = 5.4
        self._break_if_needed(row_h * len(pairs) + 6)
        y = self.get_y() + 1
        for i, (lbl, v) in enumerate(pairs):
            self._break_if_needed(row_h + 4)
            y = self.get_y()
            self.set_font("plex", "", 7.4)
            self.set_text_color(*INK)
            if self.rtl:
                self.set_xy(A4_W - MARGIN - label_w, y)
                self.cell(label_w, row_h, lbl[:34], align="R")
                bx = A4_W - MARGIN - label_w - 2 - bar_w
            else:
                self.set_xy(MARGIN, y)
                self.cell(label_w, row_h, lbl[:34], align="L")
                bx = MARGIN + label_w + 2
            length = max(0.6, bar_w * abs(v) / hi)
            self.set_fill_color(*SERIES[0])
            if self.rtl:
                self.rect(bx + bar_w - length, y + 1.2, length, row_h - 2.6, style="F")
            else:
                self.rect(bx, y + 1.2, length, row_h - 2.6, style="F")
            self.set_font("plex", "", 7.0)
            self.set_text_color(*INK2)
            if self.rtl:
                self.set_xy(MARGIN, y)
                self.cell(value_w, row_h, shown(v, fmt, self.locale), align="L")
            else:
                self.set_xy(MARGIN + label_w + 2 + bar_w + 2, y)
                self.cell(value_w, row_h, shown(v, fmt, self.locale), align="R")
            self.set_xy(MARGIN, y + row_h)
        self.ln(2)

    def _donut_chart(self, chart: Chart, x0: float, y0: float, w: float) -> None:
        """A ring is a bad way to compare twelve things; for the two or three
        splits these reports use it reads at a glance, and the table under it
        carries the exact figures anyway."""
        data = [float(v or 0) for v in chart.series[0]["data"]]
        labels = [self._label(x) for x in chart.x]
        total = sum(abs(v) for v in data)
        if not total:
            return
        self._break_if_needed(44)
        y = self.get_y() + 2
        cx = (A4_W - MARGIN - 22) if self.rtl else (MARGIN + 22)
        cy = y + 19
        r_out, r_in = 18.0, 10.0
        start = -90.0
        for i, v in enumerate(data):
            sweep = 360.0 * abs(v) / total
            if sweep <= 0:
                continue
            self.set_fill_color(*SERIES[i % len(SERIES)])
            self.set_draw_color(*SERIES[i % len(SERIES)])
            # fpdf2 draws a solid pie slice; the hole is punched after.
            self.pie_chart_slice(cx, cy, r_out, start, start + sweep)
            start += sweep
        self.set_fill_color(*PAPER)
        self.set_draw_color(*PAPER)
        self.ellipse(cx - r_in, cy - r_in, r_in * 2, r_in * 2, style="F")

        fmt = chart.series[0].get("format", "money")
        ly = y + 2
        lx = MARGIN if self.rtl else MARGIN + 48
        lw = CONTENT_W - 50
        for i, (lbl, v) in enumerate(zip(labels, data)):
            self.set_fill_color(*SERIES[i % len(SERIES)])
            self.rect(lx, ly + 1, 2.4, 2.4, style="F")
            self.set_xy(lx + 4, ly)
            self.set_font("plex", "", 7.4)
            self.set_text_color(*INK2)
            self.cell(lw - 4, 4.4, f"{lbl} — {shown(v, fmt, self.locale)} "
                                   f"({100 * abs(v) / total:.0f}%)", align="L")
            ly += 5.0
        self.set_xy(MARGIN, max(cy + r_out + 4, ly) + 2)

    def pie_chart_slice(self, cx: float, cy: float, r: float, a0: float, a1: float) -> None:
        """A filled slice, drawn as a fan of triangles — fpdf2 has no arc fill
        and a report must not depend on one."""
        import math
        steps = max(2, int(abs(a1 - a0) / 4) + 1)
        pts = [(cx, cy)]
        for s in range(steps + 1):
            a = math.radians(a0 + (a1 - a0) * s / steps)
            pts.append((cx + r * math.cos(a), cy + r * math.sin(a)))
        with self.new_path() as path:
            path.style.fill_color = self.fill_color
            path.style.stroke_width = 0
            path.move_to(*pts[0])
            for p in pts[1:]:
                path.line_to(*p)
            path.close()

    # Findings ──────────────────────────────────────────────────────────────
    def findings_block(self, findings: list[dict]) -> None:
        for i, f in enumerate(findings, start=1):
            self._break_if_needed(16)
            self.set_font("plex", "B", 8.6)
            self.set_text_color(*INK)
            title = pick(f.get("title_i18n") or {}, self.locale)
            amount = f.get("amount")
            if amount is not None:
                basis = pick(f.get("basis") or {}, self.locale)
                title = f"{title} — {shown(amount, 'money0', self.locale)} ({basis})"
            self.multi_cell(CONTENT_W, 4.6, f"{i}. {title}", align=self._start(),
                            new_x=XPos.LMARGIN, new_y=YPos.NEXT)
            self.paragraph(pick(f.get("body") or {}, self.locale), 7.8, INK2, space=1.6)


def _section(pdf: ReportPDF, s: Section) -> None:
    table_next = bool(s.table and s.table.rows and not (s.note or s.chart or s.findings))
    pdf.heading(pick(s.title, pdf.locale), keep=TABLE_START if table_next else 0)
    if s.note:
        pdf.paragraph(ltr_dates(pick(s.note, pdf.locale), pdf.rtl), 7.6, INK3, space=1.4)
    if s.chart:
        pdf.chart_block(s.chart)
    if s.findings:
        pdf.findings_block(s.findings)
    if s.table and s.table.rows:
        pdf.table_block(s.table)
    elif s.table is not None and not s.table.rows:
        pdf.paragraph(pdf._tx("No rows for this period.", "لا توجد سطور لهذه الفترة."), 8, INK3)


def to_pdf(doc: Document, locale: str = "en") -> bytes:
    """Rendered twice: the first pass only counts pages, so "Page 2 of 5" can
    say 5 on page 2. The passes are identical, so the second cannot differ."""
    first = _render(doc, locale, 0)
    return bytes(_render(doc, locale, first.page_no()).output())


def _render(doc: Document, locale: str, total_pages: int) -> ReportPDF:
    pdf = ReportPDF(doc, locale, total_pages)
    pdf.add_page()
    pdf.cover_header()

    if doc.summary:
        pdf.heading(pdf._tx("Executive summary", "الملخص التنفيذي"), 11, space=1)
        for s in doc.summary:
            pdf.paragraph(pick(s, locale), 9, INK, space=0.6)
        pdf.ln(1.5)

    pdf.heading(pdf._tx("Key figures", "المؤشرات الرئيسية"), 11, space=1)
    pdf.kpi_grid()

    for s in doc.sections:
        _section(pdf, s)

    if doc.unavailable:
        pdf.heading(pdf._tx("Not available from this data", "غير متوفر من هذه البيانات"), 11)
        for u in doc.unavailable:
            pdf.set_font("plex", "B", 8.2)
            pdf.set_text_color(*INK)
            pdf.multi_cell(CONTENT_W, 4.4, pick(u["metric"], locale), align=pdf._start(),
                           new_x=XPos.LMARGIN, new_y=YPos.NEXT)
            pdf.paragraph(pick(u["why"], locale), 7.8, INK3, space=1.4)

    if doc.notes:
        pdf.heading(pdf._tx("Notes on these figures", "ملاحظات على الأرقام"), 11)
        for n in doc.notes:
            pdf.paragraph("• " + pick(n, locale), 7.6, INK3, space=0.8)
    return pdf
