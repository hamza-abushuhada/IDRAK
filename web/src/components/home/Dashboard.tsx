"use client";
import { useState } from "react";
import Link from "next/link";
import clsx from "clsx";
import { AlertTriangle } from "lucide-react";
import { useLocale, useTx } from "@/i18n";
import { useApiQuery } from "@/lib/useApi";
import { date, jd, num, pct } from "@/lib/format";
import { Delta, ErrorBox, LinkCell, Money, N, Section, Stat, StatSkeleton, Table, useName } from "@/components/app/kit";
import { ScreenFilters } from "@/components/app/ScreenFilters";
import { useSession } from "@/components/app/session";
import { Badge, Button, Empty, Skeleton } from "@/components/ui";
import { ChartSkeleton, ShareBar, oneOf, useOrgDetail, useParamState, useSetParams } from "@/components/insights/common";
import SalesTrendChart from "@/components/insights/SalesTrendChart";
import type { Dashboard as Figures } from "@/components/insights/types";
import GoalsDialog from "./GoalsDialog";

const CARD = "flex flex-col [--chart:280px] lg:h-[476px] lg:[--chart:374px]";
const CARD_BODY = "min-h-0 flex-1 overflow-y-auto";
const CHART = "var(--chart)";
const RANGES = ["7", "30", "90", "365"] as const;
const today = () => new Intl.DateTimeFormat("en-CA", { timeZone: "Asia/Amman" }).format(new Date());
const dayBefore = (iso: string, n: number) => {
  const d = new Date(`${iso}T00:00:00Z`);
  d.setUTCDate(d.getUTCDate() - n);
  return d.toISOString().slice(0, 10);
};

