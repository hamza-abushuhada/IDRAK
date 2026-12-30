"use client";
import clsx from "clsx";
import type { Copy } from "../copy";
import { monoAr } from "../primitives";

type Kind = "dup" | "fmt" | "ar" | "fils" | "sp" | "miss";
export const MESSY: { v: string; k: Kind; x: number; y: number; r: number }[] = [
  { v: "ببسي ٣٣٠ مل", k: "dup", x: 2, y: 2, r: -2 },
  { v: "PEPSI 330ML", k: "dup", x: 38, y: 6, r: 1.5 },
  { v: "Pepsi 330ml", k: "dup", x: 70, y: 0, r: -1 },
  { v: "07 9555 1234", k: "fmt", x: 0, y: 22, r: 1 },
  { v: "00962781204471", k: "fmt", x: 44, y: 25, r: -1.5 },
  { v: "١٥/٠٣/٢٠٢٦", k: "ar", x: 6, y: 42, r: -1 },
  { v: "3/15/26", k: "fmt", x: 46, y: 44, r: 2 },
  { v: "15/09/1447", k: "ar", x: 72, y: 40, r: -2 },
  { v: "350", k: "fils", x: 0, y: 62, r: 1.5 },
  { v: "4650", k: "fils", x: 26, y: 64, r: -1 },
  { v: "1.25 JD", k: "fmt", x: 52, y: 61, r: 1 },
  { v: "حليب المراعى 1 لتر", k: "sp", x: 66, y: 66, r: -1.5 },
  { v: "لبنه الطيبه", k: "sp", x: 4, y: 82, r: -1 },
  { v: "٠٧٧٩٠٣٢٢١٠", k: "ar", x: 38, y: 84, r: 1.5 },
  { v: "—", k: "miss", x: 76, y: 86, r: 0 },
];
/** How many of the cells above change; the empty one is reported, not filled in. */
export const FIXES = MESSY.filter((m) => m.k !== "miss").length;
const CLEAN = [
  { item: "ببسي 330 مل", jd: "0.350", date: "2026-03-15", phone: "+962 79 555 1234" },
  { item: "حليب المراعي 1 لتر", jd: "0.950", date: "2026-03-04", phone: "+962 78 120 4471" },
  { item: "Nescafé Gold 200g", jd: "4.650", date: "2026-03-12", phone: "+962 77 903 2210" },
  { item: "لبنة الطيبة 1 كغم", jd: "2.900", date: "2026-03-18", phone: null },
  { item: "Kinder Joy", jd: "1.250", date: "2026-03-20", phone: "+962 79 640 0918" },
];

const kindCls: Record<Kind, string> = {
  dup: "border-terra/35 bg-terra-soft/60",
  fmt: "border-line bg-[#FFFCF7]",
  ar: "border-saffron/40 bg-saffron-soft/70",
  fils: "border-line bg-[#FFFCF7]",
  sp: "border-saffron/40 bg-saffron-soft/70",
  miss: "border-dashed border-ink-3/50 bg-transparent",
};

export function MessyCell({ v, k, className, style }: { v: string; k: Kind; className?: string; style?: React.CSSProperties }) {
  return (
    <span
      className={clsx("lens-cell inline-block whitespace-nowrap rounded-[6px] border px-2.5 py-1.5 text-[13px]", monoAr, " leading-none text-ink shadow-[0_1px_0_rgba(43,33,27,.05)]", kindCls[k], className)}
      style={style}
    >
      <bdi>{v}</bdi>
    </span>
  );
}

export function CleanTable({ l, compact }: { l: Copy["lens"]; compact?: boolean }) {
  return (
    <div className="lens-table w-full overflow-hidden rounded-[12px] border border-line bg-[#FFFCF7] shadow-[var(--shadow-paper)]">
      <div className="lens-row grid grid-cols-[1.5fr_.7fr_1fr] gap-3 border-b border-line bg-paper-2 px-4 py-2.5 text-[11px] text-ink-3 sm:grid-cols-[1.5fr_.7fr_1fr_1.35fr]">
        {l.cleanHead.map((h, i) => (
          <span key={h} className={clsx("font-mono uppercase tracking-[0.12em] rtl:font-sans rtl:text-[12px] rtl:tracking-normal", i === 3 && "hidden sm:block", i === 1 && "text-end")}>{h}</span>
        ))}
      </div>
      {CLEAN.map((r) => (
        <div key={r.item} className="lens-row grid grid-cols-[1.5fr_.7fr_1fr] items-center gap-3 border-b border-line/60 px-4 py-2.5 last:border-0 sm:grid-cols-[1.5fr_.7fr_1fr_1.35fr]">
          <span className={clsx("truncate text-[13.5px] text-ink", compact && "text-[13px]")}><bdi>{r.item}</bdi></span>
          <span className="num text-end text-[13px] text-ink">{r.jd}</span>
          <span className="num text-[12.5px] text-ink-2" dir="ltr">{r.date}</span>
          <span className="num hidden truncate text-[12.5px] text-ink-2 sm:block" dir="ltr">
            {r.phone ?? <span className="rounded bg-terra-soft px-1.5 py-0.5 font-sans text-[11px] text-terra-2">{l.missing}</span>}
          </span>
        </div>
      ))}
    </div>
  );
}

