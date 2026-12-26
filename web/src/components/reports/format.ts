import { jd, num, pct, signed, type Loc } from "@/lib/format";
import type { Cell, Fmt, Txt } from "./types";

function isTxt(v: unknown): v is Txt {
  return !!v && typeof v === "object" && ("en" in (v as object) || "ar" in (v as object));
}

export function pick(v: Txt | null | undefined, locale: Loc): string {
  if (!v) return "";
  return (locale === "ar" ? v.ar || v.en : v.en || v.ar) || "";
}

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

export function isolate(s: string): string {
  return `\u2068${s}\u2069`;
}

export function isolateDates(s: string): string {
  return s.replace(/\d{4}-\d\d-\d\d(?: – \d{4}-\d\d-\d\d)?/g, (m) => `\u2066${m}\u2069`);
}
