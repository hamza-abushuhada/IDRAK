"use client";
import { useEffect, useMemo, useState } from "react";
import ReactMarkdown from "react-markdown";
import remarkGfm from "remark-gfm";
import clsx from "clsx";
import { ArrowUpRight, Check, ChevronDown, Compass, Database, Mail, X } from "lucide-react";
import { useLocale, useTx } from "@/i18n";
import { useRouter } from "@/lib/router";
import { highlight } from "@/lib/highlight";
import Chart from "@/components/app/Chart";
import { PALETTE, axisStyle } from "@/components/app/chart-style";
import { LogoMark } from "@/components/Logo";
import { useAssistant, type Block, type ChartSpec, type Msg, type Spot } from "./store";

const SCREENS: Record<string, [string, string]> = {
  "/app": ["Dashboard", "لوحة التحكم"], "/app/dashboard": ["Dashboard", "لوحة التحكم"],
  "/app/sales": ["Sales", "المبيعات"], "/app/products": ["Products", "الأصناف"],
  "/app/reorder": ["Reorder", "الطلبيات"], "/app/suppliers": ["Suppliers", "الموردين"], "/app/sales?tab=whatsapp": ["WhatsApp orders", "طلبات واتساب"],
  "/app/customers": ["Customers", "الزبائن"],
  "/app/insights": ["Money leaks", "وين عم تخسر"], "/app/insights?tab=forecast": ["Forecast", "توقّع الطلب"],
  "/app/insights?tab=branches": ["Branches", "الفروع"], "/app/insights?tab=employees": ["Employees", "الموظفين"],
  "/app/reports": ["Reports", "التقارير"],
  "/app/data": ["Upload files", "رفع الملفات"], "/app/data?tab=connect": ["Connect a system", "ربط نظام"],
  "/app/notifications": ["Notifications", "الإشعارات"], "/app/notifications?tab=rules": ["Alert rules", "قواعد التنبيه"],
  "/app/settings": ["Settings", "الإعدادات"], "/app/settings/team": ["Team", "الفريق"],
  "/app/settings/billing": ["Billing", "الاشتراك"], "/app/settings/audit": ["Activity log", "سجل النشاط"],
  "/app/assistant": ["Idrak Assistant", "مساعد إدراك"], "/app/goals": ["Dashboard", "لوحة التحكم"], "/app/alerts": ["Alert rules", "قواعد التنبيه"],
  "/app/operations": ["Branches", "الفروع"], "/app/operations?tab=employees": ["Employees", "الموظفين"],
  "/app/insights?tab=goals": ["Dashboard", "لوحة التحكم"], "/app/insights?tab=alerts": ["Alert rules", "قواعد التنبيه"],
};
const DETAIL: Record<string, [string, string]> = {
  products: ["Product", "صنف"], customers: ["Customer", "زبون"], suppliers: ["Supplier", "مورد"],
};

const MD = {
  table: ({ children }: { children?: React.ReactNode }) => <div className="idrak-table"><table>{children}</table></div>,
};

function screenName(path: string, ar: boolean): string {
  const p = path.split("?")[0];
  const hit = SCREENS[path] || SCREENS[p];
  if (hit) return ar ? hit[1] : hit[0];
  const d = DETAIL[p.split("/")[2] || ""];
  return d ? (ar ? d[1] : d[0]) : p;
}

function Orb({ size = 64, live = false }: { size?: number; live?: boolean }) {
  return (
    <span className={clsx("idrak-orb relative inline-grid shrink-0 place-items-center rounded-full", live && "is-live")} style={{ width: size, height: size }}>
      <span className="idrak-orb-halo absolute inset-0 rounded-full" />
      <span className="idrak-orb-ring absolute inset-0 rounded-full" />
      <span className="idrak-orb-core absolute rounded-full" style={{ inset: Math.max(2, size * 0.06) }} />
      <LogoMark size={size * 0.56} color="#FFF8EE" className="relative" />
    </span>
  );
}

export function AssistantTurn({ m }: { m: Msg }) {
  const tx = useTx();
  const status = useAssistant((s) => s.status);
  const startedAt = useAssistant((s) => s.startedAt);
  const tools = m.blocks.filter((b) => b.kind === "tool");
  const rest = m.blocks.filter((b) => b.kind !== "tool");
  const hasText = rest.some((b) => b.kind === "text");
  return (
    <div className="idrak-rise mt-5 flex gap-3">
      <div className="pt-0.5"><Orb size={30} live={m.streaming} /></div>
      <div className="min-w-0 flex-1 space-y-3">
        {tools.length > 0 && <Steps blocks={tools} live={!!m.streaming && !hasText} />}
        {rest.map((b, i) => <BlockView key={i} b={b} last={i === rest.length - 1} streaming={!!m.streaming} />)}
        {m.streaming && !hasText && (
          <p className="flex items-center gap-2.5 pt-1 text-[13.5px]">
            <span className="idrak-dots" aria-hidden><i /><i /><i /></span>
            <span className="idrak-shimmer font-medium">{status || tx("Thinking", "عم يفكّر")}</span>
            <Elapsed since={startedAt} />
          </p>
        )}
      </div>
    </div>
  );
}

