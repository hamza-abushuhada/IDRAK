// Formatting for report values, kept in step with the API's `fmt_value`
// (api/app/services/reports/document.py). Both sides round the same way, so a
// figure on screen and the same figure in the exported file read identically.
//
// `null` is an em dash, never a zero: a report that prints 0 for "we have no
// record of this" is worse than one that admits it.

import { jd, num, pct, signed, type Loc } from "@/lib/format";
import type { Cell, Fmt, Txt } from "./types";

export function isTxt(v: unknown): v is Txt {
  return !!v && typeof v === "object" && ("en" in (v as object) || "ar" in (v as object));
}

export function pick(v: Txt | null | undefined, locale: Loc): string {
  if (!v) return "";
  return (locale === "ar" ? v.ar || v.en : v.en || v.ar) || "";
}

/**
 * One value as text.
 *
 * `decimals` comes from the column (the API works it out once from the
 * column's largest row), so a money column reads to one place all the way
 * down instead of mixing 896.4 with 83.403.
 */
export function formatValue(v: Cell | undefined, fmt: Fmt, locale: Loc,
                            decimals?: number | null): string {
  if (isTxt(v)) return signed(pick(v, locale));
  if (v === null || v === undefined || v === "") return "—";
  if (fmt === "text" || fmt === "date") return String(v);
  const n = typeof v === "number" ? v : Number(v);
  if (Number.isNaN(n)) return String(v);
  switch (fmt) {
    case "pct": return pct(n);
    case "int": return num(n);
    case "num":
    case "qty": return Number.isInteger(n) ? num(n) : num(n, 2);
    case "money0": return jd(n, locale, { decimals: 0 });
    case "money3": return jd(n, locale, { decimals: 3 });
    default: return jd(n, locale, decimals == null ? undefined : { decimals });
  }
}

/**
 * Fence a date off from the text around it.
 *
 * A date is a run of its own: "19 Nov 2026 – 18 Dec 2026" dropped into an
 * Arabic sentence is reordered by the bidi algorithm into nonsense unless it
 * is isolated. U+2068 is FIRST STRONG ISOLATE, which takes its direction from
 * the run's own first letter — left to right for an English or ISO date, right
 * to left for an Arabic one — so the same call is right in both languages.
 * (U+2066, a plain left-to-right isolate, would force the Arabic form
 * backwards: "تشرين الثاني 2026 – 18 كانون الأول 2026 19".)
 */
export function isolate(s: string): string {
  return `\u2068${s}\u2069`;
}

/** The same for ISO dates inside a sentence: "Against 2026-12-23 – 2026-12-23." */
export function isolateDates(s: string): string {
  return s.replace(/\d{4}-\d\d-\d\d(?: – \d{4}-\d\d-\d\d)?/g, (m) => `\u2066${m}\u2069`);
}
