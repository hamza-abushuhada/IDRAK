"use client";
import { useTx } from "@/i18n";
import { useApiQuery } from "@/lib/useApi";
import { ErrorBox, Money, N, Stat, StatSkeleton } from "@/components/app/kit";
import type { Rfm } from "@/components/insights/types";

export default function CustomersOverview() {
  const tx = useTx();
  const { data: d, error, refetch } = useApiQuery<Rfm>("/insights/customers");
  if (error) return <div className="mb-5"><ErrorBox error={error} retry={refetch} /></div>;

  const total = d?.segments.reduce((a, s) => a + s.count, 0) ?? 0;
  const revenue = d?.segments.reduce((a, s) => a + s.revenue, 0) ?? 0;
  const slipping = d?.segments.find((s) => s.key === "at_risk")?.count ?? 0;

  return (
    <div className="mb-5 grid grid-cols-2 gap-3 lg:grid-cols-4">
      {d ? (
        <>
          <Stat label={tx("Known customers", "زبائن معروفين")} value={<N v={total} />} />
          <Stat tone="olive" label={tx("Spent in 90 days", "صرفوا آخر 90 يوم")} value={<Money v={revenue} compact />} />
          <Stat label={tx("Average per customer", "متوسط الزبون")} value={<Money v={total ? revenue / total : null} decimals={0} />} />
          <Stat tone="terra" label={tx("Regulars slipping away", "زبائن دايمين عم تخسرهم")} value={<span className={slipping ? "text-danger" : ""}><N v={slipping} /></span>} />
        </>
      ) : Array.from({ length: 4 }).map((_, i) => <StatSkeleton key={i} />)}
    </div>
  );
}
