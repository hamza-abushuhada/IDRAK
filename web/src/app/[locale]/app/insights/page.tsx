"use client";
import { Suspense } from "react";
import dynamic from "next/dynamic";
import { Bell, Gauge, Goal, LineChart, Siren } from "lucide-react";
import { useTx } from "@/i18n";
import { PageHeader } from "@/components/app/kit";
import { Skeleton } from "@/components/ui";
import { PageTabs, TabPanel, useTabParam, type TabDef } from "@/components/workspace/PageTabs";
import InsightsOverviewTab from "@/components/workspace/insights/OverviewTab";

const loading = () => <div className="space-y-3"><Skeleton className="h-9 w-full" /><Skeleton className="h-64 w-full" /></div>;
const LeaksTab = dynamic(() => import("@/components/workspace/insights/LeaksTab"), { loading });
const ForecastTab = dynamic(() => import("@/components/workspace/insights/ForecastTab"), { loading });
const GoalsTab = dynamic(() => import("@/components/workspace/insights/GoalsTab"), { loading });
const AlertsTab = dynamic(() => import("@/components/workspace/insights/AlertsTab"), { loading });

const TABS = [
  { value: "overview", en: "Overview", ar: "نظرة عامة", icon: Gauge },
  { value: "leaks", en: "Money leaks", ar: "تسرب الأرباح", icon: Siren },
  { value: "forecast", en: "Forecast", ar: "التوقعات", icon: LineChart },
  { value: "goals", en: "Goals", ar: "الأهداف", icon: Goal },
  { value: "alerts", en: "Alerts", ar: "التنبيهات", icon: Bell },
] as const satisfies readonly TabDef<"overview" | "leaks" | "forecast" | "goals" | "alerts">[];

export default function InsightsPage() {
  return <Suspense fallback={loading()}><Insights /></Suspense>;
}

function Insights() {
  const tx = useTx();
  const [tab, setTab] = useTabParam(TABS);

  return (
    <div>
      <PageHeader
        eyebrow={tx("Intelligence", "التحليلات")}
        title={tx("Insights", "الرؤى والتحليلات")}
        subtitle={tx("What the numbers are telling you to do next — and what to watch while you do it.",
          "شو الأرقام بتقلّك تعمل بعدين — وشو تراقب وأنت عم تعمله.")}
      />
      <PageTabs id="insights-tabs" tabs={TABS} value={tab} onChange={setTab} label={tx("Insights", "الرؤى والتحليلات")} />
      <TabPanel value={tab}>
        {tab === "overview" && <InsightsOverviewTab onOpenTab={setTab} />}
        {tab === "leaks" && <LeaksTab />}
        {tab === "forecast" && <ForecastTab />}
        {tab === "goals" && <GoalsTab />}
        {tab === "alerts" && <AlertsTab />}
      </TabPanel>
    </div>
  );
}
