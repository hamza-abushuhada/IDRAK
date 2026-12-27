export type Loc = "ar" | "en";

export function signed(s: string): string {
  return s.replace(/^[+−-](?:JD )?\d[\d,.]*[KMB]?%?/, (m) => `\u2066${m}\u2069`);
}

export function jd(v: number | null | undefined, locale: Loc = "en", opts: { compact?: boolean; decimals?: number } = {}) {
  if (v === null || v === undefined || Number.isNaN(v)) return "—";
  const abs = Math.abs(v);
  let s: string;
  if (opts.compact && abs >= 10000) {
    s = new Intl.NumberFormat("en-US", { notation: "compact", maximumFractionDigits: 1 }).format(v);
  } else {
    const d = opts.decimals ?? (abs >= 1000 ? 0 : abs >= 100 ? 1 : 3);
    s = new Intl.NumberFormat("en-US", { minimumFractionDigits: d, maximumFractionDigits: d }).format(v);
  }
  return locale === "ar" ? signed(`${s} د.أ`) : `JD ${s}`;
}

export function num(v: number | null | undefined, decimals = 0) {
  if (v === null || v === undefined || Number.isNaN(v)) return "—";
  return signed(new Intl.NumberFormat("en-US", { maximumFractionDigits: decimals, minimumFractionDigits: 0 }).format(v));
}

export function pct(v: number | null | undefined, decimals = 1) {
  if (v === null || v === undefined || Number.isNaN(v)) return "—";
  return signed(`${v >= 0 ? "" : "−"}${Math.abs(v).toFixed(decimals)}%`);
}

export function date(v: string | Date | null | undefined, locale: Loc = "en", opts: Intl.DateTimeFormatOptions = { day: "numeric", month: "short", year: "numeric" }) {
  if (!v) return "—";
  const d = typeof v === "string" ? new Date(v) : v;
  const zone = typeof v === "string" && /^\d{4}-\d{2}-\d{2}$/.test(v) ? { timeZone: "UTC" } : {};
  return new Intl.DateTimeFormat(locale === "ar" ? "ar-JO-u-nu-latn" : "en-GB", { ...opts, ...zone }).format(d);
}

export function dateTime(v: string | Date | null | undefined, locale: Loc = "en") {
  return date(v, locale, { day: "numeric", month: "short", hour: "2-digit", minute: "2-digit" });
}

/** How long is left until a moment, such as "5 hours". Null once it has passed. */
export function timeLeft(until: string | null | undefined, locale: Loc = "en") {
  const minutes = until ? Math.floor((new Date(until).getTime() - Date.now()) / 60000) : 0;
  if (minutes < 1) return null;
  const [n, unit] = minutes < 60 ? [minutes, "minute"] : [Math.floor(minutes / 60), "hour"];
  return new Intl.NumberFormat(locale === "ar" ? "ar-u-nu-latn" : "en", { style: "unit", unit, unitDisplay: "long" }).format(n);
}

export function timeAgo(v: string | Date, locale: Loc = "en") {
  const d = typeof v === "string" ? new Date(v) : v;
  const s = (Date.now() - d.getTime()) / 1000;
  const rtf = new Intl.RelativeTimeFormat(locale === "ar" ? "ar" : "en", { numeric: "auto" });
  if (s < 60) return rtf.format(-Math.round(s), "second");
  if (s < 3600) return rtf.format(-Math.round(s / 60), "minute");
  if (s < 86400) return rtf.format(-Math.round(s / 3600), "hour");
  return rtf.format(-Math.round(s / 86400), "day");
}