export function Chart({ l }: { l: Copy["lens"] }) {
  const max = Math.max(...l.chart.map((d) => d.value));
  const total = l.chart.reduce((a, d) => a + d.value, 0);
  return (
    <figure className="lens-chart w-full rounded-[14px] border border-line bg-[#FFFCF7] p-5 shadow-[var(--shadow-paper)] sm:p-6">
      <figcaption className="flex flex-wrap items-baseline justify-between gap-2">
        <span className="font-serif text-[19px] text-ink rtl:font-semibold">{l.chartTitle}</span>
        <span className="text-[12.5px] text-ink-3">{l.chartPlace}</span>
      </figcaption>
      <ul className="mt-5 space-y-3">
        {l.chart.map((d, i) => (
          <li key={d.name} className="grid grid-cols-[minmax(0,9.5rem)_1fr_auto] items-center gap-3 sm:grid-cols-[11rem_1fr_auto]">
            <span className="truncate text-[13.5px] text-ink-2"><bdi>{d.name}</bdi></span>
            <span className="h-[14px] overflow-hidden rounded-[3px] bg-sand/70">
              <span
                className={clsx("lens-bar block h-full origin-left rounded-[3px] rtl:origin-right", i === 0 ? "bg-terra" : "bg-terra/55")}
                style={{ width: `${(d.value / max) * 100}%` }}
              />
            </span>
            <span className="num w-[4.5rem] text-end text-[13px] text-ink">{d.value.toFixed(3)}</span>
          </li>
        ))}
      </ul>
      <div className="mt-4 flex items-baseline justify-between border-t border-ink/80 pt-3">
        <span className="text-[13.5px] font-medium text-ink">{l.chartTotal}</span>
        <span className="num text-[15px] font-medium text-terra-2">
          {total.toFixed(3)} <span className="text-[12px] text-ink-3">{l.chartUnit}</span>
        </span>
      </div>
    </figure>
  );
}

export function Sentence({ l, big }: { l: Copy["lens"]; big?: boolean }) {
  return (
    <div className="lens-sentence text-center">
      <p className={clsx(
        "mx-auto max-w-[18ch] font-serif font-[360] leading-[1.08] tracking-[-0.025em] text-ink text-balance rtl:max-w-[20ch] rtl:font-semibold rtl:leading-[1.45] rtl:tracking-normal",
        big ? "text-[58px] xl:text-[68px]" : "text-[34px] sm:text-[44px]")}>
        {l.sentencePre} <span className="scribble whitespace-nowrap text-terra-2">{l.sentenceAmount}</span> {l.sentencePost}
      </p>
      <p className="mx-auto mt-6 max-w-[52ch] text-[16px] leading-relaxed text-ink-2 sm:text-[17px]">{l.action}</p>
    </div>
  );
}

export function LensRing({ label, fixes }: { label: string; fixes: string }) {
  return (
    <div className="lens-ring relative flex size-[200px] items-center justify-center rounded-full border-[1.5px] border-ink bg-paper xl:size-[220px]">
      <span className="absolute inset-[10px] rounded-full border border-line" aria-hidden />
      <span className="absolute -top-7 font-mono text-[11px] uppercase tracking-[0.2em] text-ink-3 rtl:font-sans rtl:text-[13px] rtl:tracking-normal">{label}</span>
      <div className="relative flex flex-col items-center">
        <span className="size-3 rounded-full bg-terra" />
        <span className="mt-3 flex items-baseline gap-1.5">
          <span className="lens-count num text-[26px] text-ink">0</span>
          <span className="text-[12px] text-ink-3">{fixes}</span>
        </span>
      </div>
    </div>
  );
}
