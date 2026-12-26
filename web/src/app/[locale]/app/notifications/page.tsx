"use client";
import { Suspense, useMemo } from "react";
import dynamic from "next/dynamic";
import { BellRing, Inbox } from "lucide-react";
import { useTx } from "@/i18n";
import { PageHeader } from "@/components/app/kit";
import { useSession } from "@/components/app/session";
import { Skeleton } from "@/components/ui";
import { PageTabs, TabPanel, useTabParam, type TabDef } from "@/components/workspace/PageTabs";
import InboxTab from "@/components/workspace/notifications/InboxTab";

const loading = () => <div className="space-y-3"><Skeleton className="h-9 w-full" /><Skeleton className="h-64 w-full" /></div>;
const AlertRulesTab = dynamic(() => import("@/components/workspace/notifications/AlertRulesTab"), { loading });

const TABS = [
  { value: "inbox", en: "Inbox", ar: "الوارد", icon: Inbox },
  { value: "rules", en: "Alert rules", ar: "قواعد التنبيه", icon: BellRing, min: "accountant" },
] as const satisfies readonly TabDef<"inbox" | "rules">[];

export default function NotificationsPage() {
  return <Suspense fallback={loading()}><Notifications /></Suspense>;
}

function Notifications() {
  const tx = useTx();
  const { can } = useSession();
  const finance = can("accountant");
  const tabs = useMemo(() => TABS.filter((t) => finance || !("min" in t)), [finance]);
  const [tab, setTab] = useTabParam(tabs);
  return (
    <div>
      <PageHeader title={tx("Notifications", "الإشعارات")} />
      {tabs.length > 1 && <PageTabs id="notifications-tabs" tabs={tabs} value={tab} onChange={setTab} label={tx("Notifications", "الإشعارات")} />}
      <TabPanel value={tab}>
        {tab === "inbox" && <InboxTab />}
        {tab === "rules" && <AlertRulesTab />}
      </TabPanel>
    </div>
  );
}
