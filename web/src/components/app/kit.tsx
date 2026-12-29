"use client";
import { useRef } from "react";
import clsx from "clsx";
import Link from "next/link";
import { ArrowDownRight, ArrowUpRight, ChevronLeft, ChevronRight } from "lucide-react";
import { useLocale, useTx } from "@/i18n";
import { jd, num } from "@/lib/format";
import type { Paging } from "@/lib/usePaged";
import { Card, Skeleton } from "@/components/ui";

export function PageHeader({ title, meta, actions }: { title: React.ReactNode; meta?: React.ReactNode; actions?: React.ReactNode }) {
  return (
    <div className="mb-6 flex flex-wrap items-center justify-between gap-4">
      <div className="min-w-0">
        <h1 className="font-serif text-[28px] leading-tight text-ink sm:text-[32px]">{title}</h1>
        {meta && <div className="mt-1.5 text-[14px] text-ink-2">{meta}</div>}
      </div>
      <div className="flex flex-wrap items-center gap-2 empty:hidden"><div id="page-tools" className="no-print flex items-center gap-2 empty:hidden" />{actions}</div>
    </div>
  );
}

export function Money({ v, compact, decimals, className }: { v: number | null | undefined; compact?: boolean; decimals?: number; className?: string }) {
  const locale = useLocale();
  return <span className={clsx("num whitespace-nowrap", className)}>{jd(v, locale, { compact, decimals })}</span>;
}

export function Delta({ v, inverse, className }: { v: number | null | undefined; inverse?: boolean; className?: string }) {
  if (v === null || v === undefined) return <span className={clsx("text-ink-3 text-xs", className)}>—</span>;
  const good = inverse ? v < 0 : v >= 0;
  const Icon = v >= 0 ? ArrowUpRight : ArrowDownRight;
  return (
    <span className={clsx("num inline-flex items-center gap-0.5 text-[12px] font-medium", good ? "text-olive" : "text-danger", className)}>
      <Icon size={13} />{Math.abs(v).toFixed(1)}%
    </span>
  );
}

export function Stat({ label, value, delta, hint, id, inverse, tone }: { label: React.ReactNode; value: React.ReactNode; delta?: number | null; hint?: React.ReactNode; id?: string; inverse?: boolean; tone?: "terra" | "olive" | "saffron" }) {
  return (
    <Card data-basira={id} className="@container relative overflow-hidden px-5 py-4">
      {tone && <span className={clsx("absolute inset-y-0 start-0 w-1", tone === "terra" ? "bg-terra" : tone === "olive" ? "bg-olive" : "bg-saffron")} />}
      <p className="text-[12.5px] text-ink-3">{label}</p>
      <div className="mt-1.5 flex flex-wrap items-baseline gap-x-2 gap-y-1">
        <span className={clsx("min-w-0 font-serif text-ink", typeof value === "string" && value.length > 14 ? "text-[19px] leading-snug" : "text-[length:clamp(16px,17cqw,26px)] leading-none whitespace-nowrap")}>{value}</span>
        {delta !== undefined && <Delta v={delta} inverse={inverse} />}
      </div>
      {hint && <p className="mt-1.5 text-[12px] text-ink-3">{hint}</p>}
    </Card>
  );
}

/** `hint`: the lines of small print the loaded card will have, so the page below doesn't slide when it arrives. */
export function StatSkeleton({ hint = 0 }: { hint?: number }) {
  return (
    <Card className="px-5 py-4">
      <Skeleton className="h-3 w-20" /><Skeleton className="mt-3 h-7 w-28" />
      {Array.from({ length: hint }).map((_, i) => <Skeleton key={i} className={clsx("mt-1.5 h-3", i ? "w-20" : "w-32 max-w-full")} />)}
    </Card>
  );
}

export function Section({ title, subtitle, action, children, id, className, bodyClass }: { title: React.ReactNode; subtitle?: React.ReactNode; action?: React.ReactNode; children: React.ReactNode; id?: string; className?: string; bodyClass?: string }) {
  return (
    <Card data-basira={id} className={clsx("min-w-0", className)}>
      <div className="flex items-start justify-between gap-3 border-b border-line/70 px-5 py-3.5">
        <div className="min-w-0">
          <h3 className="font-serif text-[16.5px] text-ink">{title}</h3>
          {subtitle && <p className="mt-0.5 text-[12.5px] text-ink-3">{subtitle}</p>}
        </div>
        {action}
      </div>
      <div className={clsx(!bodyClass?.startsWith("p-") && "p-5", bodyClass)}>{children}</div>
    </Card>
  );
}