function Elapsed({ since }: { since: number | null }) {
  const [now, setNow] = useState(() => Date.now());
  useEffect(() => {
    if (!since) return;
    const t = setInterval(() => setNow(Date.now()), 1000);
    return () => clearInterval(t);
  }, [since]);
  if (!since) return null;
  const s = Math.max(0, Math.floor((now - since) / 1000));
  return s >= 3 ? <span className="num text-[11.5px] text-ink-3">{s}s</span> : null;
}

function Steps({ blocks, live }: { blocks: Block[]; live: boolean }) {
  const tx = useTx();
  const [open, setOpen] = useState(false);
  const tools = blocks.flatMap((b) => (b.kind === "tool" ? [b.tool] : []));
  const done = tools.filter((t) => t.done).length;
  const expanded = open || live;
  return (
    <div className="rounded-2xl border border-line bg-paper-2/60">
      <button onClick={() => setOpen((v) => !v)} className="flex w-full items-center gap-2 px-3.5 py-2.5 text-start text-[12.5px] text-ink-3">
        <Database size={13} className="text-terra" />
        <span className="font-medium text-ink-2">{live ? tx("Working on it", "عم يشتغل عليها") : tx(`${done} steps`, `${done} خطوات`)}</span>
        <span className="truncate">· {tools.map((t) => t.label).filter((v, i, a) => a.indexOf(v) === i).join(" · ")}</span>
        <ChevronDown size={14} className={clsx("ms-auto shrink-0 transition", expanded && "rotate-180")} />
      </button>
      {expanded && (
        <ul className="space-y-1.5 border-t border-line px-3.5 py-2.5">
          {tools.map((t) => <StepRow key={t.id} t={t} />)}
        </ul>
      )}
    </div>
  );
}

function StepRow({ t }: { t: Extract<Block, { kind: "tool" }>["tool"] }) {
  const [sql, setSql] = useState(false);
  const arg = t.args ? Object.values(t.args).filter((v) => typeof v === "string" || typeof v === "number").slice(0, 2).join(", ") : "";
  return (
    <li className="idrak-rise text-[12.5px]">
      <div className="flex items-start gap-2">
        <span className={clsx("mt-[3px] grid size-4 shrink-0 place-items-center rounded-full",
          !t.done ? "border-2 border-saffron/40 border-t-saffron idrak-spin" : t.ok ? "bg-olive text-paper" : "bg-danger text-paper")}>
          {t.done && (t.ok ? <Check size={10} strokeWidth={3} /> : <X size={10} strokeWidth={3} />)}
        </span>
        <button onClick={() => t.sql && setSql((v) => !v)} className={clsx("min-w-0 text-start", t.sql ? "cursor-pointer" : "cursor-default")}>
          <span className="font-medium text-ink-2">{t.label}</span>
          {arg && <span className="text-ink-3"> · {String(arg).slice(0, 80)}</span>}
          {t.done && t.summary && <span className="block text-ink-3">{t.summary}</span>}
        </button>
      </div>
      {sql && t.sql && <pre className="ms-6 mt-1.5 max-h-52 overflow-auto rounded-lg bg-cocoa p-2.5 text-[11px] leading-relaxed text-[#E8DCCB]" dir="ltr">{t.sql}</pre>}
    </li>
  );
}