export default function Dashboard() {
  const tx = useTx();
  const locale = useLocale();
  const nm = useName();
  const { can } = useSession();
  const finance = can("accountant");
  const [daysRaw] = useParamState("days", "30");
  const days = oneOf(daysRaw, RANGES, "30");
  const [startRaw] = useParamState("start", "");
  const [endRaw] = useParamState("end", "");
  const setParams = useSetParams();
  const custom = !!(startRaw && endRaw);
  const [branch] = useParamState("branch_id", "");
  const orgQ = useOrgDetail();
  const firstDay = orgQ.data?.data_range?.first_day || "";
  const lastDay = orgQ.data?.data_range?.last_day || "";
  const span = Number(days);
  const latest = !custom && lastDay && lastDay < dayBefore(today(), span - 1) ? { start: dayBefore(lastDay, span - 1), end: lastDay } : null;
  const period = custom ? { start: startRaw, end: endRaw } : latest;
  const q = useApiQuery<Figures>(`/insights/dashboard?${period ? `start=${period.start}&end=${period.end}` : `days=${days}`}${branch ? `&branch_id=${branch}` : ""}`,
    { refetchInterval: 60000, refetchOnWindowFocus: true, placeholderData: (p) => p });
  const undecided = q.data?.kpis.tx === 0 && !custom && (orgQ.isLoading || q.isPlaceholderData);
  const d = undecided ? undefined : q.data;
  const k = d?.kpis;
  const vsLabel = custom
    ? tx(`vs the ${(d?.range.days ?? 0)} days before`, `مقارنة بالـ ${d?.range.days ?? 0} يوم اللي قبل`)
    : tx(`vs previous ${days} days`, `مقارنة بالـ ${days} يوم اللي قبل`);

  const rangeLabel = d ? `${date(d.range.start, locale, d.range.start.slice(0, 4) === d.range.end.slice(0, 4) ? { day: "numeric", month: "short" } : undefined)} – ${date(d.range.end, locale)}` : "";

  return (
    <div>
      <ScreenFilters values={{ days: custom ? "custom" : days, start: startRaw, end: endRaw, branch_id: branch }}
        onApply={(v) => setParams({ start: v.start, end: v.end, days: v.days === "30" || v.days === "custom" ? "" : v.days, branch_id: v.branch_id })} fields={[
          { key: "days", base: "30", label: tx("Period", "الفترة"), options: [
            { value: "7", label: tx("7 days", "7 أيام") }, { value: "30", label: tx("30 days", "30 يوم") }, { value: "90", label: tx("90 days", "90 يوم") },
            { value: "365", label: tx("Year", "سنة") }, { value: "custom", label: tx("Dates", "تواريخ") }] },
          { kind: "dates", label: tx("Dates", "التواريخ"), min: firstDay, max: lastDay, when: (v) => v.days === "custom" },
          ...((orgQ.data?.branches.length ?? 0) > 1 ? [{ key: "branch_id", label: tx("Branch", "الفرع"), options: [{ value: "", label: tx("All branches", "كل الفروع") }, ...orgQ.data!.branches.map((b) => ({ value: b.id, label: nm(b.name, b.name_ar) }))] }] : []),
        ]} />
      <p className="mb-4 min-h-5 text-[13px] text-ink-3">
        <span className="num">{rangeLabel}</span>
        {latest && d && <> · {tx("your latest sales", "آخر مبيعات عندك")}</>}
      </p>

      {q.error ? <ErrorBox error={q.error} retry={() => q.refetch()} /> : (
        <>
          {!!k?.profit_incomplete && (
            <p className="mb-3 flex items-start gap-2 rounded-lg bg-saffron-soft/60 p-2.5 text-[12.5px] text-ink-2" role="note">
              <AlertTriangle size={15} className="mt-0.5 shrink-0 text-saffron" />
              <span>
                {k.profit === null
                  ? tx("Profit can't be worked out yet: no cost is recorded for the products you sold in this period. Your sales figures are exact.",
                    "ما بنقدر نحسب الربح لسّا: ما في تكلفة مسجّلة للأصناف اللي بعتها بهالفترة. أرقام مبيعاتك دقيقة.")
                  : tx(`Profit and margin cover part of your sales: ${jd(k.revenue_without_cost, locale)} came from products with no recorded cost and is left out of both. Your sales figures are exact.`,
                    `الربح والهامش بيغطوا جزء من مبيعاتك: في ${jd(k.revenue_without_cost, locale)} من أصناف بلا تكلفة مسجّلة وما دخلت بالحساب. أرقام مبيعاتك دقيقة.`)}{" "}
                <Link href={`/${locale}/app/products`} className="font-medium text-terra underline underline-offset-2">{tx("Add product costs", "أضف تكلفة الأصناف")}</Link>
              </span>
            </p>
          )}
          <div className={clsx("grid grid-cols-2 gap-3 sm:gap-4", finance ? "sm:grid-cols-6 sm:[&>*]:col-span-2 sm:[&>*:nth-child(-n+2)]:col-span-3 xl:grid-cols-5 xl:[&>*:nth-child(n)]:col-span-1" : "lg:grid-cols-4")}>
            {!k ? Array.from({ length: finance ? 5 : 4 }).map((_, i) => <StatSkeleton key={i} />) : (<>
              <Stat id="kpi-revenue" tone="terra" label={<span title={tx("Before sales tax, after discounts and returns", "قبل ضريبة المبيعات، وبعد الخصومات والمرتجعات")}>{tx("Net sales", "صافي المبيعات")}</span>} value={<Money v={k.revenue} compact />} delta={d.deltas.revenue}
                hint={k.returns_value
                  ? tx(`Gross ${jd(k.gross_sales ?? k.revenue, locale)} − returns ${jd(k.returns_value, locale)}`,
                       `الإجمالي ${jd(k.gross_sales ?? k.revenue, locale)} − مرتجعات ${jd(k.returns_value, locale)}`)
                  : vsLabel} />
              {finance && <Stat id="kpi-profit" tone="olive" label={tx("Gross profit (net of returns)", "الربح الإجمالي (بعد المرتجعات)")} value={<Money v={k.profit} compact />} delta={d.deltas.profit}
                hint={k.profit === null ? tx("Needs product costs", "بحاجة لتكلفة الأصناف") : k.returns_value
                  ? tx(`Before returns ${jd(k.gross_profit ?? k.profit, locale)}`, `قبل المرتجعات ${jd(k.gross_profit ?? k.profit, locale)}`)
                  : vsLabel} />}
              <Stat id="kpi-basket" label={tx("Average basket", "متوسط السلة")} value={<Money v={k.basket} decimals={3} />} delta={d.deltas.basket}
                hint={tx(`${num(k.units_per_tx, 1)} items per receipt`, `${num(k.units_per_tx, 1)} قطعة بالفاتورة`)} />
              {!finance ? (
                <Stat id="kpi-discounts" label={tx("Discounts", "الخصومات")} value={<Money v={k.discounts} compact />} delta={d.deltas.discounts} inverse
                  hint={tx(`Returns ${jd(k.returns_value ?? 0, locale)}`, `مرتجعات ${jd(k.returns_value ?? 0, locale)}`)} />
              ) : <Stat id="kpi-margin" label={tx("Gross margin", "هامش الربح الإجمالي")} value={<span className="num">{pct(k.margin)}</span>} delta={d.deltas.margin}
                hint={k.returns
                  ? tx(`Discounts ${jd(k.discounts, locale)} · returns ${jd(k.returns_value ?? 0, locale)}`,
                       `خصومات ${jd(k.discounts, locale)} · مرتجعات ${jd(k.returns_value ?? 0, locale)}`)
                  : tx(`Discounts ${jd(k.discounts, locale)}`, `خصومات ${jd(k.discounts, locale)}`)} />}
              <Stat id="kpi-transactions" label={tx("Receipts", "عدد الفواتير")} value={<N v={k.tx} />} delta={d.deltas.tx}
                hint={tx(`${num(k.customers)} known customers · ${num(k.voids)} voids · ${num(k.returns ?? 0)} returns`,
                         `${num(k.customers)} زبون معروف · ${num(k.voids)} ملغية · ${num(k.returns ?? 0)} مرتجع`)} />
            </>)}
          </div>

          <div className="mt-5 grid gap-5 lg:grid-cols-2">
            <Section id="chart-sales" className={CARD} bodyClass={CARD_BODY} title={tx("Sales trend", "حركة المبيعات")}>
              {d ? (d.series.length ? <SalesTrendChart series={d.series} profit={finance} height={CHART} /> : <Empty title={tx("No sales in this period", "ما في مبيعات بهالفترة")} />) : <ChartSkeleton height={CHART} />}
            </Section>
            <Goals d={d} />
            <Section id="top-products" className={CARD} title={tx("Best sellers", "الأكثر مبيعاً")} bodyClass={`p-0 ${CARD_BODY}`}
              action={<Link href={`/${locale}/app/products`} className="text-[12.5px] text-terra hover:underline">{tx("All products", "كل الأصناف")}</Link>}>
              <Table dense rows={d?.top_products} rowKey={(r) => r.id} empty={tx("No sales yet", "ما في مبيعات لسّا")} cols={[
                { key: "rank", label: "#", render: (_r, i) => <span className="num text-ink-3">{i + 1}</span>, className: "w-8" },
                { key: "name", label: tx("Product", "الصنف"), render: (r) => <LinkCell href={`/${locale}/app/products/${r.id}`}>{nm(r.name, r.name_ar)}</LinkCell> },
                { key: "qty", label: tx("Units", "الكمية"), render: (r) => <N v={r.qty} /> },
                { key: "revenue", label: tx("Net sales", "صافي المبيعات"), render: (r) => <Money v={r.revenue} /> },
                ...(!finance ? [] : [{ key: "margin", label: tx("Margin", "الهامش"), className: "hidden sm:table-cell",
                  render: (r: Figures["top_products"][number]) => <span className="num text-ink-2" title={r.margin === null ? tx("No cost recorded for this product", "ما في تكلفة مسجّلة لهالصنف") : undefined}>{pct(r.margin)}</span> }]),
              ]} />
            </Section>
            <Branches d={d} />
          </div>
        </>
      )}
    </div>
  );
}

