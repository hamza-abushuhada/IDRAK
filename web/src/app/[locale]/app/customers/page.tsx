"use client";
import { Suspense } from "react";
import dynamic from "next/dynamic";
import { BarChart3, Gauge, Users } from "lucide-react";
import { useTx } from "@/i18n";
import { PageHeader } from "@/components/app/kit";
import { Skeleton } from "@/components/ui";
import { PageTabs, TabPanel, useTabParam, type TabDef } from "@/components/workspace/PageTabs";
import CustomersOverviewTab from "@/components/workspace/customers/OverviewTab";

const loading = () => <div className="space-y-3"><Skeleton className="h-9 w-full" /><Skeleton className="h-64 w-full" /></div>;
const CustomersTab = dynamic(() => import("@/components/workspace/customers/CustomersTab"), { loading });
const CustomerInsightsTab = dynamic(() => import("@/components/workspace/customers/InsightsTab"), { loading });

const TABS = [
  { value: "overview", en: "Overview", ar: "نظرة عامة", icon: Gauge },
  { value: "customers", en: "Customers", ar: "قائمة الزبائن", icon: Users },
  { value: "insights", en: "Insights", ar: "تحليلات الزبائن", icon: BarChart3 },
] as const satisfies readonly TabDef<"overview" | "customers" | "insights">[];

export default function CustomersPage() {
  return <Suspense fallback={loading()}><Customers /></Suspense>;
}

function Customers() {
  const tx = useTx();
  const [tab, setTab] = useTabParam(TABS);

  return (
    <div>
      <PageHeader
        eyebrow={tx("Business", "الأعمال")}
        title={tx("Customers", "الزبائن")}
        subtitle={tx("Who buys from you, how often, and who is worth a call this week.",
          "مين بيشتري منك، وكل قديش، ومين بستاهل تتصل فيه هالأسبوع.")}
      />
      <PageTabs id="customers-tabs" tabs={TABS} value={tab} onChange={setTab} label={tx("Customers", "الزبائن")} />
      <TabPanel value={tab}>
        {tab === "overview" && <CustomersOverviewTab onOpenTab={setTab} />}
        {tab === "customers" && <CustomersTab />}
        {tab === "insights" && <CustomerInsightsTab />}
      </TabPanel>
    </div>
  );
}
