"use client";
import { Suspense } from "react";
import dynamic from "next/dynamic";
import { LineChart, Siren, Store, UserRound } from "lucide-react";
import { useTx } from "@/i18n";
import { PageHeader } from "@/components/app/kit";
import { Skeleton } from "@/components/ui";
import { PageTabs, TabPanel, useTabParam, type TabDef } from "@/components/workspace/PageTabs";
import LeaksTab from "@/components/workspace/insights/LeaksTab";

const loading = () => <div className="space-y-3"><Skeleton className="h-9 w-full" /><Skeleton className="h-64 w-full" /></div>;
const ForecastTab = dynamic(() => import("@/components/workspace/insights/ForecastTab"), { loading });
const BranchesTab = dynamic(() => import("@/components/workspace/operations/BranchesTab"), { loading });
const EmployeesTab = dynamic(() => import("@/components/workspace/operations/EmployeesTab"), { loading });

const TABS = [
  { value: "leaks", en: "Money leaks", ar: "وين عم تخسر", icon: Siren },
  { value: "forecast", en: "Forecast", ar: "التوقعات", icon: LineChart },
  { value: "branches", en: "Branches", ar: "الفروع", icon: Store },
  { value: "employees", en: "Employees", ar: "الموظفين", icon: UserRound },
] as const satisfies readonly TabDef<"leaks" | "forecast" | "branches" | "employees">[];

export default function InsightsPage() {
  return <Suspense fallback={loading()}><Insights /></Suspense>;
}

function Insights() {
  const tx = useTx();
  const [tab, setTab] = useTabParam(TABS);
  return (
    <div>
      <PageHeader title={tx("Insights", "التحليلات")} />
      <PageTabs id="insights-tabs" tabs={TABS} value={tab} onChange={setTab} label={tx("Insights", "التحليلات")} />
      <TabPanel value={tab}>
        {tab === "leaks" && <LeaksTab />}
        {tab === "forecast" && <ForecastTab />}
        {tab === "branches" && <BranchesTab />}
        {tab === "employees" && <EmployeesTab />}
      </TabPanel>
    </div>
  );
}
