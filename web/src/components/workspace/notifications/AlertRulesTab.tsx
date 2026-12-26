"use client";
import { useState } from "react";
import Link from "next/link";
import clsx from "clsx";
import { BellRing, Mail, Play, Smartphone, Trash2 } from "lucide-react";
import { useLocale, useTx } from "@/i18n";
import { useApiMutation, useApiQuery } from "@/lib/useApi";
import { jd, num, timeAgo } from "@/lib/format";
import { toast } from "@/components/ui/toast";
import { ErrorBox, Section } from "@/components/app/kit";
import { useSession } from "@/components/app/session";
import { WhatsAppIcon } from "@/components/app/WhatsApp";
import { waNumber } from "@/lib/whatsapp";
import { Badge, Button, Card, Empty, Field, Input, Select, Skeleton } from "@/components/ui";
import type { AlertMetric, AlertRule } from "@/components/insights/types";

const METRICS: Record<AlertMetric, { en: string; ar: string; unitEn: string; unitAr: string; op: ">" | "<"; thr: number; nameEn: string; nameAr: string; money?: boolean; pct?: boolean }> = {
  stock_below_reorder: { en: "Items at or below reorder level", ar: "أصناف وصلت حد إعادة الطلب", unitEn: "items", unitAr: "صنف", op: ">", thr: 5, nameEn: "Items running low", nameAr: "أصناف قرّبت تخلص" },
  daily_sales_drop_pct: { en: "Yesterday's sales drop vs 4-week average", ar: "نزول مبيعات مبارح عن متوسط 4 أسابيع", unitEn: "%", unitAr: "%", op: ">", thr: 20, nameEn: "Sales dropped sharply", nameAr: "المبيعات نزلت كثير", pct: true },
  discount_rate_pct: { en: "Discounts as % of sales (last 7 days)", ar: "الخصومات كنسبة من المبيعات (آخر 7 أيام)", unitEn: "%", unitAr: "%", op: ">", thr: 5, nameEn: "Discounts too high", nameAr: "الخصومات عالية", pct: true },
  expiring_items: { en: "Batches expiring within 7 days", ar: "دفعات بتنتهي خلال 7 أيام", unitEn: "batches", unitAr: "دفعة", op: ">", thr: 0, nameEn: "Stock about to expire", nameAr: "بضاعة قربت تنتهي" },
  revenue_below: { en: "Yesterday's net sales, before tax (JD)", ar: "صافي مبيعات مبارح قبل الضريبة (د.أ)", unitEn: "JD", unitAr: "د.أ", op: "<", thr: 1000, nameEn: "Slow sales day", nameAr: "يوم مبيعات ضعيف", money: true },
};

