"use client";
import { AlertTriangle, CheckCircle2, CircleOff, Clock, Globe, PlugZap, RefreshCw, ShoppingBag } from "lucide-react";
import { useTx } from "@/i18n";
import { api } from "@/lib/api";
import { toast } from "@/components/ui/toast";
import { type Channel, type ConnectedSystem, type ConnState, type Counts, type CoverageKind } from "@/components/app/connect/model";

export const STATE_UI: Record<ConnState, { tone: "olive" | "saffron" | "neutral" | "danger" | "sky"; en: string; ar: string; icon: React.ComponentType<{ size?: number }> }> = {
  connected: { tone: "olive", en: "Connected", ar: "متصل", icon: CheckCircle2 },
  syncing: { tone: "sky", en: "Syncing", ar: "جاري المزامنة", icon: RefreshCw },
  needs_review: { tone: "saffron", en: "Question for you", ar: "سؤال إلك", icon: AlertTriangle },
  update_delayed: { tone: "saffron", en: "Update delayed", ar: "تأخر التحديث", icon: Clock },
  needs_reconnection: { tone: "danger", en: "Needs reconnection", ar: "يتطلب إعادة الاتصال", icon: AlertTriangle },
  disconnected: { tone: "neutral", en: "Not connected", ar: "غير متصل", icon: CircleOff },
};
export const COVERAGE_UI: Record<CoverageKind, { en: string; ar: string }> = {
  sales: { en: "Sales", ar: "المبيعات" },
  catalog: { en: "Products", ar: "الأصناف" },
  inventory: { en: "Stock", ar: "المخزون" },
  cost: { en: "Cost of goods", ar: "كلفة البضاعة" },
  customers: { en: "Customers", ar: "الزبائن" },
  employees: { en: "Staff", ar: "الموظفون" },
  expenses: { en: "Expenses", ar: "المصاريف" },
};
export const CHANNEL_UI: Record<Channel, { en: string; ar: string; icon: React.ComponentType<{ size?: number; className?: string }> }> = {
  in_store: { en: "Cashier", ar: "الكاشير", icon: ShoppingBag },
  online: { en: "Online store", ar: "المتجر الإلكتروني", icon: Globe },
  other: { en: "Sales source", ar: "مصدر مبيعات", icon: PlugZap },
};

export function useSystemLabels() {
  const tx = useTx();
  return {
    name: (s: ConnectedSystem) => s.customName
      ?? (s.kind === "lab" ? tx(`Test shop ${s.ordinal}`, `محل تجريبي ${s.ordinal}`)
        : s.kind === "demo" ? tx("Demo POS", "كاشير تجريبي") : tx(`Sales system ${s.ordinal}`, `نظام مبيعات ${s.ordinal}`)),
    vendor: (s: ConnectedSystem) => s.kind === "lab" ? "IDRAK Connect Lab" : s.kind === "demo" ? tx("Demo POS", "كاشير تجريبي")
      : tx(s.channels[0].conn.provider_name, s.channels[0].conn.provider_name_ar || s.channels[0].conn.provider_name),
  };
}

export function vendorCode(system: ConnectedSystem): string | null {
  for (const code of ["loyverse", "woocommerce"]) {
    if (system.channels.some((c) => c.conn.provider_code === code)) return code;
  }
  return null;
}
type Pushed = { kind: "folder" | "store"; id: string };

export function pushed(system: ConnectedSystem): Pushed | null {
  const conn = system.channels[0].conn;
  return conn.provider_code === "file_export" ? { kind: "folder", id: conn.id } : conn.provider_code === "store_api" ? { kind: "store", id: conn.id } : null;
}
export const byApiKey = (system: ConnectedSystem) => system.channels.some((c) => !!c.conn.config?.store_api_key);

export async function syncSystem(system: ConnectedSystem, tx: ReturnType<typeof useTx>) {
  const totals: Counts = { imported: 0, updated: 0, failed: 0 };
  let queued = false, running = false;
  for (const { conn } of system.channels.filter((c) => c.conn.status !== "disconnected")) {
    const r = await api<{ sync?: Counts & { status?: string } }>(`/integrations/connections/${conn.id}/sync`, { method: "POST" });
    if (r.sync?.status === "queued") queued = true;
    if (r.sync?.status === "already_running") running = true;
    totals.imported! += r.sync?.imported ?? 0; totals.updated! += r.sync?.updated ?? 0; totals.failed! += r.sync?.failed ?? 0;
  }
  if (queued) {
    toast(tx("Sync queued", "تمت جدولة المزامنة"), tx("Sync will continue in the background.", "ستستمر المزامنة في الخلفية."), "ok");
    return;
  }
  if (running) {
    toast(tx("Already syncing", "المزامنة شغّالة"), tx("This system is being read right now. There is nothing else to start.", "عم نقرأ هذا النظام هلأ. ما في إشي ثاني تشغّله."), "ok");
    return;
  }
  toast(tx("Sync complete", "تمت المزامنة"),
    totals.imported || totals.updated ? tx(`${totals.imported} new · ${totals.updated} updated`, `${totals.imported} جديد · ${totals.updated} محدّث`) : tx("Everything is already up to date.", "كل شيء محدّث بالفعل."), "ok");
}
