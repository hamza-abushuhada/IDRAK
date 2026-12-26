"use client";
import { useState } from "react";
import Link from "next/link";
import { Clock, FlaskConical, Globe, KeyRound, FolderOpen, RefreshCw, Settings2, Sparkles, Store, XCircle } from "lucide-react";
import { useTx } from "@/i18n";
import { ApiError } from "@/lib/api";
import { timeAgo } from "@/lib/format";
import { Badge, Button } from "@/components/ui";
import { useHref } from "@/components/workspace/common";
import { useSession } from "@/components/app/session";
import { VendorLogo } from "@/components/app/connect/vendors";
import { friendlyError, instantUpdates, internalTools, stoppedUntilReconnected, unavailableKinds, updatesBy, type ConnectedSystem, syncReason } from "@/components/app/connect/model";
import { CHANNEL_UI, COVERAGE_UI, STATE_UI, byApiKey, pushed, syncSystem, useSystemLabels, vendorCode } from "@/components/app/connect/system";

export function SystemCard({ system, canManage, autoSync, onManage, onChanged }: {
  system: ConnectedSystem; canManage: boolean; autoSync: boolean; onManage: () => void; onChanged: () => void;
}) {
  const tx = useTx();
  const labels = useSystemLabels();
  const [syncing, setSyncing] = useState(false);
  const [error, setError] = useState("");
  const st = STATE_UI[system.state];
  const SI = st.icon;
  const own = pushed(system);
  const KindIcon = own ? (own.kind === "folder" ? FolderOpen : Globe) : system.kind === "lab" ? FlaskConical : system.kind === "demo" ? Sparkles : Store;
  const conns = system.channels.map((c) => c.conn);
  const missing = own ? [] : unavailableKinds(conns);
  const updates = updatesBy(conns);
  const instant = instantUpdates(conns);
  const { me } = useSession();
  const delayed = conns.map((c) => syncReason(c.status_detail?.sync)).find(Boolean) ?? null;
  const href = useHref();

  async function sync() {
    setSyncing(true); setError("");
    try {
      await syncSystem(system, tx);
    } catch (e) {
      setError(friendlyError(e instanceof ApiError ? e.status : undefined, tx.isAr));
    } finally { setSyncing(false); onChanged(); }
  }

  return (
    <div className="px-4 py-4 sm:px-5">
      <div className="flex flex-col gap-3 sm:flex-row sm:items-center">
        <div className="flex min-w-0 flex-1 items-start gap-3">
          {vendorCode(system) ? <VendorLogo code={vendorCode(system)!} name={labels.vendor(system)} />
            : <span className="grid size-11 shrink-0 place-items-center rounded-xl bg-terra-soft text-terra-2"><KindIcon size={20} /></span>}
          <div className="min-w-0 flex-1">
            <div className="flex flex-wrap items-center gap-2">
              <p className="truncate font-medium text-ink">{labels.name(system)}</p>
              <Badge tone={st.tone}><SI size={11} />{tx(st.en, st.ar)}</Badge>
              {system.kind === "lab" && <Badge tone="saffron">{tx("Test system", "نظام اختبار")}</Badge>}
              {byApiKey(system) && <Badge tone="neutral"><KeyRound size={11} />{tx("API key", "مفتاح API")}</Badge>}
              {system.kind === "demo" && <Badge tone="neutral">{tx("Sample data", "بيانات وهمية")}</Badge>}
            </div>
            <p className="mt-0.5 text-[12.5px] text-ink-3">{labels.vendor(system)}</p>
            <div className="mt-2 flex flex-wrap gap-x-4 gap-y-1 text-[12px] text-ink-3">
              {system.channels.map(({ channel, conn }) => {
                const ch = CHANNEL_UI[channel]; const CI = ch.icon; const on = conn.status !== "disconnected";
                return <span key={conn.id} className="inline-flex items-center gap-1"><CI size={12} className={on ? "text-olive" : "text-ink-3"} />{tx(ch.en, ch.ar)}{!on && <span>· {tx("off", "متوقف")}</span>}</span>;
              })}
              <span className="inline-flex items-center gap-1"><Clock size={12} />
                {own ? (system.lastSuccess
                  ? own.kind === "folder" ? tx(`Last invoice ${timeAgo(system.lastSuccess, tx.locale)}`, `آخر فاتورة ${timeAgo(system.lastSuccess, tx.locale)}`) : tx(`Last order ${timeAgo(system.lastSuccess, tx.locale)}`, `آخر طلب ${timeAgo(system.lastSuccess, tx.locale)}`)
                  : own.kind === "folder" ? tx("Waiting for the first invoice", "بنستنى أول فاتورة") : tx("Waiting for the first order", "بنستنى أول طلب"))
                  : system.lastSuccess ? tx(`Last sync ${timeAgo(system.lastSuccess, tx.locale)}`, `آخر مزامنة ${timeAgo(system.lastSuccess, tx.locale)}`) : tx("Not synced yet", "لم تتم المزامنة بعد")}
              </span>
              <span>{own && system.status !== "disconnected" ? tx("Arrives by itself", "بيوصل لحاله") : updates === "off" ? tx("Updates are off", "التحديثات متوقفة")
                : updates === "paused" ? tx("Updates are paused until you reconnect", "التحديثات متوقفة لحد ما تعيد الربط")
                : updates === "webhook" ? tx("Updates arrive on their own", "التحديثات تصل لحالها")
                : updates === "polling" || autoSync ? tx("Updates by itself about every 15 minutes", "بيتحدّث لحاله كل ربع ساعة تقريباً")
                : tx("Manual sync", "مزامنة يدوية")}</span>
            </div>
            {instant === "setting_up" && system.state !== "needs_reconnection" && (
              <p className="mt-2 text-[12px] text-ink-3">{tx("Instant updates are being set up with your shop.", "عم نجهّز التحديثات الفورية مع متجرك.")}</p>
            )}
            {instant === "problem" && system.state !== "needs_reconnection" && (
              <p className="mt-2 text-[12px] text-[#8a5d0e]">{tx("Your shop didn't accept instant updates, so IDRAK reads it on a schedule. Nothing is missed, and IDRAK tries again by itself.", "متجرك ما قبل التحديثات الفورية، فإدراك بيقرأه على مواعيد. ما في إشي بيضيع، وإدراك بيجرّب مرة ثانية لحاله.")}</p>
            )}
            {missing.length > 0 && (
              <p className="mt-2 text-[12px] text-ink-3">
                {tx(`This system doesn't provide: ${missing.map((k) => COVERAGE_UI[k].en.toLowerCase()).join(", ")}. IDRAK leaves those blank rather than showing them as zero.`,
                  `هذا النظام لا يوفّر: ${missing.map((k) => COVERAGE_UI[k].ar).join("، ")}. إدراك يتركها فارغة بدل إظهارها كصفر.`)}
              </p>
            )}
            {system.state === "needs_reconnection" && !error && (
              <p className="mt-2 text-[12.5px] text-danger">
                {conns.some(stoppedUntilReconnected)
                  ? tx("This system needs to be connected again before new sales can arrive.", "لازم يُعاد ربط هذا النظام قبل ما توصل مبيعات جديدة.")
                  : tx("Connect this system again to give IDRAK a permission it now needs. Your sales keep arriving meanwhile.", "أعد ربط هذا النظام لتعطي إدراك صلاحية صار يحتاجها. مبيعاتك بتضل توصل بالأثناء.")}
              </p>
            )}
            {system.state === "update_delayed" && !error && (
              <p className="mt-2 text-[12.5px] text-[#8a5d0e]">{system.openErrors
                && !delayed ? tx("Some records haven't come in yet. IDRAK keeps trying by itself.", "في سجلات لسّا ما وصلت. إدراك عم يجرّب لحاله.")
                : tx(delayed?.en ?? "The latest updates haven't arrived yet. IDRAK keeps trying by itself.", delayed?.ar ?? "آخر التحديثات لسّا ما وصلت. إدراك عم يجرّب لحاله.")}</p>
            )}
            {system.state === "needs_review" && !error && (
              <p className="mt-2 text-[12.5px] text-[#8a5d0e]">
                {tx("Sales and stock are arriving. A few records wait for your answer.", "المبيعات والمخزون عم يوصلوا. في كم سجل مستني جوابك.")}{" "}
                <Link href={href("/app/integrations/review")} className="font-medium text-terra underline underline-offset-2">{tx("See the questions", "شوف الأسئلة")}</Link>
              </p>
            )}
          </div>
        </div>
        <div className="flex gap-2 sm:shrink-0">
          {canManage && !own && system.status !== "disconnected" && (internalTools(me) || !autoSync) && (
            <Button size="sm" loading={syncing} onClick={sync} data-basira="pos-sync-now"><RefreshCw size={14} />{tx("Sync now", "مزامنة الآن")}</Button>
          )}
          <Button size="sm" variant="secondary" onClick={onManage}><Settings2 size={14} />{tx("Manage connection", "إدارة الاتصال")}</Button>
        </div>
      </div>
      {error && (
        <div role="alert" className="mt-3 flex flex-wrap items-center gap-2 rounded-lg bg-danger/10 p-3 text-[12.5px] text-danger">
          <XCircle size={14} /><span className="flex-1">{tx("Sync failed: ", "فشلت المزامنة: ")}{error}</span>
          <Button size="sm" variant="secondary" onClick={sync} loading={syncing}>{tx("Retry", "إعادة المحاولة")}</Button>
        </div>
      )}
    </div>
  );
}
