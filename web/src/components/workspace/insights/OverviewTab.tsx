"use client";
import { ArrowLeft, ArrowRight, BellRing, Siren, Target } from "lucide-react";
import { useLocale, useTx } from "@/i18n";
import { useApiQuery } from "@/lib/useApi";
import { jd, num } from "@/lib/format";
import { ErrorBox, Money, N, Section, Stat, StatSkeleton } from "@/components/app/kit";
import { Badge, Button, Card, Empty, Skeleton } from "@/components/ui";
import { ShareBar, useOrgDetail } from "@/components/insights/common";
import { useName } from "@/components/app/kit";
import type { AlertRule, Goal, Leaks } from "@/components/insights/types";

export type InsightsTab = "overview" | "leaks" | "forecast" | "goals" | "alerts";

const ammanToday = () => new Intl.DateTimeFormat("en-CA", { timeZone: "Asia/Amman" }).format(new Date());

// Stock value, not a monthly rate — the same split the leaks screen and
// api/app/routers/insights.py use. Kept here only to read the response, never
// to recompute a figure.
const ONE_OFF = ["dead_stock", "expiring", "shrinkage"];

/**
 * The entry point of the Insights space. It shows the headline of each of the
 * other tabs and sends you there — it does not repeat the dashboard, and it
 * computes nothing of its own: every number below is read straight out of the
 * response that tab already loads, so opening the tab costs no new request.
 */
