"use client";
import { Suspense } from "react";
import dynamic from "next/dynamic";
import { PlugZap, Upload } from "lucide-react";
import { useTx } from "@/i18n";
import { PageHeader } from "@/components/app/kit";
import { Skeleton } from "@/components/ui";
import { PageTabs, TabPanel, useTabParam, type TabDef } from "@/components/workspace/PageTabs";
import UploadTab from "@/components/workspace/data/UploadTab";

const loading = () => <div className="space-y-3"><Skeleton className="h-9 w-full" /><Skeleton className="h-64 w-full" /></div>;
const ConnectTab = dynamic(() => import("@/components/workspace/data/ConnectTab"), { loading });

const TABS = [
  { value: "upload", en: "Upload files", ar: "رفع الملفات", icon: Upload },
  { value: "connect", en: "Connect a system", ar: "ربط نظام", icon: PlugZap },
] as const satisfies readonly TabDef<"upload" | "connect">[];

export default function DataPage() {
  return <Suspense fallback={loading()}><Data /></Suspense>;
}

function Data() {
  const tx = useTx();
  const [tab, setTab] = useTabParam(TABS);
  return (
    <div>
      <PageHeader title={tx("Data", "البيانات")} />
      <PageTabs id="data-tabs" tabs={TABS} value={tab} onChange={setTab} label={tx("Data", "البيانات")} />
      <TabPanel value={tab}>
        {tab === "upload" && <UploadTab />}
        {tab === "connect" && <ConnectTab />}
      </TabPanel>
    </div>
  );
}