export type Col<T> = { key: string; label: React.ReactNode; render?: (row: T, i: number) => React.ReactNode; className?: string };
export function Table<T extends Record<string, any>>({ rows, cols, onRow, empty, id, dense, rowKey, highlightRow }: {
  rows: T[] | undefined; cols: Col<T>[]; onRow?: (r: T) => void; empty?: React.ReactNode; id?: string; dense?: boolean; rowKey?: (r: T, i: number) => string; highlightRow?: (r: T) => boolean;
}) {
  if (!rows) {
    return <div className="space-y-2 p-4">{Array.from({ length: 6 }).map((_, i) => <Skeleton key={i} className="h-8 w-full" />)}</div>;
  }
  if (!rows.length) return <div className="px-6 py-12 text-center text-sm text-ink-3">{empty || "—"}</div>;
  return (
    <div data-basira={id} className="overflow-x-auto">
      <table className="idrak-cells w-full border-collapse text-[13.5px]">
        <thead>
          <tr className="border-b border-line text-ink-3">
            {cols.map((c) => (
              <th key={c.key} className={clsx("whitespace-nowrap px-4 py-2.5 text-[12px] font-medium", c.className)}>{c.label}</th>
            ))}
          </tr>
        </thead>
        <tbody>
          {rows.map((r, i) => (
            <tr key={rowKey ? rowKey(r, i) : (r.id ?? i)} onClick={onRow ? () => onRow(r) : undefined}
              className={clsx("border-b border-line/60 last:border-0", onRow && "cursor-pointer hover:bg-paper-2", highlightRow?.(r) && "bg-saffron-soft/50")}>
              {cols.map((c) => (
                <td key={c.key} className={clsx(dense ? "px-4 py-2" : "px-4 py-3", "align-middle", c.className)}>
                  {c.render ? c.render(r, i) : (r[c.key] ?? "—")}
                </td>
              ))}
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  );
}

export function Pager({ total, offset, size, onChange, busy, className }: Paging & { className?: string }) {
  const tx = useTx();
  const box = useRef<HTMLElement>(null);
  if (total <= size) return null;
  const pages = Math.ceil(total / size);
  const page = Math.floor(offset / size) + 1;
  const go = (p: number) => {
    onChange((p - 1) * size);
    const list = box.current?.parentElement;
    if (list && list.getBoundingClientRect().top < 0) list.scrollIntoView({ block: "start" });
  };
  const arrow = "grid size-9 place-items-center rounded-full border border-line bg-paper text-ink-2 transition hover:border-sand-2 hover:bg-sand hover:text-ink disabled:pointer-events-none disabled:opacity-40";
  return (
    <nav ref={box} data-basira="pager" aria-label={tx("Pages", "الصفحات")} aria-busy={busy}
      className={clsx("no-print flex flex-wrap items-center justify-between gap-3 border-t border-line px-4 py-3 text-[13px] text-ink-3", className)}>
      <span><bdi dir="ltr" className="num">{num(offset + 1)}–{num(Math.min(offset + size, total))}</bdi> {tx("of", "من")} <span className="num">{num(total)}</span></span>
      <div className="flex items-center gap-2">
        <button type="button" className={arrow} disabled={page <= 1} onClick={() => go(page - 1)} aria-label={tx("Previous page", "الصفحة السابقة")}>
          <ChevronLeft size={16} className="rtl:rotate-180" />
        </button>
        <span className={clsx("num min-w-20 text-center text-ink-2", busy && "animate-pulse")} aria-live="polite">{tx(`Page ${num(page)} of ${num(pages)}`, `صفحة ${num(page)} من ${num(pages)}`)}</span>
        <button type="button" className={arrow} disabled={page >= pages} onClick={() => go(page + 1)} aria-label={tx("Next page", "الصفحة التالية")}>
          <ChevronRight size={16} className="rtl:rotate-180" />
        </button>
      </div>
    </nav>
  );
}

export function LinkCell({ href, children }: { href: string; children: React.ReactNode }) {
  return <Link href={href} className="font-medium text-ink underline-offset-4 hover:text-terra hover:underline">{children}</Link>;
}

export function N({ v, d = 0 }: { v: number | null | undefined; d?: number }) {
  return <span className="num">{num(v, d)}</span>;
}

export function useName() {
  const locale = useLocale();
  return (en?: string | null, ar?: string | null) => (locale === "ar" ? ar || en : en || ar) || "—";
}

export function ErrorBox({ error, retry }: { error: unknown; retry?: () => void }) {
  const tx = useTx();
  const msg = error instanceof Error ? error.message : String(error);
  const friendly = msg === "network"
    ? tx("The server is taking a moment. Nothing was lost — try again in a few seconds.",
         "السيرفر مشغول شوي. ما ضاع إشي — جرّب بعد ثواني.")
    : msg;
  return (
    <Card className="border-danger/30 px-6 py-8 text-center">
      <p className="font-serif text-lg text-ink">{tx("Couldn't load this", "ما قدرنا نحمّل هالصفحة")}</p>
      <p className="mt-1 text-sm text-ink-3">{friendly}</p>
      {retry && <button onClick={retry} className="mt-4 text-sm text-terra underline">{tx("Try again", "جرّب مرة ثانية")}</button>}
    </Card>
  );
}