export default function InsightsOverviewTab({ onOpenTab }: { onOpenTab: (t: InsightsTab) => void }) {
  const tx = useTx();
  const locale = useLocale();
  const nm = useName();
  const Arrow = locale === "ar" ? ArrowLeft : ArrowRight;

  const leaks = useApiQuery<Leaks>("/insights/leaks");
  const goals = useApiQuery<Goal[]>("/goals");
  const alerts = useApiQuery<AlertRule[]>("/alerts");
  const org = useOrgDetail();

  const d = leaks.data;
  const monthly = d?.items.filter((i) => !ONE_OFF.includes(i.kind)) ?? [];
  const byKind = Object.entries(monthly.reduce<Record<string, number>>((a, i) => ({ ...a, [i.kind]: (a[i.kind] || 0) + (i.amount_jod || 0) }), {}))
    .sort((a, b) => b[1] - a[1]);
  const topLeak = d ? [...d.items].sort((a, b) => (b.amount_jod || 0) - (a.amount_jod || 0))[0] : undefined;

  const month = ammanToday().slice(0, 7);
  const thisMonth = (goals.data || []).filter((g) => g.period_month.slice(0, 7) === month);
  const target = thisMonth.reduce((a, g) => a + g.target, 0);
  const actual = thisMonth.reduce((a, g) => a + g.actual, 0);

  const rules = alerts.data || [];
  const activeRules = rules.filter((r) => r.is_active);
  const firing = activeRules.filter((r) => r.triggered);

  if (leaks.error) return <ErrorBox error={leaks.error} retry={() => leaks.refetch()} />;

  return (
    <div>
      <p className="mb-5 max-w-2xl text-[14px] text-ink-2">
        {tx("The decisions worth making this week: where money is leaking, what demand is coming, how the month is tracking, and what is firing right now.",
          "القرارات اللي بتستاهل هالأسبوع: وين عم تتسرّب المصاري، شو الطلب الجاي، كيف ماشي الشهر، وشو شغّال هلأ.")}
      </p>

      <div className="mb-5 grid gap-3 sm:grid-cols-2 lg:grid-cols-4">
        {d ? (
          <Stat tone="terra" label={tx("Leaking every month", "عم يتسرّب كل شهر")}
            value={<span className="text-danger">≈ <Money v={d.total_monthly} decimals={0} /></span>}
            hint={tx(`${d.items.length} findings · plus ${jd(d.tied_up, locale, { decimals: 0 })} tied up in stock`,
                     `${d.items.length} ملاحظة · وكمان ${jd(d.tied_up, locale, { decimals: 0 })} عالقة ببضاعة`)} />
        ) : <StatSkeleton />}
        {goals.data ? (
          <Stat label={tx("This month's goal", "هدف هالشهر")}
            value={target ? <span className="num">{num((100 * actual) / target)}%</span> : "—"}
            hint={target
              ? <><Money v={actual} decimals={0} /> {tx("of", "من")} <Money v={target} decimals={0} /></>
              : tx("no target set for this month", "ما في هدف محطوط لهالشهر")}
            tone={target && actual >= target ? "olive" : undefined} />
        ) : <StatSkeleton />}
        {alerts.data ? (
          <Stat label={tx("Alerts firing now", "تنبيهات شغّالة هلأ")}
            value={<span className={firing.length ? "text-danger" : ""}><N v={firing.length} /></span>}
            hint={tx(`${activeRules.length} active ${activeRules.length === 1 ? "rule" : "rules"}`, `${activeRules.length} قاعدة مفعّلة`)} />
        ) : <StatSkeleton />}
        {org.data ? (
          <Stat label={tx("Branches watched", "فروع تحت المتابعة")} value={<N v={org.data.branches.length} />}
            hint={org.data.data_range?.last_day
              ? tx(`sales data up to ${org.data.data_range.last_day}`, `بيانات المبيعات لتاريخ ${org.data.data_range.last_day}`)
              : undefined} />
        ) : <StatSkeleton />}
      </div>

      <div className="grid gap-5 lg:grid-cols-5">
        <Section className="lg:col-span-3" title={tx("Where the money goes", "وين بتروح المصاري")}
          subtitle={tx("Monthly leak by type", "التسريب الشهري حسب النوع")}
          action={<Button size="sm" variant="ghost" onClick={() => onOpenTab("leaks")} data-basira="overview-open-leaks">
            {tx("Money leaks", "تسرب الأرباح")}<Arrow size={13} /></Button>}>
          {!d ? <div className="space-y-3">{[0, 1, 2].map((i) => <Skeleton key={i} className="h-8 w-full" />)}</div>
            : !byKind.length ? (
              d.checked === false ? (
                <Empty icon={<Siren size={22} />} title={tx("Nothing to check yet", "لسا ما في إشي نفحصه")}
                  body={tx("Upload your sales, purchases or stock, or connect your till, and we'll look for leaks.", "ارفع مبيعاتك أو مشترياتك أو مخزونك، أو اربط الكاشير، ومنفتّش عن التسريب.")} />
              ) : <Empty icon={<Siren size={22} />} title={tx("No recurring leaks", "ما في تسريب شهري")}
                body={tx("We check again every few minutes as new sales come in.", "منرجع نفحص كل كم دقيقة مع كل مبيعات جديدة.")} />
            ) : (
              <>
                <ul className="space-y-3.5">
                  {byKind.map(([k, v]) => (
                    <li key={k}>
                      <div className="flex items-baseline justify-between gap-3 text-[13px]">
                        <span className="text-ink-2">{LEAK_LABEL[k] ? tx(LEAK_LABEL[k][0], LEAK_LABEL[k][1]) : k}</span>
                        <Money v={v} decimals={0} className="text-ink" />
                      </div>
                      <ShareBar className="mt-1.5" value={(100 * v) / (d.total_monthly || 1)} tone="terra" />
                    </li>
                  ))}
                </ul>
                {topLeak && (
                  <p className="mt-4 rounded-lg bg-paper-2 px-3.5 py-2.5 text-[13px] text-ink">
                    <span className="font-medium text-olive">{tx("Biggest single finding: ", "أكبر ملاحظة: ")}</span>
                    {tx(topLeak.title, topLeak.title_ar)}
                  </p>
                )}
              </>
            )}
        </Section>

        <div className="min-w-0 space-y-5 lg:col-span-2">
          <Section title={tx("This month's pace", "وتيرة هالشهر")}
            subtitle={tx("Revenue against target, per branch", "المبيعات مقابل الهدف، لكل فرع")}
            action={<Button size="sm" variant="ghost" onClick={() => onOpenTab("goals")}>{tx("Goals", "الأهداف")}<Arrow size={13} /></Button>}>
            {!goals.data ? <div className="space-y-3">{[0, 1].map((i) => <Skeleton key={i} className="h-10 w-full" />)}</div>
              : !thisMonth.length ? (
                <Empty icon={<Target size={22} />} title={tx("No goal for this month", "ما في هدف لهالشهر")}
                  body={tx("Set a target per branch to track the pace here.", "حط هدف لكل فرع عشان تتابع الوتيرة هون.")} />
              ) : (
                <ul className="space-y-3.5">
                  {thisMonth.map((g) => {
                    const done = g.target ? (100 * g.actual) / g.target : 0;
                    return (
                      <li key={g.id}>
                        <div className="flex items-baseline justify-between gap-2 text-[13px]">
                          <span className="text-ink">{nm(g.branch, g.branch_ar)}</span>
                          <span className="num text-ink-3">{num(done)}%</span>
                        </div>
                        <ShareBar className="mt-1.5" value={done} tone={done >= 100 ? "olive" : "saffron"} />
                      </li>
                    );
                  })}
                </ul>
              )}
          </Section>

          <Section title={tx("Watching for you", "عم نراقب إلك")}
            subtitle={tx("Rules that ping you when something crosses a line", "قواعد بتنبّهك لما إشي يتعدّى الحد")}
            action={<Button size="sm" variant="ghost" onClick={() => onOpenTab("alerts")}>{tx("Alerts", "التنبيهات")}<Arrow size={13} /></Button>}>
            {!alerts.data ? <div className="space-y-3">{[0, 1].map((i) => <Skeleton key={i} className="h-8 w-full" />)}</div>
              : !rules.length ? (
                <Empty icon={<BellRing size={22} />} title={tx("No alert rules yet", "ما في تنبيهات لسّا")}
                  body={tx("Start with “Items running low”.", "ابدأ بـ«أصناف قرّبت تخلص».")} />
              ) : (
                <ul className="space-y-2.5">
                  {activeRules.slice(0, 5).map((r) => (
                    <li key={r.id} className="flex items-center justify-between gap-3 text-[13px]">
                      <span className="min-w-0 truncate text-ink-2">{r.name}</span>
                      {r.triggered ? <Badge tone="danger">{tx("Triggered", "شغّال")}</Badge> : <Badge tone="olive">{tx("OK", "تمام")}</Badge>}
                    </li>
                  ))}
                  {!activeRules.length && <li className="text-[13px] text-ink-3">{tx("All your rules are paused.", "كل القواعد موقوفة.")}</li>}
                </ul>
              )}
          </Section>
        </div>
      </div>

      <Card className="mt-5 px-5 py-4">
        <p className="text-[13px] text-ink-2">
          {tx("Looking for demand instead? The forecast shows daily units for the coming weeks, Ramadan and holidays included.",
            "بدور على الطلب بدل هيك؟ التوقعات بتعرض الكميات اليومية للأسابيع الجاية، ومعها رمضان والعطل.")}
        </p>
        <Button size="sm" variant="secondary" className="mt-3" onClick={() => onOpenTab("forecast")}>{tx("Open the forecast", "افتح التوقعات")}<Arrow size={13} /></Button>
      </Card>
    </div>
  );
}

const LEAK_LABEL: Record<string, [string, string]> = {
  dead_stock: ["Dead stock", "بضاعة راكدة"],
  below_cost: ["Sold below cost", "بيع بأقل من التكلفة"],
  cashier_anomaly: ["Cashier discounts & voids", "خصومات وإلغاءات الكاشير"],
  shrinkage: ["Missing stock", "بضاعة مفقودة"],
  expiring: ["Expiring soon", "قرب تنتهي صلاحيته"],
  supplier_price: ["Supplier price rise", "المورد رفع السعر"],
  stockout: ["Best sellers out of stock", "أصناف مطلوبة خلصت"],
};