function BlockView({ b, last, streaming }: { b: Block; last: boolean; streaming: boolean }) {
  const tx = useTx();
  const locale = useLocale();
  const router = useRouter();
  if (b.kind === "text") {
    return (
      <div className={clsx("idrak-md text-[15px] leading-[1.75] text-ink", last && streaming && "caret")}>
        <ReactMarkdown remarkPlugins={[remarkGfm]} components={MD}>{b.text}</ReactMarkdown>
      </div>
    );
  }
  if (b.kind === "chart") return <ChatChart spec={b.spec} />;
  if (b.kind === "nav") return <ScreenCard path={b.path} spot={b.spot} />;
  if (b.kind === "highlight") {
    return <p className="flex items-center gap-2 text-[13px] text-ink-2"><Compass size={14} className="text-saffron" />{b.message}</p>;
  }
  if (b.kind === "draft") {
    const d = b.draft;
    return (
      <div className="idrak-rise rounded-2xl border border-line bg-[#FFFCF7] p-4 shadow-[var(--shadow-paper)]">
        <p className="flex items-center gap-2 text-[14px] font-medium text-ink"><Mail size={15} className="text-terra" />{tx("Draft purchase order", "مسودة طلبية")} · {d.supplier}</p>
        {d.items.length > 0 && (
          <ul className="mt-2.5 divide-y divide-line rounded-xl border border-line bg-paper text-[13px]">
            {d.items.map((it) => (
              <li key={it.product_id} className="flex justify-between px-3 py-2">
                <span>{locale === "ar" ? it.product_ar || it.product : it.product}</span><span className="num text-ink-2">× {it.quantity}</span>
              </li>
            ))}
          </ul>
        )}
        {d.note && <p className="mt-2.5 text-[13px] text-ink-3">{d.note}</p>}
        <button onClick={() => router.push(`/${locale}/app/reorder`)}
          className="mt-3 inline-flex items-center gap-1.5 rounded-full bg-ink px-3.5 py-1.5 text-[12.5px] text-paper transition hover:bg-terra">
          {tx("Review & send in Reorder", "راجعها وابعثها من الطلبيات")}<ArrowUpRight size={13} className="rtl:-scale-x-100" />
        </button>
      </div>
    );
  }
  if (b.kind === "refused") return <p className="text-[12px] text-ink-3">{tx("Outside what Idrak can help with", "خارج اللي بيقدر إدراك يساعد فيه")}</p>;
  if (b.kind !== "error") return null;
  return <p className="rounded-xl border border-danger/20 bg-terra-soft/50 px-3 py-2 text-[13px] text-danger">{b.text}</p>;
}

function ScreenCard({ path, spot }: { path: string; spot?: Spot }) {
  const tx = useTx();
  const locale = useLocale();
  const router = useRouter();
  const go = () => {
    router.push(`/${locale}${path === "/app" ? "/app/dashboard" : path}`);
    if (spot) setTimeout(() => highlight(spot.target, spot.message, 9000), 500);
  };
  return (
    <div className="idrak-rise flex items-center gap-3 rounded-2xl border border-line bg-[#FFFCF7] p-3 pe-3.5 shadow-[var(--shadow-paper)]">
      <span className="grid size-10 shrink-0 place-items-center rounded-xl bg-saffron-soft text-terra"><Compass size={18} /></span>
      <div className="min-w-0 flex-1">
        <p className="text-[13.5px] font-medium text-ink">{screenName(path, locale === "ar")}</p>
        <p className="truncate text-[12.5px] text-ink-3">{spot?.message || <span dir="ltr">{path}</span>}</p>
      </div>
      <button onClick={go} className="inline-flex shrink-0 items-center gap-1.5 rounded-full bg-ink px-3.5 py-1.5 text-[12.5px] text-paper transition hover:bg-terra">
        {spot ? tx("Show me", "ورجيني") : tx("Open", "افتح")}<ArrowUpRight size={13} className="rtl:-scale-x-100" />
      </button>
    </div>
  );
}

function ChatChart({ spec }: { spec: ChartSpec }) {
  const option = useMemo(() => {
    if (spec.type === "pie") {
      return {
        color: PALETTE, tooltip: { trigger: "item" }, legend: { bottom: 0, textStyle: { color: "#5A4A3F" } },
        series: [{ type: "pie", radius: ["48%", "72%"], itemStyle: { borderColor: "#FFFCF7", borderWidth: 2 }, data: spec.labels.map((l, i) => ({ name: l, value: spec.series[0]?.values[i] ?? 0 })), label: { show: false } }],
      };
    }
    return {
      tooltip: { trigger: "axis" },
      legend: { show: spec.series.length > 1, textStyle: { color: "#5A4A3F" } },
      grid: { left: 8, right: 8, top: spec.series.length > 1 ? 32 : 12, bottom: 4, containLabel: true },
      xAxis: { type: "category", data: spec.labels, ...axisStyle, axisLabel: { ...axisStyle.axisLabel, interval: 0, rotate: spec.labels.length > 6 ? 30 : 0 } },
      yAxis: { type: "value", ...axisStyle },
      series: spec.series.map((s, i) => ({
        name: s.name, type: spec.type, data: s.values, smooth: true, barMaxWidth: 30, showSymbol: false,
        itemStyle: { color: PALETTE[i % PALETTE.length], borderRadius: spec.type === "bar" ? [6, 6, 0, 0] : 0 },
        areaStyle: spec.type === "line" && spec.series.length === 1 ? { opacity: 0.12 } : undefined,
      })),
    };
  }, [spec]);
  return (
    <div className="idrak-rise rounded-2xl border border-line bg-[#FFFCF7] p-4 shadow-[var(--shadow-paper)]">
      <p className="mb-2 text-[13.5px] font-medium text-ink">{spec.title}</p>
      <Chart option={option} height={240} />
    </div>
  );
}
