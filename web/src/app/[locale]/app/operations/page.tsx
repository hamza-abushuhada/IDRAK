"use client";
import { Suspense } from "react";
import dynamic from "next/dynamic";
import { Store, UserRound } from "lucide-react";
import { useTx } from "@/i18n";
import { PageHeader } from "@/components/app/kit";
import { Skeleton } from "@/components/ui";
import { PageTabs, TabPanel, useTabParam, type TabDef } from "@/components/workspace/PageTabs";
import BranchesTab from "@/components/workspace/operations/BranchesTab";

const loading = () => <div className="space-y-3"><Skeleton className="h-9 w-full" /><Skeleton className="h-64 w-full" /></div>;
const EmployeesTab = dynamic(() => import("@/components/workspace/operations/EmployeesTab"), { loading });

const TABS = [
  { value: "branches", en: "Branches", ar: "الفروع", icon: Store },
  { value: "employees", en: "Employees", ar: "الموظفين", icon: UserRound },
] as const satisfies readonly TabDef<"branches" | "employees">[];

export default function OperationsPage() {
  return <Suspense fallback={loading()}><Operations /></Suspense>;
}

function Operations() {
  const tx = useTx();
  const [tab, setTab] = useTabParam(TABS);

  return (
    <div>
      <PageHeader
        eyebrow={tx("Business", "الأعمال")}
        title={tx("Operations", "العمليات")}
        subtitle={tx("How the shop runs day to day: each branch's performance, and how each person on the till is selling.",
          "كيف ماشي الشغل يوم بيوم: أداء كل فرع، وكيف كل موظف عالكاشير عم يبيع.")}
      />
      <PageTabs id="operations-tabs" tabs={TABS} value={tab} onChange={setTab} label={tx("Operations", "العمليات")} />
      <TabPanel value={tab}>
        {tab === "branches" && <BranchesTab />}
        {tab === "employees" && <EmployeesTab />}
      </TabPanel>
    </div>
  );
}