function Goals({ d }: { d?: Figures }) {
  const tx = useTx();
  const { can } = useSession();
  const [editing, setEditing] = useState(false);
  const locale = useLocale();
  const month = d && date(d.range.end, locale, { month: "long" });
  const nm = useName();
  return (
    <Section id="goal-progress" className={CARD} bodyClass={CARD_BODY} title={month ? <>{tx("Goals", "أهداف")} · {month}</> : tx("Goals", "الأهداف")}
      action={can("manager") && <button type="button" onClick={() => setEditing(true)} data-basira="edit-goals" className="text-[12.5px] text-terra hover:underline">{tx("Edit", "تعديل")}</button>}>
      {editing && <GoalsDialog open onOpenChange={setEditing} />}
      {!d ? <div className="space-y-5">{[0, 1, 2].map((i) => <Skeleton key={i} className="h-10 w-full" />)}</div> : !d.goals.length ? (
        <Empty title={tx("No goals set", "ما في أهداف")}
          action={can("manager") && <Button size="sm" variant="secondary" onClick={() => setEditing(true)}>{tx("Set goals", "حط أهداف")}</Button>} />
      ) : (
        <ul className="space-y-5">
          {d.goals.map((g) => {
            const done = g.target ? (100 * g.actual) / g.target : 0;
            const paceP = g.target ? (100 * g.pace) / g.target : 0;
            const ok = g.pace >= g.target;
            return (
              <li key={g.branch_id}>
                <div className="flex flex-wrap items-baseline justify-between gap-x-2 text-[13.5px]">
                  <span className="font-medium text-ink">{nm(g.name, g.name_ar)}</span>
                  <span className="whitespace-nowrap text-ink-3"><Money v={g.actual} className="text-ink" /> / <Money v={g.target} /></span>
                </div>
                <div className="relative mt-2 h-2.5 w-full overflow-hidden rounded-full bg-sand">
                  <div className={clsx("absolute inset-y-0 start-0 rounded-full opacity-30", ok ? "bg-olive" : "bg-saffron")} style={{ width: `${Math.min(100, paceP)}%` }} />
                  <div className={clsx("absolute inset-y-0 start-0 rounded-full", ok ? "bg-olive" : "bg-saffron")} style={{ width: `${Math.min(100, done)}%` }} />
                </div>
                <p className={clsx("mt-1.5 text-[12px]", ok ? "text-olive" : "text-[#8a5d0e]")}>
                  {ok ? tx(`On pace for ${jd(g.pace, locale)} (${num(paceP)}% of target)`, `على هالوتيرة رح توصل ${jd(g.pace, locale)} (${num(paceP)}% من الهدف)`)
                    : tx(`Pace: ${jd(g.pace, locale)} — ${jd(g.target - g.pace, locale)} short`, `الوتيرة: ${jd(g.pace, locale)} — ناقص ${jd(g.target - g.pace, locale)}`)}
                </p>
              </li>
            );
          })}
        </ul>
      )}
    </Section>
  );
}