export default function AlertsTab() {
  const tx = useTx();
  const locale = useLocale();
  const { can } = useSession();
  const allowed = can("manager");
  const q = useApiQuery<AlertRule[]>("/alerts");
  const rules = q.data;
  const run = useApiMutation<undefined, { fired: AlertRule[] }>("POST", `/alerts/run?locale=${locale}`, {
    invalidate: ["/alerts", "/notifications"],
    errorTitle: tx("Couldn't run the checks", "ما قدرنا نفحص"),
    onSuccess: (r) => {
      const n = r.fired?.length || 0;
      const emails = r.fired?.filter((f) => f.sent?.email).length || 0;
      const chats = r.fired?.filter((f) => f.sent?.whatsapp).length || 0;
      const missed = r.fired?.some((f) => f.sent?.whatsapp === false || f.sent?.email === false);
      toast(n ? tx(`${n} ${n === 1 ? "alert" : "alerts"} fired`, `${n} تنبيه اشتغل`) : tx("All clear", "كل إشي تمام"),
        n ? tx(`Added to your notifications${emails ? `; ${emails} sent by email` : ""}${chats ? `; ${chats} sent by WhatsApp` : ""}.${missed ? " Some messages did not go out." : ""}`, `انضافوا للإشعارات${emails ? `، و${emails} انبعتوا بالإيميل` : ""}${chats ? `، و${chats} بواتساب` : ""}.${missed ? " في رسائل ما انبعتت." : ""}`) : tx("No rule crossed its threshold.", "ولا قاعدة تعدّت الحد."), n ? "info" : "ok");
    },
  });
  const noPerm = tx("Only a manager or the owner can change alerts", "بس المدير أو صاحب المحل بيقدر يعدّل التنبيهات");

  return (
    <div>
      <div className="mb-5 flex flex-wrap items-start justify-between gap-3">
        <div className="flex flex-wrap items-center gap-2">
          <span title={!allowed ? noPerm : undefined} className="inline-flex">
            <Button data-basira="run-alerts" variant="secondary" loading={run.isPending} disabled={!allowed} onClick={() => run.mutate(undefined)}>
              <Play size={14} />{tx("Check now", "افحص هلأ")}
            </Button>
          </span>
        </div>
      </div>
      {q.error ? <ErrorBox error={q.error} retry={() => q.refetch()} /> : (
        <div className="grid gap-5 lg:grid-cols-3">
          <div data-basira="alerts-list" className="min-w-0 space-y-3 lg:col-span-2">
            {!rules ? [0, 1, 2].map((i) => <Card key={i} className="p-5"><Skeleton className="h-5 w-48" /><Skeleton className="mt-3 h-4 w-72 max-w-full" /></Card>) :
              !rules.length ? <Card><Empty icon={<BellRing size={22} />} title={tx("No alert rules yet", "ما في تنبيهات لسّا")} body={tx("Start with “Items running low” — it's the one shop owners use most.", "ابدأ بـ«أصناف قرّبت تخلص» — هو أكثر واحد بيستعملوه أصحاب المحلات.")} /></Card> :
                rules.map((r) => <RuleCard key={r.id} r={r} allowed={allowed} noPerm={noPerm} locale={locale} />)}
          </div>
          <NewAlert allowed={allowed} noPerm={noPerm} />
        </div>
      )}
    </div>
  );
}

function fmtVal(m: AlertMetric, v: number | null | undefined, locale: "ar" | "en") {
  if (v === null || v === undefined) return "—";
  const meta = METRICS[m];
  if (meta?.money) return jd(v, locale, { decimals: 0 });
  if (meta?.pct) return `${num(v, 1)}%`;
  return num(v);
}

