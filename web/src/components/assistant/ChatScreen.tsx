"use client";
import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import ReactMarkdown from "react-markdown";
import remarkGfm from "remark-gfm";
import clsx from "clsx";
import {
  ArrowUp, ArrowUpRight, Check, ChevronDown, Compass, Database, History, LineChart, Mail, MessageSquarePlus, Mic, MicOff, PanelLeftClose,
  ShieldCheck, ShoppingBasket, Siren, Square, Trash2, TrendingUp, X,
} from "lucide-react";
import { useLocale, useTx } from "@/i18n";
import { useRouter } from "@/lib/router";
import { api } from "@/lib/api";
import { timeAgo } from "@/lib/format";
import { highlight } from "@/lib/highlight";
import { useSession } from "@/components/app/session";
import Chart, { PALETTE, axisStyle } from "@/components/app/Chart";
import { LogoMark } from "@/components/Logo";
import { useAssistant, type Block, type ChartSpec, type Msg, type SessionRow, type Spot } from "./store";

// `min`: the server refuses these to a cashier, so they are not offered to one.
type Offer = { en: string; ar: string; min?: "accountant" };
const COMMANDS: (Offer & { cmd: string })[] = [
  { cmd: "/report", en: "This week's summary", ar: "ملخص الأسبوع", min: "accountant" },
  { cmd: "/leaks", en: "Where am I losing money?", ar: "وين عم أخسر مصاري؟", min: "accountant" },
  { cmd: "/forecast ", en: "Forecast a product", ar: "توقّع طلب صنف", min: "accountant" },
  { cmd: "/reorder", en: "What should I order now?", ar: "شو لازم أطلب هلأ؟", min: "accountant" },
  { cmd: "/clean", en: "Upload & clean a file", ar: "ارفع ملف ونظّفه", min: "accountant" },
  { cmd: "/goto ", en: "Open a screen", ar: "افتح شاشة" },
  { cmd: "/help", en: "Show commands", ar: "اعرض الأوامر" },
];

const SUGGESTIONS: (Offer & { icon: typeof TrendingUp })[] = [
  { icon: TrendingUp, en: "How did my sales go this week?", ar: "كيف كانت مبيعاتي هالأسبوع؟" },
  { icon: Siren, en: "Where am I losing money?", ar: "وين عم أخسر مصاري؟", min: "accountant" },
  { icon: LineChart, en: "Compare my branches last month with a chart", ar: "قارن فروعي الشهر الماضي وارسم مخطط" },
  { icon: ShoppingBasket, en: "What should I reorder before Ramadan?", ar: "شو لازم أطلب قبل رمضان؟", min: "accountant" },
];
const CASHIER_SUGGESTIONS: typeof SUGGESTIONS = [
  { icon: ShoppingBasket, en: "What sold the most this month?", ar: "شو أكثر إشي انباع هالشهر؟" },
  { icon: Compass, en: "Show me the products running low", ar: "ورجيني الأصناف اللي قرّبت تخلص" },
];

// What to call a screen on the card the user taps. Keys with a "?tab=" are the
// tabs of a merged page; `screenName` tries the full path first and falls back
// to the page itself, so an unknown tab still reads as the right screen.
const SCREENS: Record<string, [string, string]> = {
  "/app": ["Dashboard", "لوحة التحكم"], "/app/data": ["Data hub", "البيانات والتنظيف"], "/app/sales": ["Sales", "المبيعات"],
  "/app/products": ["Products & stock", "الأصناف والمخزون"],
  "/app/products?tab=inventory": ["Inventory", "المخزون"],
  "/app/products?tab=reorder": ["Reorder planner", "مخطط الطلبيات"],
  "/app/products?tab=basket": ["Bought together", "بينباعوا مع بعض"],
  "/app/customers": ["Customers", "الزبائن"],
  "/app/customers?tab=customers": ["Customers", "قائمة الزبائن"],
  "/app/customers?tab=insights": ["Customer insights", "تحليل الزبائن"],
  "/app/suppliers": ["Suppliers", "الموردين"],
  "/app/operations": ["Operations", "العمليات"],
  "/app/operations?tab=branches": ["Branches", "الفروع"],
  "/app/operations?tab=employees": ["Employees", "الموظفين"],
  "/app/insights": ["Insights", "الرؤى والتحليلات"],
  "/app/insights?tab=leaks": ["Money leaks", "وين عم تخسر"],
  "/app/insights?tab=forecast": ["Forecast", "توقّع الطلب"],
  "/app/insights?tab=goals": ["Goals", "الأهداف"],
  "/app/insights?tab=alerts": ["Alerts", "التنبيهات"],
  "/app/reports": ["Reports", "التقارير"], "/app/settings": ["Settings", "الإعدادات"], "/app/settings/team": ["Team", "الفريق"],
  "/app/settings/billing": ["Billing", "الاشتراك"], "/app/settings/audit": ["Audit log", "سجل التدقيق"],
  "/app/settings/compliance": ["Compliance", "الامتثال"],
};
const DETAIL: Record<string, [string, string]> = {
  products: ["Product", "صنف"], customers: ["Customer", "زبون"], suppliers: ["Supplier", "مورد"],
};

