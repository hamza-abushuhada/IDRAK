"use client";
import { Suspense, lazy, useCallback, useMemo } from "react";
import { ArrowLeft, ArrowRight, Mail } from "lucide-react";
import { useLocale, useTx } from "@/i18n";
import { useApiMutation, useApiQuery } from "@/lib/useApi";
import { toast } from "@/components/ui/toast";
import { AskIdrak, ErrorBox, PageHeader } from "@/components/app/kit";
import { useSession } from "@/components/app/session";
import { Button } from "@/components/ui";
import { PageSkeleton, useParamState, useSetParams } from "@/components/insights/common";
import type { EmailResult } from "@/components/insights/types";
import CatalogGrid, { CatalogSkeleton } from "@/components/reports/CatalogGrid";
import type { Catalog } from "@/components/reports/types";

// The centre opens as a library, not as a report: the catalogue carries no
// figures, so arriving here runs no analytics at all. One report's worth of
// SQL — and the chart library that draws it — arrives only once a card is
// opened. That is the whole performance story of this page.
const ReportScreen = lazy(() => import("@/components/reports/ReportScreen"));

const PRINT_CSS = `@page { size: A4; margin: 12mm; }
@media print {
  html, body { background: #fff !important; }
  main { padding: 0 !important; }
  .no-print { display: none !important; }
  .report-sheet { border: 0 !important; box-shadow: none !important; padding: 0 !important; }
  .report-block { break-inside: avoid; page-break-inside: avoid; }
  table { break-inside: auto; }
  tr { break-inside: avoid; page-break-inside: avoid; }
  thead { display: table-header-group; }
  * { -webkit-print-color-adjust: exact; print-color-adjust: exact; }
}`;

export default function ReportsPage() {
  return <Suspense fallback={<PageSkeleton />}><ReportsCentre /></Suspense>;
}

function ReportsCentre() {
  const tx = useTx();
  const locale = useLocale();
  const { me } = useSession();
  const [openId, setOpenId] = useParamState("report", "");
  const setParams = useSetParams();
  const cat = useApiQuery<Catalog>("/reports/catalog", { staleTime: 5 * 60_000 });

  const digest = useApiMutation<undefined, { ok: boolean; email: EmailResult }>(
    "POST", `/reports/digest?locale=${locale}`, {
      errorTitle: tx("Couldn't send the digest", "ما قدرنا نبعث الملخص"),
      onSuccess: (r) => {
        const to = r.email?.delivered_to?.join(", ") || me?.email || "";
        if (r.ok) toast(tx("Weekly digest sent", "انبعت الملخص الأسبوعي"), tx(`Delivered to ${to}`, `وصل على ${to}`));
        else toast(tx("Digest prepared, but the email didn't go out", "الملخص جاهز، بس الإيميل ما انبعت"),
                   r.email?.error || "", "info");
      },
    });

  const spec = useMemo(
    () => cat.data?.reports.find((r) => r.id === openId) || null,
    [cat.data, openId]);

  // Leaving a report clears its own filters from the URL as well, so the next
  // one does not inherit a stock view or a page number that means nothing to it.
  const close = useCallback(() => {
    setParams({ report: "", page: "", stock_view: "", granularity: "" });
  }, [setParams]);

  if (cat.error) return <ErrorBox error={cat.error} retry={() => cat.refetch()} />;

  return (
    <div>
      <style>{PRINT_CSS}</style>

      {spec && cat.data ? (
        <>
          <div className="no-print mb-4">
            <Button variant="ghost" size="sm" onClick={close}>
              {locale === "ar" ? <ArrowRight size={14} /> : <ArrowLeft size={14} />}
              {tx("All reports", "كل التقارير")}
            </Button>
          </div>
          <Suspense fallback={<PageSkeleton />}>
            <ReportScreen spec={spec} catalog={cat.data} />
          </Suspense>
        </>
      ) : (
        <>
          <PageHeader
            eyebrow={tx("Intelligence", "التحليلات")}
            title={tx("Reports", "التقارير")}
            subtitle={tx("Ten reports on your business, ready to read, print, or hand to your accountant, your partner or the bank.",
              "عشرة تقارير عن شغلك، جاهزة للقراءة أو الطباعة أو التسليم لمحاسبك أو شريكك أو البنك.")}
            actions={<>
              <Button data-basira="digest-button" variant="secondary" loading={digest.isPending}
                onClick={() => digest.mutate(undefined)}
                title={tx(`Sends this week's digest to ${me?.email || "your email"}`,
                          `بيبعت ملخص الأسبوع على ${me?.email || "إيميلك"}`)}>
                <Mail size={15} />{tx("Email me the weekly digest", "ابعتلي الملخص الأسبوعي")}
              </Button>
              <AskIdrak q={tx("Write a short paragraph summarising this month for my business partner.",
                              "اكتبلي فقرة قصيرة بتلخص هالشهر لشريكي بالشغل.")} />
            </>}
          />
          {cat.isLoading ? <CatalogSkeleton /> : <CatalogGrid reports={cat.data?.reports || []} onOpen={setOpenId} />}
        </>
      )}
    </div>
  );
}