function RuleCard({ r, allowed, noPerm, locale }: { r: AlertRule; allowed: boolean; noPerm: string; locale: "ar" | "en" }) {
  const tx = useTx();
  const [confirm, setConfirm] = useState(false);
  const meta = METRICS[r.metric];
  const toggle = useApiMutation<{ is_active: boolean }>("PATCH", `/alerts/${r.id}`, { invalidate: ["/alerts"], errorTitle: tx("Couldn't update", "ما قدرنا نعدّل") });
  const del = useApiMutation<undefined>("DELETE", `/alerts/${r.id}`, {
    invalidate: ["/alerts"], errorTitle: tx("Couldn't delete", "ما قدرنا نحذف"),
    onSuccess: () => toast(tx("Alert deleted", "انحذف التنبيه")),
  });
  const active = toggle.variables && (toggle.isPending || toggle.isSuccess) ? toggle.variables.is_active : r.is_active;
  return (
    <Card className={clsx("p-5", !active && "opacity-70")}>
      <div className="flex flex-wrap items-start gap-3">
        <div className="min-w-0 flex-1">
          <p className="flex flex-wrap items-center gap-2">
            <span className="font-serif text-[16.5px] text-ink">{r.name}</span>
            {active && r.triggered && <Badge tone="danger">{tx("Triggered now", "شغّال هلأ")}</Badge>}
            {active && !r.triggered && <Badge tone="olive">{tx("OK", "تمام")}</Badge>}
            {!active && <Badge>{tx("Paused", "موقوف")}</Badge>}
          </p>
          <p className="mt-1 text-[13px] text-ink-2">{meta ? tx(meta.en, meta.ar) : r.metric} <span className="num">{r.operator === ">" ? tx("above", "أكثر من") : tx("below", "أقل من")} {fmtVal(r.metric, r.threshold, locale)}</span></p>
          <p className="mt-2 flex flex-wrap items-center gap-x-4 gap-y-1 text-[12px] text-ink-3">
            <span>{tx("Now:", "هلأ:")} <span className={clsx("num font-medium", r.triggered ? "text-danger" : "text-ink")}>{fmtVal(r.metric, r.current, locale)}</span></span>
            <span className="inline-flex items-center gap-1.5"><Smartphone size={12} />{r.channel.includes("email") && <Mail size={12} />}{r.channel.includes("whatsapp") && <WhatsAppIcon size={12} />}{[tx("App", "التطبيق"), r.channel.includes("email") && tx("email", "إيميل"), r.channel.includes("whatsapp") && tx("WhatsApp", "واتساب")].filter(Boolean).join(" + ")}</span>
            <span>{r.last_triggered_at ? tx(`Last fired ${timeAgo(r.last_triggered_at, locale)}`, `آخر مرة ${timeAgo(r.last_triggered_at, locale)}`) : tx("Never fired", "ما اشتغل ولا مرة")}</span>
          </p>
        </div>
        <div className="flex items-center gap-2" title={!allowed ? noPerm : undefined}>
          <button role="switch" aria-checked={active} disabled={!allowed || toggle.isPending} onClick={() => toggle.mutate({ is_active: !active })}
            aria-label={tx("Active", "مفعّل")}
            className={clsx("relative h-6 w-11 shrink-0 rounded-full transition-colors disabled:opacity-50", active ? "bg-olive" : "bg-sand-2")}>
            <span className={clsx("absolute top-0.5 size-5 rounded-full bg-paper shadow transition-[inset-inline-start]", active ? "start-[22px]" : "start-0.5")} />
          </button>
          {confirm ? (
            <>
              <Button size="sm" variant="ghost" onClick={() => setConfirm(false)}>{tx("Keep", "خلّيه")}</Button>
              <Button size="sm" variant="danger" loading={del.isPending} onClick={() => del.mutate(undefined)}>{tx("Delete", "احذف")}</Button>
            </>
          ) : (
            <button disabled={!allowed} onClick={() => setConfirm(true)} className="grid size-8 place-items-center rounded-full text-ink-3 hover:bg-sand hover:text-danger disabled:opacity-40"
              aria-label={tx("Delete alert", "احذف التنبيه")}><Trash2 size={15} /></button>
          )}
        </div>
      </div>
    </Card>
  );
}

