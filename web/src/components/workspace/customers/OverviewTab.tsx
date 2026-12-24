"use client";
import { ArrowLeft, ArrowRight } from "lucide-react";
import { useLocale, useTx } from "@/i18n";
import { useApiQuery } from "@/lib/useApi";
import { date, num, pct } from "@/lib/format";
import { ErrorBox, LinkCell, Money, N, Section, Stat, StatSkeleton, Table, useName } from "@/components/app/kit";
import { Badge, Button, Card, Empty, Skeleton } from "@/components/ui";
import { ShareBar } from "@/components/insights/common";
import { SEGMENT_TONE } from "@/components/workspace/common";
import type { Rfm } from "@/components/insights/types";

/**
 * The entry point of the Customers space: how many customers you have, what
 * they are worth, and who is slipping away — then straight into the directory
 * or the full analysis. Reads the one `/insights/customers` response the
 * Insights tab reads, so opening that tab next costs no second request.
 */
export default function CustomersOverviewTab({ onOpenTab }: { onOpenTab: (t: "customers" | "insights") => void }) {
  const tx = useTx();
  const locale = useLocale();
  const nm = useName();
  const q = useApiQuery<Rfm>("/insights/customers");
  const d = q.data;
  const Arrow = locale === "ar" ? ArrowLeft : ArrowRight;

  if (q.error) return <ErrorBox error={q.error} retry={() => q.refetch()} />;

  const total = d?.segments.reduce((a, s) => a + s.count, 0) ?? 0;
  const revenue = d?.segments.reduce((a, s) => a + s.revenue, 0) ?? 0;
  // The list carries the first few to call; the segment says how many there are.
  const atRisk = d?.at_risk ?? [];
  const slipping = d?.segments.find((s) => s.key === "at_risk");
  const best = d?.customers.slice(0, 5) ?? [];
  const segName = (k: string) => { const s = d?.segments.find((x) => x.key === k); return s ? tx(s.en, s.ar) : k; };

  return (
    <div>
      <div className="mb-5 grid gap-3 sm:grid-cols-2 lg:grid-cols-4">
        {d ? (
          <>
            <Stat label={tx("Known customers", "زبائن معروفين")} value={<N v={total} />}
              hint={tx("sales linked to a name, phone or loyalty card", "مبيعات مربوطة باسم أو رقم أو بطاقة ولاء")} />
            <Stat tone="olive" label={tx("Their spend, last 90 days", "صرفهم آخر 90 يوم")} value={<Money v={revenue} compact />} />
            <Stat tone="terra" label={tx("Regulars slipping away", "زبائن دايمين عم تخسرهم")} value={<span className={slipping?.count ? "text-danger" : ""}><N v={slipping?.count ?? 0} /></span>}
              hint={<>{tx("they spent ", "صرفوا ")}<Money v={slipping?.revenue ?? 0} compact /></>} />
            <Stat label={tx("Average spend per customer", "متوسط الصرف للزبون")} value={<Money v={total ? revenue / total : null} decimals={0} />}
              hint={tx("over the last 90 days", "آخر 90 يوم")} />
          </>
        ) : Array.from({ length: 4 }).map((_, i) => <StatSkeleton key={i} />)}
      </div>

      <div className="grid gap-5 lg:grid-cols-5">
        <Section className="lg:col-span-2" title={tx("How they split", "كيف بينقسموا")}
          subtitle={tx("Share of spend by segment, last 90 days", "حصة كل فئة من الصرف، آخر 90 يوم")}
          action={<Button size="sm" variant="ghost" onClick={() => onOpenTab("insights")}>{tx("Full analysis", "التحليل الكامل")}<Arrow size={13} /></Button>}>
          {!d ? <div className="space-y-3">{[0, 1, 2, 3].map((i) => <Skeleton key={i} className="h-8 w-full" />)}</div>
            : !d.segments.length ? (
              <p className="text-[13px] text-ink-3">
                {tx("No customer purchases linked yet. Link sales to a customer (phone or loyalty card) to see segments.",
                  "ما في مبيعات مربوطة بزباين لسّا. اربط المبيعات بالزبون (رقم تلفون أو بطاقة ولاء) لتشوف التقسيم.")}
              </p>
            ) : (
              <ul className="space-y-3.5">
                {[...d.segments].sort((a, b) => b.revenue - a.revenue).map((s) => (
                  <li key={s.key}>
                    <div className="flex items-baseline justify-between gap-2 text-[13px]">
                      <Badge tone={SEGMENT_TONE[s.key] || "neutral"}>{tx(s.en, s.ar)}</Badge>
                      <span className="text-ink-3"><span className="num">{num(s.count)}</span> · <Money v={s.revenue} decimals={0} className="text-ink" /></span>
                    </div>
                    <ShareBar className="mt-1.5" value={revenue ? (100 * s.revenue) / revenue : 0}
                      tone={s.key === "champions" ? "olive" : s.key === "at_risk" || s.key === "lost" ? "terra" : "saffron"} />
                    <p className="mt-1 text-[11.5px] text-ink-3">
                      <span className="num">{pct(revenue ? (100 * s.revenue) / revenue : 0, 0)}</span> {tx("of known-customer spend", "من صرف الزباين المعروفين")}
                    </p>
                  </li>
                ))}
              </ul>
            )}
        </Section>

        <div className="min-w-0 space-y-5 lg:col-span-3">
          <Section bodyClass="p-0" title={tx("Call these first", "اتصل فيهم أول")}
            subtitle={tx("Regulars who stopped coming, biggest spenders first", "زبائن دايمين بطّلوا ييجوا، الأكثر صرفاً أول")}
            action={<Button size="sm" variant="ghost" onClick={() => onOpenTab("insights")}>{tx("Win them back", "رجّعهم")}<Arrow size={13} /></Button>}>
            <Table rows={d ? [...atRisk].sort((a, b) => b.monetary - a.monetary).slice(0, 5) : undefined} dense rowKey={(r) => r.id}
              empty={tx("No at-risk regulars right now", "ما في زباين معرّضين للخسارة هلأ")} cols={[
                { key: "name", label: tx("Customer", "الزبون"), render: (r) => (
                  <div className="min-w-[140px]">
                    <LinkCell href={`/${locale}/app/customers/${r.id}`}>{nm(r.full_name, r.full_name_ar)}</LinkCell>
                    <p className="text-[11.5px] text-ink-3">{r.area || ""}{r.phone ? <span className="num" dir="ltr"> · {r.phone}</span> : null}</p>
                  </div>) },
                { key: "recency", label: tx("Last visit", "آخر زيارة"), render: (r) => (
                  <span><span className="num font-medium text-danger">{r.recency_days}</span> <span className="text-ink-3">{tx("days ago", "يوم")}</span>
                    {r.last_visit && <span className="num block text-[11.5px] text-ink-3">{date(r.last_visit, locale)}</span>}</span>) },
                { key: "monetary", label: tx("Spent (90d)", "صرف (90 يوم)"), align: "end", render: (r) => <Money v={r.monetary} decimals={0} /> },
              ]} />
          </Section>

          <Section bodyClass="p-0" title={tx("Your best customers", "أحسن زباينك")}
            subtitle={tx("Top 5 by spend in the last 90 days", "أعلى 5 بالصرف آخر 90 يوم")}
            action={<Button size="sm" variant="ghost" onClick={() => onOpenTab("customers")}>{tx("All customers", "كل الزبائن")}<Arrow size={13} /></Button>}>
            {d && !best.length ? <Empty title={tx("No customer purchases yet", "لسا ما في مشتريات للزبائن")} /> : (
              <Table rows={d ? best : undefined} dense rowKey={(r) => r.id} cols={[
                { key: "name", label: tx("Customer", "الزبون"), render: (r) => <LinkCell href={`/${locale}/app/customers/${r.id}`}>{nm(r.full_name, r.full_name_ar)}</LinkCell> },
                { key: "segment", label: tx("Segment", "الفئة"), render: (r) => <Badge tone={SEGMENT_TONE[r.segment] || "neutral"}>{segName(r.segment)}</Badge> },
                { key: "freq", label: tx("Visits", "زيارات"), align: "end", render: (r) => <N v={r.freq} /> },
                { key: "monetary", label: tx("Spent", "صرف"), align: "end", render: (r) => <Money v={r.monetary} decimals={0} /> },
              ]} />
            )}
          </Section>
        </div>
      </div>

      {d?.coverage && !d.coverage.qualifies_for_segments && (
        <Card className="mt-5 px-5 py-4 text-[12.5px] text-ink-2">
          {tx(`Segments need at least ${num(d.coverage.min_customers_for_segments)} customers with purchases; you have ${num(d.coverage.active)}.`,
            `التقسيم بدّه عالأقل ${num(d.coverage.min_customers_for_segments)} زبون عندهم مشتريات؛ عندك ${num(d.coverage.active)}.`)}
        </Card>
      )}
    </div>
  );
}