const MD = {
  table: ({ children }: { children?: React.ReactNode }) => <div className="idrak-table"><table>{children}</table></div>,
};

function screenName(path: string, ar: boolean): string {
  const p = path.split("?")[0];
  // A merged page's tab is named by its own entry; without one, the page's.
  const hit = SCREENS[path] || SCREENS[p];
  if (hit) return ar ? hit[1] : hit[0];
  const d = DETAIL[p.split("/")[2] || ""];
  return d ? (ar ? d[1] : d[0]) : p;
}

export default function ChatScreen() {
  const tx = useTx();
  const locale = useLocale();
  const ar = locale === "ar";
  const { me, org } = useSession();
  const msgs = useAssistant((s) => s.msgs);
  const busy = useAssistant((s) => s.busy);
  const pending = useAssistant((s) => s.pending);
  const send = useAssistant((s) => s.send);
  const stop = useAssistant((s) => s.stop);
  const reset = useAssistant((s) => s.reset);
  const takePending = useAssistant((s) => s.takePending);
  const [input, setInput] = useState("");
  const [rail, setRail] = useState(false);
  const scrollRef = useRef<HTMLDivElement>(null);
  const inputRef = useRef<HTMLTextAreaElement>(null);
  const stick = useRef(true);

  const opts = useMemo(() => ({
    locale,
    thinking: tx("Thinking", "عم يفكّر"),
    network: tx("Can't reach the Idrak server.", "ما قدرنا نوصل لسيرفر إدراك."),
  }), [locale, tx]);

  const submit = useCallback((text: string) => {
    if (!text.trim() || useAssistant.getState().busy) return;
    setInput("");
    stick.current = true;
    send(text, opts);
  }, [send, opts]);

  useEffect(() => {
    if (pending && !busy) { const q = takePending(); if (q) { stick.current = true; send(q, opts); } }
  }, [pending, busy, takePending, send, opts]);

  useEffect(() => { inputRef.current?.focus(); }, []);

  useEffect(() => {
    const el = scrollRef.current;
    if (!el) return;
    if (msgs.length === 0) el.scrollTo({ top: 0 });
    else if (stick.current) el.scrollTo({ top: el.scrollHeight, behavior: "smooth" });
  }, [msgs]);

  useEffect(() => {
    const onKey = (e: KeyboardEvent) => { if (e.key === "Escape" && useAssistant.getState().busy) stop(tx("Stopped", "تم الإيقاف")); };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [stop, tx]);

  const onScroll = () => {
    const el = scrollRef.current;
    if (el) stick.current = el.scrollHeight - el.scrollTop - el.clientHeight < 120;
  };

  const firstName = (me?.full_name || "").split(" ")[0];
  const orgName = org ? (ar ? org.name_ar || org.name : org.name) : "";
  const empty = msgs.length === 0;

  return (
    <div className="flex h-[calc(100dvh-4rem)] min-h-0 bg-paper" dir={ar ? "rtl" : "ltr"}>
      <HistoryRail open={rail} onClose={() => setRail(false)} />

      <section className="relative flex min-w-0 flex-1 flex-col">
        <div className="flex h-14 shrink-0 items-center gap-2 px-4 sm:px-6">
          <button onClick={() => setRail(true)} className="grid size-9 place-items-center rounded-full text-ink-2 hover:bg-sand lg:hidden" title={tx("History", "السجل")}>
            <History size={17} />
          </button>
          <div className="flex min-w-0 items-center gap-2.5">
            <Orb size={26} live={busy} />
            <div className="min-w-0 leading-tight">
              <p className="text-[14px] font-semibold text-ink">{tx("Idrak AI", "إدراك الذكي")}</p>
              <p className="truncate text-[11.5px] text-ink-3">{orgName}</p>
            </div>
          </div>
          {!empty && (
            <button onClick={() => { reset(); inputRef.current?.focus(); }} disabled={busy}
              className="ms-auto flex h-9 items-center gap-1.5 rounded-full border border-line bg-[#FFFCF7] px-3.5 text-[13px] text-ink-2 transition hover:border-sand-2 hover:text-ink disabled:opacity-50">
              <MessageSquarePlus size={15} />{tx("New chat", "محادثة جديدة")}
            </button>
          )}
        </div>

        <div ref={scrollRef} onScroll={onScroll} className="min-h-0 flex-1 overflow-y-auto">
          {empty ? (
            <Welcome name={firstName} onPick={submit} />
          ) : (
            <div className="mx-auto w-full max-w-3xl px-4 pb-10 pt-4 sm:px-6">
              {msgs.map((m) => (m.role === "user" ? <UserBubble key={m.id} text={m.text || ""} /> : <AssistantTurn key={m.id} m={m} />))}
            </div>
          )}
        </div>

        <Composer value={input} onChange={setInput} onSend={() => submit(input)} inputRef={inputRef} />
      </section>
    </div>
  );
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

function Welcome({ name, onPick }: { name: string; onPick: (q: string) => void }) {
  const tx = useTx();
  const { can } = useSession();
  const finance = can("accountant");
  const suggestions = finance ? SUGGESTIONS : [...SUGGESTIONS.filter((s) => !s.min), ...CASHIER_SUGGESTIONS];
  return (
    <div className="mx-auto flex min-h-full w-full max-w-3xl flex-col items-center justify-center px-5 py-10 text-center">
      <div className="idrak-rise"><Orb size={68} /></div>
      <h1 className="idrak-rise mt-6 font-serif text-[26px] leading-tight text-ink sm:mt-7 sm:text-[38px]" style={{ animationDelay: "80ms" }}>
        {name ? tx(`Hi ${name}, what do you want to know?`, `أهلين ${name}، شو حابب تعرف؟`) : tx("What do you want to know?", "شو حابب تعرف؟")}
      </h1>
      <p className="idrak-rise mt-3 max-w-lg text-[13.5px] leading-relaxed text-ink-3 sm:text-[14.5px]" style={{ animationDelay: "140ms" }}>
        {!finance ? tx("Ask about sales, stock or customers. I can show you where things are in the app.",
          "اسألني عن المبيعات أو المخزون أو الزبائن، وبقدر أورجيك وين الأشياء بالتطبيق.")
          : tx("Ask about sales, stock, customers or money leaks. I read your shop's data and can show you where things are in the app.",
          "اسألني عن المبيعات، المخزون، الزبائن أو الخسائر. بقرأ بيانات محلّك وبقدر أورجيك وين الأشياء بالتطبيق.")}
      </p>
      <div className="mt-7 grid w-full gap-2 sm:mt-9 sm:grid-cols-2 sm:gap-2.5">
        {suggestions.map((s, i) => (
          <button key={s.en} onClick={() => onPick(tx(s.en, s.ar))}
            className="idrak-rise group flex items-center gap-3 rounded-2xl border border-line bg-[#FFFCF7] px-3.5 py-2.5 text-start text-[13.5px] sm:px-4 sm:py-3.5 sm:text-[14px] text-ink-2 shadow-[var(--shadow-paper)] transition duration-300 hover:-translate-y-0.5 hover:border-terra/40 hover:text-ink hover:shadow-[var(--shadow-lift)]"
            style={{ animationDelay: `${200 + i * 70}ms` }}>
            <span className="grid size-9 shrink-0 place-items-center rounded-xl bg-sand text-terra transition group-hover:bg-terra group-hover:text-paper"><s.icon size={17} /></span>
            <span className="min-w-0 flex-1">{tx(s.en, s.ar)}</span>
            <ArrowUpRight size={15} className="shrink-0 text-ink-3 opacity-0 transition group-hover:opacity-100 rtl:-scale-x-100" />
          </button>
        ))}
      </div>
    </div>
  );
}

function UserBubble({ text }: { text: string }) {
  return (
    <div className="idrak-rise mt-6 flex justify-end first:mt-2">
      <div dir="auto" className="max-w-[85%] whitespace-pre-wrap rounded-[20px] rounded-ee-md bg-ink px-4 py-2.5 text-[14.5px] leading-relaxed text-paper">{text}</div>
    </div>
  );
}

function AssistantTurn({ m }: { m: Msg }) {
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
        <button onClick={() => router.push(`/${locale}/app/products?tab=reorder`)}
          className="mt-3 inline-flex items-center gap-1.5 rounded-full bg-ink px-3.5 py-1.5 text-[12.5px] text-paper transition hover:bg-terra">
          {tx("Review & send in the reorder planner", "راجعها وابعثها من مخطط الطلبيات")}<ArrowUpRight size={13} className="rtl:-scale-x-100" />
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
    router.push(`/${locale}${path}`);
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

function Composer({ value, onChange, onSend, inputRef }: {
  value: string; onChange: (v: string) => void; onSend: () => void; inputRef: React.RefObject<HTMLTextAreaElement | null>;
}) {
  const tx = useTx();
  const locale = useLocale();
  const busy = useAssistant((s) => s.busy);
  const stop = useAssistant((s) => s.stop);
  const { can } = useSession();
  const [listening, setListening] = useState(false);
  const recRef = useRef<any>(null);
  const showCmds = value.startsWith("/") && !value.includes(" ");
  const cmds = COMMANDS.filter((c) => (!c.min || can(c.min)) && c.cmd.startsWith(value.trim() || "/"));

  function toggleVoice() {
    const SR = (window as any).SpeechRecognition || (window as any).webkitSpeechRecognition;
    if (!SR) { alert(tx("Voice input isn't supported in this browser (try Chrome or Edge).", "الإدخال الصوتي مش مدعوم بهالمتصفح (جرّب كروم أو إيدج).")); return; }
    if (listening) { recRef.current?.stop(); return; }
    const rec = new SR();
    rec.lang = locale === "ar" ? "ar-JO" : "en-US";
    rec.interimResults = true;
    rec.onresult = (ev: any) => onChange(Array.from(ev.results).map((r: any) => r[0].transcript).join(""));
    rec.onend = () => setListening(false);
    rec.start();
    recRef.current = rec;
    setListening(true);
  }

  return (
    <div className="shrink-0 px-4 pb-4 sm:px-6">
      <div className="relative mx-auto w-full max-w-3xl">
        {showCmds && cmds.length > 0 && (
          <div className="idrak-rise absolute bottom-full start-0 end-0 mb-2 overflow-hidden rounded-2xl border border-line bg-paper p-1.5 shadow-[var(--shadow-lift)]">
            {cmds.map((c) => (
              <button key={c.cmd} onClick={() => { onChange(c.cmd); inputRef.current?.focus(); }}
                className="flex w-full items-center gap-3 rounded-xl px-3 py-2 text-start text-[13px] hover:bg-sand">
                <span className="num w-24 text-terra" dir="ltr">{c.cmd.trim()}</span><span className="text-ink-2">{tx(c.en, c.ar)}</span>
              </button>
            ))}
          </div>
        )}
        <div className={clsx("flex items-end gap-2 rounded-[26px] border bg-[#FFFCF7] p-2 ps-4 shadow-[var(--shadow-lift)] transition",
          busy ? "border-line" : "border-sand-2 focus-within:border-terra/50")}>
          <textarea ref={inputRef} value={value} rows={1}
            onChange={(e) => onChange(e.target.value)}
            onKeyDown={(e) => {
              if (e.key === "Enter" && !e.shiftKey) {
                e.preventDefault();
                if (showCmds && cmds[0] && value.trim() !== cmds[0].cmd.trim()) { onChange(cmds[0].cmd); return; }
                onSend();
              }
              if (e.key === "Tab" && showCmds && cmds[0]) { e.preventDefault(); onChange(cmds[0].cmd); }
            }}
            placeholder={listening ? tx("Listening…", "عم يسمعك…") : tx("Ask Idrak about your business…", "اسأل إدراك عن شغلك…")}
            className="max-h-40 min-h-[26px] flex-1 resize-none self-center bg-transparent py-1.5 text-[15px] text-ink outline-none placeholder:text-ink-3"
            style={{ fieldSizing: "content" } as React.CSSProperties} />
          <button onClick={toggleVoice} title={tx("Speak", "تحدّث")}
            className={clsx("grid size-10 shrink-0 place-items-center rounded-full transition", listening ? "bg-terra-soft text-terra" : "text-ink-3 hover:bg-sand hover:text-ink")}>
            {listening ? <MicOff size={18} /> : <Mic size={18} />}
          </button>
          {busy ? (
            <button onClick={() => stop(tx("Stopped", "تم الإيقاف"))} title={tx("Stop (Esc)", "إيقاف (Esc)")}
              className="grid size-10 shrink-0 place-items-center rounded-full bg-ink text-paper transition hover:bg-terra">
              <Square size={13} fill="currentColor" />
            </button>
          ) : (
            <button onClick={onSend} disabled={!value.trim()} title="Enter"
              className="grid size-10 shrink-0 place-items-center rounded-full bg-terra text-paper transition hover:bg-terra-2 disabled:bg-sand-2 disabled:text-paper">
              <ArrowUp size={18} />
            </button>
          )}
        </div>
        <p className="mt-2 flex items-center justify-center gap-1.5 text-[11.5px] text-ink-3">
          <ShieldCheck size={12} />{tx("Idrak only reads your data and only answers about your business. / for commands.", "إدراك بيقرأ بياناتك بس وما بيجاوب إلا عن شغلك. / للأوامر.")}
        </p>
      </div>
    </div>
  );
}

function HistoryRail({ open, onClose }: { open: boolean; onClose: () => void }) {
  const tx = useTx();
  const locale = useLocale();
  const version = useAssistant((s) => s.historyVersion);
  const current = useAssistant((s) => s.sessionId);
  const busy = useAssistant((s) => s.busy);
  const load = useAssistant((s) => s.load);
  const reset = useAssistant((s) => s.reset);
  const [rows, setRows] = useState<SessionRow[] | null>(null);
  const [gone, setGone] = useState<string[]>([]);

  useEffect(() => {
    let live = true;
    api<SessionRow[]>("/assistant/sessions").then((r) => { if (live) setRows(r); }).catch(() => { if (live) setRows([]); });
    return () => { live = false; };
  }, [version]);

  const remove = async (id: string) => {
    setGone((g) => [...g, id]);
    if (id === current) reset();
    await api(`/assistant/sessions/${id}`, { method: "DELETE" }).catch(() => setGone((g) => g.filter((x) => x !== id)));
  };

  const list = (rows || []).filter((r) => !gone.includes(r.id));
  const body = (
    <div className="flex h-full flex-col">
      <div className="flex items-center gap-2 p-3">
        <button onClick={() => { reset(); onClose(); }} disabled={busy}
          className="flex h-10 flex-1 items-center justify-center gap-2 rounded-xl bg-ink text-[13.5px] text-paper transition hover:bg-terra disabled:opacity-50">
          <MessageSquarePlus size={16} />{tx("New chat", "محادثة جديدة")}
        </button>
        <button onClick={onClose} className="grid size-10 place-items-center rounded-xl text-ink-3 hover:bg-sand lg:hidden"><PanelLeftClose size={17} className="rtl:-scale-x-100" /></button>
      </div>
      <p className="px-4 pb-1.5 pt-2 text-[11px] font-medium uppercase tracking-[.12em] text-ink-3">{tx("Recent", "الأخيرة")}</p>
      <div className="min-h-0 flex-1 overflow-y-auto px-2 pb-3">
        {!rows && [0, 1, 2, 3].map((i) => <div key={i} className="mx-2 my-2 h-9 animate-pulse rounded-lg bg-sand/70" />)}
        {rows && list.length === 0 && <p className="px-3 py-4 text-[13px] text-ink-3">{tx("Your chats will show up here.", "محادثاتك رح تظهر هون.")}</p>}
        {list.map((r) => (
          <div key={r.id} className={clsx("group relative flex items-center rounded-xl transition", r.id === current ? "bg-sand" : "hover:bg-sand/60")}>
            <button onClick={() => { load(r.id); onClose(); }} disabled={busy} className="min-w-0 flex-1 px-3 py-2 text-start disabled:opacity-60">
              <span dir="auto" className="block truncate text-start text-[13.5px] text-ink">{r.title}</span>
              <span className="block text-[11px] text-ink-3">{timeAgo(r.updated_at, locale === "ar" ? "ar" : "en")}</span>
            </button>
            <button onClick={() => remove(r.id)} title={tx("Delete", "احذف")}
              className="me-1.5 grid size-7 shrink-0 place-items-center rounded-lg text-ink-3 opacity-0 transition hover:bg-paper hover:text-danger group-hover:opacity-100">
              <Trash2 size={14} />
            </button>
          </div>
        ))}
      </div>
    </div>
  );
  return (
    <>
      <aside className="hidden w-[270px] shrink-0 border-e border-line bg-paper-2/50 lg:block">{body}</aside>
      {open && (
        <div className="fixed inset-0 z-50 lg:hidden">
          <div className="absolute inset-0 bg-ink/30" onClick={onClose} />
          <aside className="idrak-slide absolute inset-y-0 start-0 w-[290px] bg-paper shadow-xl">{body}</aside>
        </div>
      )}
    </>
  );
}