function Branches({ d }: { d?: Figures }) {
  const tx = useTx();
  const { can } = useSession();
  const locale = useLocale();
  const nm = useName();
  const max = Math.max(1, ...(d?.branches || []).map((b) => b.revenue));
  return (
    <Section id="branch-compare" className={CARD} bodyClass={CARD_BODY} title={tx("Branches", "الفروع")}
      action={can("accountant") && <Link href={`/${locale}/app/insights?tab=branches`} className="text-[12.5px] text-terra hover:underline">{tx("Compare", "قارن")}</Link>}>
      {!d ? <div className="space-y-4">{[0, 1, 2].map((i) => <Skeleton key={i} className="h-12 w-full" />)}</div> : !d.branches.length ? <Empty title={tx("No branches", "ما في فروع")} /> : (
        <ul className="space-y-4">
          {d.branches.map((b, i) => (
            <li key={b.id}>
              <div className="flex flex-wrap items-baseline justify-between gap-x-2">
                <span className="flex items-center gap-2 text-[13.5px] font-medium text-ink">
                  {i === 0 && d.branches.length > 1 && <Badge tone="olive">{tx("Top", "الأول")}</Badge>}
                  {nm(b.name, b.name_ar)}
                </span>
                <span className="flex items-baseline gap-2"><Money v={b.revenue} className="text-[14px] text-ink" /><Delta v={b.growth} /></span>
              </div>
              <ShareBar className="mt-2" value={(100 * b.revenue) / max} tone={i === 0 ? "terra" : "ink"} />
              <p className="mt-1 text-[12px] text-ink-3">
                <span className="num">{num(b.tx)}</span> {tx("receipts", "فاتورة")} · {tx("basket", "السلة")} <Money v={b.basket} decimals={3} />
              </p>
            </li>
          ))}
        </ul>
      )}
    </Section>
  );
}