function NewAlert({ allowed, noPerm }: { allowed: boolean; noPerm: string }) {
  const tx = useTx();
  const [metric, setMetric] = useState<AlertMetric>("stock_below_reorder");
  const meta = METRICS[metric];
  const [name, setName] = useState("");
  const [op, setOp] = useState<">" | "<">(meta.op);
  const [thr, setThr] = useState(String(meta.thr));
  const locale = useLocale();
  const [email, setEmail] = useState(false);
  const [chat, setChat] = useState(false);
  const [phone, setPhone] = useState("");
  const linked = useApiQuery<{ connection: { status: string } | null }>("/whatsapp/connection").data?.connection;
  const channel = [email && "email", chat && "whatsapp"].filter(Boolean).join(",") || "in_app";
  const pick = (m: AlertMetric) => { setMetric(m); setOp(METRICS[m].op); setThr(String(METRICS[m].thr)); };
  const add = useApiMutation<{ name: string; metric: AlertMetric; operator: string; threshold: number; channel: string; phone: string | null }>("POST", "/alerts", {
    invalidate: ["/alerts"], errorTitle: tx("Couldn't add the alert", "ما قدرنا نضيف التنبيه"),
    onSuccess: () => { toast(tx("Alert added", "انضاف التنبيه")); setName(""); },
  });
  const t = Number(thr);
  const valid = thr !== "" && Number.isFinite(t) && (!chat || !!waNumber(phone));
  const finalName = name.trim() || tx(meta.nameEn, meta.nameAr);
  return (
    <Section id="new-alert-form" className="self-start" title={tx("New alert", "تنبيه جديد")}>
      <form className="space-y-4" onSubmit={(e) => { e.preventDefault(); if (valid) add.mutate({ name: finalName, metric, operator: op, threshold: t, channel, phone: chat ? phone : null }); }}>
        <Field label={tx("Watch", "راقب")}>
          <Select value={metric} onChange={(e) => pick(e.target.value as AlertMetric)} className="w-full" disabled={!allowed}>
            {(Object.keys(METRICS) as AlertMetric[]).map((m) => <option key={m} value={m}>{tx(METRICS[m].en, METRICS[m].ar)}</option>)}
          </Select>
        </Field>
        <div className="grid grid-cols-[auto_1fr] gap-3">
          <Field label={tx("When", "لما")}>
            <Select value={op} onChange={(e) => setOp(e.target.value as ">" | "<")} disabled={!allowed}>
              <option value=">">{tx("above", "أكثر من")}</option>
              <option value="<">{tx("below", "أقل من")}</option>
            </Select>
          </Field>
          <Field label={tx(`Threshold (${meta.unitEn})`, `الحد (${meta.unitAr})`)}>
            <Input type="number" inputMode="decimal" value={thr} onChange={(e) => setThr(e.target.value)} disabled={!allowed} className="num" />
          </Field>
        </div>
        <Field label={tx("Name", "الاسم")}>
          <Input value={name} onChange={(e) => setName(e.target.value)} placeholder={tx(meta.nameEn, meta.nameAr)} disabled={!allowed} />
        </Field>
        <fieldset>
          <legend className="mb-1.5 text-[13px] font-medium text-ink-2">{tx("Also send it by", "وابعثه كمان عن طريق")}</legend>
          <div className="flex flex-wrap gap-2">
            <Way on={email} set={setEmail} disabled={!allowed} icon={<Mail size={15} />}>{tx("Email", "إيميل")}</Way>
            <Way on={chat && !!linked} set={setChat} disabled={!allowed || !linked} icon={<WhatsAppIcon size={15} />}>{tx("WhatsApp", "واتساب")}</Way>
          </div>
          {!linked && linked !== undefined && allowed && (
            <Link href={`/${locale}/app/data?tab=connect`} className="mt-2 inline-block text-[12.5px] text-terra underline-offset-4 hover:underline">{tx("Connect WhatsApp to use it here", "اربط واتساب لتستعمله هون")}</Link>
          )}
        </fieldset>
        {chat && linked && (
          <Field label={tx("Send WhatsApp to", "ابعث واتساب على رقم")}>
            <Input dir="ltr" type="tel" value={phone} onChange={(e) => setPhone(e.target.value)} placeholder="07XXXXXXXX" />
          </Field>
        )}
        <span title={!allowed ? noPerm : undefined} className="block">
          <Button type="submit" className="w-full" loading={add.isPending} disabled={!allowed || !valid}>{tx("Add alert", "ضيف التنبيه")}</Button>
        </span>
        {!allowed && <p className="text-[12px] text-ink-3">{noPerm}.</p>}
      </form>
    </Section>
  );
}

function Way({ on, set, disabled, icon, children }: { on: boolean; set: (v: boolean) => void; disabled?: boolean; icon: React.ReactNode; children: React.ReactNode }) {
  return (
    <button type="button" role="checkbox" aria-checked={on} disabled={disabled} onClick={() => set(!on)}
      className={clsx("inline-flex h-10 items-center gap-2 rounded-full border px-4 text-[14px] outline-none transition focus-visible:ring-2 focus-visible:ring-terra/25 disabled:opacity-50",
        on ? "border-olive bg-olive-soft font-medium text-olive" : "border-line text-ink-2 hover:bg-sand")}>
      {icon}{children}
    </button>
  );
}
