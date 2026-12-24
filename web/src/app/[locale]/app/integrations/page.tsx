"use client";
import { useEffect, useState } from "react";
import Link from "next/link";
import clsx from "clsx";
import { useQueryClient } from "@tanstack/react-query";
import {
  AlertTriangle, CheckCircle2, CircleOff, Clock, FlaskConical, Globe, Info, KeyRound, Pencil, PlugZap, Plus,
  RefreshCw, Settings2, ShoppingBag, Sparkles, Store, Trash2, Unplug, Upload, XCircle,
} from "lucide-react";
import { useTx } from "@/i18n";
import { api, ApiError } from "@/lib/api";
import { useApiQuery } from "@/lib/useApi";
import { date, timeAgo } from "@/lib/format";
import { toast } from "@/components/ui/toast";
import { PageHeader, Section, ErrorBox } from "@/components/app/kit";
import { Badge, Button, Card, Empty, Input, Skeleton } from "@/components/ui";
import { Drawer, useHref } from "@/components/workspace/common";
import { useSession } from "@/components/app/session";
import { RoleGate } from "@/components/insights/common";
import ConnectWizard, { type Choice } from "@/components/app/connect/ConnectWizard";
import { VendorLogo } from "@/components/app/connect/vendors";
import { takeFlash, type Flash } from "@/components/app/connect/pending";
import {
  friendlyError, groupSystems, instantUpdates, internalParam, internalTools, shopAddress, stoppedUntilReconnected, systemAutoSync, unavailableKinds, updatesBy,
  type Channel, type ConnectedSystem, type Connection, type ConnState, type Counts, type CoverageKind, type Job,
  syncReason,
  type Provider,
} from "@/components/app/connect/model";

/** The four client-facing states (T5.2), each driven by real data: a live job
 *  row, a recorded error, an insufficient consent, or a `last_success_at` that
 *  has gone stale. No percentage and no invented "up to date". */
const STATE_UI: Record<ConnState, { tone: "olive" | "saffron" | "neutral" | "danger" | "sky"; en: string; ar: string; icon: React.ComponentType<{ size?: number }> }> = {
  connected: { tone: "olive", en: "Connected", ar: "متصل", icon: CheckCircle2 },
  syncing: { tone: "sky", en: "Syncing", ar: "جاري المزامنة", icon: RefreshCw },
  needs_review: { tone: "saffron", en: "Question for you", ar: "سؤال إلك", icon: AlertTriangle },
  update_delayed: { tone: "saffron", en: "Update delayed", ar: "تأخر التحديث", icon: Clock },
  needs_reconnection: { tone: "danger", en: "Needs reconnection", ar: "يتطلب إعادة الاتصال", icon: AlertTriangle },
  disconnected: { tone: "neutral", en: "Not connected", ar: "غير متصل", icon: CircleOff },
};
/** What a link brings, in the merchant's words. "Unavailable" is said plainly,
 *  because a platform that keeps no cost of goods must never look like a zero. */
const COVERAGE_UI: Record<CoverageKind, { en: string; ar: string }> = {
  sales: { en: "Sales", ar: "المبيعات" },
  catalog: { en: "Products", ar: "الأصناف" },
  inventory: { en: "Stock", ar: "المخزون" },
  cost: { en: "Cost of goods", ar: "كلفة البضاعة" },
  customers: { en: "Customers", ar: "الزبائن" },
  employees: { en: "Staff", ar: "الموظفون" },
  expenses: { en: "Expenses", ar: "المصاريف" },
};
const CHANNEL_UI: Record<Channel, { en: string; ar: string; icon: React.ComponentType<{ size?: number; className?: string }> }> = {
  in_store: { en: "Cashier", ar: "الكاشير", icon: ShoppingBag },
  online: { en: "Online store", ar: "المتجر الإلكتروني", icon: Globe },
  other: { en: "Sales source", ar: "مصدر مبيعات", icon: PlugZap },
};

function useSystemLabels() {
  const tx = useTx();
  return {
    name: (s: ConnectedSystem) => s.customName
      ?? (s.kind === "lab" ? tx(`Test shop ${s.ordinal}`, `محل تجريبي ${s.ordinal}`)
        : s.kind === "demo" ? tx("Demo POS", "كاشير تجريبي") : tx(`Sales system ${s.ordinal}`, `نظام مبيعات ${s.ordinal}`)),
    vendor: (s: ConnectedSystem) => s.kind === "lab" ? "IDRAK Connect Lab" : s.kind === "demo" ? tx("Demo POS", "كاشير تجريبي")
      : tx(s.channels[0].conn.provider_name, s.channels[0].conn.provider_name_ar || s.channels[0].conn.provider_name),
  };
}

export default function IntegrationsPage() {
  return <RoleGate min="manager"><IntegrationsScreen /></RoleGate>;
}

function IntegrationsScreen() {
  const tx = useTx();
  const qc = useQueryClient();
  const { can, me } = useSession();
  const canManage = can("manager");
  // The server leaves IDRAK's own test connectors out of both lists; IDRAK
  // support asks for them with ?internal=1. Existing connections are untouched either way.
  const internal = internalParam(me);
  const providersQ = useApiQuery<Provider[]>(`/integrations/providers${internal}`);
  const statusQ = useApiQuery<{ auto_sync_active: boolean; lab_linking?: boolean; loyverse_available?: boolean; store_key_available?: boolean; woocommerce_available?: boolean }>("/integrations/status");
  const connsQ = useApiQuery<Connection[]>(`/integrations/connections${internal}`, { refetchInterval: 15000, refetchOnWindowFocus: true });
  // Conflicts were recorded from the first batch and shown to nobody until T4.1.
  const conflictsQ = useApiQuery<{ open: number }>("/integrations/conflicts/summary", { refetchInterval: 60000 });
  const [wizard, setWizard] = useState<{ open: boolean; choice: Choice | null; shopUrl?: string }>({ open: false, choice: null });
  const storeKeys = !!statusQ.data?.store_key_available;
  const reviewHref = useHref()("/app/integrations/review");
  const [manageKey, setManageKey] = useState<string | null>(null);
  // Success message after returning from the POS approval (set by the callback page).
  const [flash, setFlash] = useState<Flash | null>(null);
  useEffect(() => {
    const value = takeFlash();
    // eslint-disable-next-line react-hooks/set-state-in-effect -- one-time read of tab storage after mount
    if (value) setFlash(value);
  }, []);
  const systems = connsQ.data ? groupSystems(connsQ.data) : undefined;
  const managed = systems?.find((s) => s.key === manageKey) ?? null;
  const refresh = () => {
    void qc.invalidateQueries({ predicate: (q) => /^\/(integrations\/connections|ws\/)/.test(String(q.queryKey[1] || "")) });
  };
  const autoSync = statusQ.data?.auto_sync_active;
  const labLinking = !!statusQ.data?.lab_linking;
  // "Try again" from an expired or failed approval returns here with ?connect=lab.
  useEffect(() => {
    if (!canManage || !labLinking) return;
    const params = new URLSearchParams(window.location.search);
    if (params.get("connect") !== "lab") return;
    params.delete("connect");
    window.history.replaceState(null, "", window.location.pathname + (params.size ? `?${params}` : ""));
    // eslint-disable-next-line react-hooks/set-state-in-effect -- one-time read of the URL after mount
    setWizard({ open: true, choice: "lab" });
  }, [canManage, labLinking]);

  return (
    <div>
      <PageHeader
        eyebrow={tx("Integrations", "التكاملات")}
        title="IDRAK Connect"
        subtitle={tx("Connect your sales systems to IDRAK and follow your data from one place.", "اربط أنظمة مبيعاتك بإدراك وتابع بياناتك من مكان واحد")}
        actions={canManage ? (
          <Button onClick={() => setWizard({ open: true, choice: null })} data-basira="connect-new"><Plus size={16} />
            {/* Several shops, several tills, several accounts of the same platform:
                once one is linked, the same button plainly says it links another. */}
            {systems?.length ? tx("Connect another account", "ربط حساب آخر") : tx("Connect a new system", "ربط نظام جديد")}</Button>
        ) : undefined}
      />

      {flash && (
        <div role="status" className="mb-5 flex items-start gap-2 rounded-xl border border-olive/30 bg-olive-soft p-3 text-[13.5px] text-ink">
          <CheckCircle2 size={17} className="mt-0.5 shrink-0 text-olive" />
          <p className="flex-1">
            {flash.name ? tx(`“${flash.name}” is now linked and appears under your connected systems.`, `تم ربط «${flash.name}» بنجاح وأصبح ضمن أنظمتك المرتبطة.`)
              : tx("Your shop is now linked and appears under your connected systems.", "تم ربط محلك بنجاح وأصبح ضمن أنظمتك المرتبطة.")}
            {!flash.ok && " " + tx("The connection check hasn't passed yet: open “Manage connection” to test it again.", "لم ينجح فحص الاتصال بعد: افتح «إدارة الاتصال» لإعادة الاختبار.")}
          </p>
          <button type="button" onClick={() => setFlash(null)} className="text-ink-3 hover:text-ink" aria-label={tx("Dismiss", "إغلاق")}><XCircle size={16} /></button>
        </div>
      )}

      {autoSync === false && !systems?.some((s) => systemAutoSync(s, false)) && (
        <p className="mb-5 flex items-start gap-2 rounded-xl border border-line bg-paper-2/60 p-3 text-[13px] text-ink-2" role="note">
          <Info size={16} className="mt-0.5 shrink-0 text-ink-3" />
          {tx("Syncing is manual in this environment: press “Sync now” to bring in the latest sales.", "المزامنة في هذه البيئة يدوية: اضغط «مزامنة الآن» لجلب أحدث المبيعات.")}
        </p>
      )}

      {!!conflictsQ.data?.open && (
        <Card className="mb-5 flex flex-wrap items-center justify-between gap-3 p-4">
          <span className="flex items-start gap-2 text-[13.5px] text-ink-2">
            <AlertTriangle size={17} className="mt-0.5 shrink-0 text-saffron" />
            {tx(`${conflictsQ.data.open} question(s) for you, for example which of your products an item is. Everything else from your systems is already in.`,
              `${conflictsQ.data.open} سؤال إلك، مثلاً أي صنف من أصنافك هو صنف معيّن. كل الباقي من أنظمتك وصل.`)}
          </span>
          <Button size="sm" variant="secondary" href={reviewHref}>
            {tx("Answer them", "جاوب عليهم")}
          </Button>
        </Card>
      )}

      <Section id="pos-connections" title={tx("Your connected systems", "أنظمتك المرتبطة")}
        subtitle={tx("Sales systems linked to this business.", "أنظمة المبيعات المرتبطة بهذه المؤسسة.")} className="mb-6" bodyClass="p-0">
        {connsQ.error ? (
          <div className="p-5"><ErrorBox error={connsQ.error} retry={() => connsQ.refetch()} /></div>
        ) : !systems ? (
          <div className="space-y-3 p-5">{[0, 1].map((i) => <Skeleton key={i} className="h-24 w-full" />)}</div>
        ) : !systems.length ? (
          <Empty icon={<PlugZap size={28} />} title={tx("No systems connected yet", "لا توجد أنظمة مرتبطة بعد")}
            body={canManage
              ? tx("Connect your POS or online store to bring your sales into IDRAK automatically.", "اربط نظام الكاشير أو متجرك الإلكتروني لتصل مبيعاتك إلى إدراك تلقائيًا.")
              : tx("Ask a manager of this business to connect a sales system.", "اطلب من مدير المؤسسة ربط نظام مبيعات.")}
            action={canManage ? <Button onClick={() => setWizard({ open: true, choice: null })}><Plus size={16} />{tx("Connect a new system", "ربط نظام جديد")}</Button> : undefined} />
        ) : (
          <div className="divide-y divide-line/60">
            {systems.map((s) => <SystemCard key={s.key} system={s} canManage={canManage} autoSync={systemAutoSync(s, !!autoSync)} onManage={() => setManageKey(s.key)} onChanged={refresh} />)}
          </div>
        )}
      </Section>

      <Card className="flex flex-col items-start justify-between gap-3 p-5 sm:flex-row sm:items-center">
        <div className="flex items-start gap-3">
          <span className="grid size-10 shrink-0 place-items-center rounded-lg bg-sand text-ink-2"><Upload size={18} /></span>
          <div>
            <p className="font-serif text-[15px] text-ink">{tx("Prefer to upload a file?", "تفضّل رفع ملف؟")}</p>
            <p className="mt-0.5 text-[12.5px] text-ink-3">{tx("Excel and CSV import keeps working alongside connected systems.", "استيراد Excel وCSV يبقى متاحًا بجانب الأنظمة المرتبطة.")}</p>
          </div>
        </div>
        <Button href="/app/data" variant="secondary" size="sm">{tx("Go to file import", "الانتقال لرفع الملفات")}</Button>
      </Card>

      {canManage && (
        <ConnectWizard key={`${wizard.choice}-${wizard.open}`} open={wizard.open} initialChoice={wizard.choice} initialShopUrl={wizard.shopUrl} labLinking={labLinking} loyverseAvailable={!!statusQ.data?.loyverse_available}
          storeKeyAvailable={storeKeys} wooAvailable={!!statusQ.data?.woocommerce_available}
          onOpenChange={(o) => setWizard((w) => ({ ...w, open: o }))} providers={providersQ.data} onConnected={refresh} />
      )}
      {managed && (
        <ManageSystem system={managed} canManage={canManage} autoSync={systemAutoSync(managed, !!autoSync)} labLinking={labLinking} storeKeys={storeKeys}
          onClose={() => setManageKey(null)} onChanged={refresh}
          onReconnect={(choice) => { setManageKey(null); setWizard({ open: true, choice, shopUrl: choice === "woocommerce" ? shopAddress(managed.channels.map((c) => c.conn)) : undefined }); }} />
      )}
    </div>
  );
}

/** Official logo for systems of a real vendor (Loyverse today); null keeps the generic icon. */
function vendorCode(system: ConnectedSystem): string | null {
  for (const code of ["loyverse", "woocommerce"]) {
    if (system.channels.some((c) => c.conn.provider_code === code)) return code;
  }
  return null;
}
const byApiKey = (system: ConnectedSystem) => system.channels.some((c) => !!c.conn.config?.store_api_key);

async function syncSystem(system: ConnectedSystem, tx: ReturnType<typeof useTx>) {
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

function SystemCard({ system, canManage, autoSync, onManage, onChanged }: {
  system: ConnectedSystem; canManage: boolean; autoSync: boolean; onManage: () => void; onChanged: () => void;
}) {
  const tx = useTx();
  const labels = useSystemLabels();
  const [syncing, setSyncing] = useState(false);
  const [error, setError] = useState("");
  const st = STATE_UI[system.state];
  const SI = st.icon;
  const KindIcon = system.kind === "lab" ? FlaskConical : system.kind === "demo" ? Sparkles : Store;
  const conns = system.channels.map((c) => c.conn);
  const missing = unavailableKinds(conns);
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
                {system.lastSuccess ? tx(`Last sync ${timeAgo(system.lastSuccess, tx.locale)}`, `آخر مزامنة ${timeAgo(system.lastSuccess, tx.locale)}`) : tx("Not synced yet", "لم تتم المزامنة بعد")}
              </span>
              <span>{updates === "off" ? tx("Updates are off", "التحديثات متوقفة")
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
          {/* Sales arrive by themselves, so there is nothing for a merchant to press.
              IDRAK support keeps the button behind ?internal=1, and it stays where a
              deployment has no schedule at all. The server checks who is asking. */}
          {canManage && system.status !== "disconnected" && (internalTools(me) || !autoSync) && (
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

/** What this link brings and what it genuinely cannot, from the server's own
 *  derivation. Never a zero in place of something unavailable, and no technical
 *  term: a merchant reads "cost of goods", not a scope name. */
function CoverageList({ system }: { system: ConnectedSystem }) {
  const tx = useTx();
  const conns = system.channels.map((c) => c.conn).filter((c) => c.status !== "disconnected");
  const detail = conns.map((c) => c.status_detail).find(Boolean);
  if (!detail) return null;
  const kinds = (Object.keys(COVERAGE_UI) as CoverageKind[])
    .map((kind) => ({ kind, value: conns.map((c) => c.status_detail?.coverage?.[kind]).find(Boolean) }))
    .filter((row) => row.value);
  if (!kinds.length) return null;
  return (
    <section aria-labelledby="mg-coverage">
      <h4 id="mg-coverage" className="text-[13px] font-medium text-ink-2">{tx("What this brings in", "ما الذي يجلبه")}</h4>
      <ul className="mt-2 grid gap-1.5 sm:grid-cols-2">
        {kinds.map(({ kind, value }) => (
          <li key={kind} className="flex items-center gap-2 text-[12.5px]">
            {value === "yes" ? <CheckCircle2 size={14} className="shrink-0 text-olive" />
              : value === "partial" ? <AlertTriangle size={14} className="shrink-0 text-saffron" />
                : <CircleOff size={14} className="shrink-0 text-ink-3" />}
            <span className={value === "no" ? "text-ink-3" : "text-ink-2"}>
              {tx(COVERAGE_UI[kind].en, COVERAGE_UI[kind].ar)}
              {value === "partial" && <span className="text-ink-3"> · {tx("only where the shop tracks it", "فقط حيث يتابعه المتجر")}</span>}
              {value === "no" && <span className="text-ink-3"> · {tx("not available from this system", "غير متاح من هذا النظام")}</span>}
            </span>
          </li>
        ))}
      </ul>
      {detail.coverage && detail.coverage.cost !== "yes" && (
        <p className="mt-2 rounded-lg bg-saffron-soft/50 p-2.5 text-[12px] text-ink-2">
          {tx("Where this system doesn't say what your goods cost, profit on those sales is shown as incomplete — your sales and revenue figures are exact.",
            "لما هذا النظام ما بيذكر كلفة بضاعتك، الربح على هديك المبيعات بينعرض كناقص — أرقام مبيعاتك وإيرادك دقيقة.")}
        </p>
      )}
    </section>
  );
}

function ManageSystem({ system, canManage, autoSync, labLinking, storeKeys, onClose, onChanged, onReconnect }: {
  system: ConnectedSystem; canManage: boolean; autoSync: boolean; labLinking: boolean; storeKeys: boolean; onClose: () => void; onChanged: () => void;
  onReconnect: (choice: Choice) => void;
}) {
  const tx = useTx();
  const labels = useSystemLabels();
  const [name, setName] = useState(system.customName ?? "");
  const [busy, setBusy] = useState<"" | "rename" | "test" | "disconnect" | "sync" | "reconnect" | "remove">("");
  const [error, setError] = useState("");
  const [confirmOff, setConfirmOff] = useState(false);
  const [confirmRemove, setConfirmRemove] = useState(false);
  const apiKey = byApiKey(system);
  const { me } = useSession();
  const instant = instantUpdates(system.channels.map((c) => c.conn));
  const updates = updatesBy(system.channels.map((c) => c.conn));
  const [tests, setTests] = useState<Record<string, boolean | string>>({});
  const st = STATE_UI[system.state];
  const active = system.channels.filter((c) => c.conn.status !== "disconnected");
  const fail = (e: unknown) => setError(friendlyError(e instanceof ApiError ? e.status : undefined, tx.isAr));

  async function rename(event: React.FormEvent) {
    event.preventDefault();
    const value = name.trim(); if (!value) return;
    setBusy("rename"); setError("");
    try { for (const { conn } of system.channels) await api(`/integrations/connections/${conn.id}`, { method: "PATCH", json: { display_name: value } });
      toast(tx("Name saved", "تم حفظ الاسم"), "", "ok"); onChanged(); }
    catch (e) { fail(e); } finally { setBusy(""); }
  }
  async function runTests() {
    setBusy("test"); setError(""); setTests({});
    const out: Record<string, boolean | string> = {};
    for (const { conn } of active) {
      try { out[conn.id] = (await api<{ ok: boolean }>(`/integrations/connections/${conn.id}/test`, { method: "POST" })).ok; }
      catch (e) { out[conn.id] = friendlyError(e instanceof ApiError ? e.status : undefined, tx.isAr); }
      setTests({ ...out });
    }
    setBusy("");
  }
  async function sync() {
    setBusy("sync"); setError("");
    try { await syncSystem(system, tx); }
    catch (e) { fail(e); } finally { setBusy(""); onChanged(); }
  }
  // Demo POS reconnects in place (same sample source, no duplicates). A Lab shop always goes
  // back through its owner's approval: there is no shortcut that skips it.
  async function reconnectDemo() {
    setBusy("reconnect"); setError("");
    try { await api("/integrations/connections", { method: "POST", json: { provider_code: "demo" } });
      toast(tx("Reconnected", "تمت إعادة الربط"), "", "ok"); onChanged(); }
    catch (e) { fail(e); } finally { setBusy(""); }
  }
  async function disconnect() {
    setBusy("disconnect"); setError("");
    try { for (const { conn } of active) await api(`/integrations/connections/${conn.id}`, { method: "DELETE" });
      toast(tx("Disconnected", "تم قطع الاتصال"), tx("Your imported sales were kept.", "تم الاحتفاظ بمبيعاتك المستوردة."), "ok"); setConfirmOff(false); onChanged(); }
    catch (e) { fail(e); } finally { setBusy(""); }
  }
  // Remove = stop syncing + hide from your systems. Every imported invoice, return and the
  // history stay; linking the same system again later continues without duplicates.
  async function remove() {
    setBusy("remove"); setError("");
    try { for (const { conn } of system.channels) await api(`/integrations/connections/${conn.id}/remove`, { method: "POST" });
      toast(tx("System removed", "تمت إزالة النظام"), tx("Its sales, returns and history stay in IDRAK.", "بقيت مبيعاته ومرتجعاته وسجلاته في إدراك."), "ok");
      onChanged(); onClose(); }
    catch (e) { fail(e); setBusy(""); }
  }

  return (
    <Drawer open onOpenChange={(o) => { if (!o) onClose(); }} title={labels.name(system)}
      subtitle={<span className="inline-flex flex-wrap items-center gap-2">{labels.vendor(system)} <Badge tone={st.tone}>{tx(st.en, st.ar)}</Badge></span>}>
      {error && <p role="alert" className="mb-4 rounded-lg bg-danger/10 p-3 text-[13px] text-danger">{error}</p>}

      <CoverageList system={system} />

      <h4 className="mt-6 text-[13px] font-medium text-ink-2">{tx("Channels", "القنوات")}</h4>
      <ul className="mt-2 space-y-2">
        {system.channels.map(({ channel, conn }) => {
          const ch = CHANNEL_UI[channel]; const CI = ch.icon; const t = tests[conn.id];
          const connected = conn.status === "connected" && !conn.last_error && !conn.open_errors;
          return (
            <li key={conn.id} className="rounded-xl border border-line bg-paper p-3">
              <div className="flex flex-wrap items-center gap-2">
                <CI size={15} className="text-ink-2" /><span className="font-medium text-ink">{tx(ch.en, ch.ar)}</span>
                {(() => {
                  const cs = STATE_UI[conn.status_detail?.state ?? (conn.status === "disconnected" ? "disconnected" : connected ? "connected" : "update_delayed")];
                  return <Badge tone={cs.tone}>{tx(cs.en, cs.ar)}</Badge>;
                })()}
                {t !== undefined && (t === true ? <Badge tone="olive"><CheckCircle2 size={11} />{tx("Test passed", "الاختبار ناجح")}</Badge>
                  : <Badge tone="danger"><XCircle size={11} />{typeof t === "string" ? t : tx("Test failed", "فشل الاختبار")}</Badge>)}
              </div>
              <p className="mt-1 text-[12px] text-ink-3">
                {conn.last_success_at ? tx(`Last sync ${timeAgo(conn.last_success_at, tx.locale)}`, `آخر مزامنة ${timeAgo(conn.last_success_at, tx.locale)}`) : tx("Not synced yet", "لم تتم المزامنة بعد")}
                {" · "}{tx(`${conn.sync_count} syncs`, `${conn.sync_count} مزامنة`)}
                {!!conn.open_errors && <> · <span className="text-danger">{tx(`${conn.open_errors} records need review`, `${conn.open_errors} سجلّ يحتاج مراجعة`)}</span></>}
              </p>
              {/* The shop answers again, but the merchant still has to approve access: say so,
                  or "passed" beside "needs reconnection" reads as a contradiction. */}
              {t === true && conn.status_detail?.state === "needs_reconnection" && <p className="mt-1 text-[12px] text-ink-2">
                {tx("This system can be reached again. Connect it again below to restart updates.", "صار في وصول لهذا النظام. أعد ربطه من تحت لترجع التحديثات.")}
              </p>}
              {conn.history_from && <p className="mt-1 text-[12px] text-ink-2">
                {tx(`${conn.provider_name} shares this account's sales from ${date(conn.history_from, tx.locale)}. For older sales, upload a file in Data hub.`,
                    `${conn.provider_name_ar || conn.provider_name} بيشارك مبيعات هالحساب من ${date(conn.history_from, tx.locale)}. للمبيعات الأقدم، ارفع ملف من مركز البيانات.`)}
              </p>}
              {(() => {
                // Why it stopped, in the merchant's words. Production showed what
                // its absence costs: a store off the air for seven hours, its job
                // dead, and this line the only place that could have said so.
                const why = syncReason(conn.status_detail?.sync);
                if (!why || (conn.status_detail?.sync?.health === "blocked" && !stoppedUntilReconnected(conn))) return null;
                const stopped = conn.status_detail?.sync?.health === "stopped";
                return (
                  <p className={`mt-1 text-[12px] ${stopped ? "text-danger" : "text-ink-3"}`}>
                    {tx(why.en, why.ar)}
                  </p>
                );
              })()}
              <StoreBranches id={conn.id} />
              <ChannelHistory id={conn.id} />
            </li>
          );
        })}
      </ul>
      {system.status !== "disconnected" && (
        <p className="mt-3 text-[12px] text-ink-3">{updates === "paused" ? tx("Updates are paused until you connect this system again. Sales imported earlier are still in IDRAK.", "التحديثات متوقفة لحد ما تعيد ربط هذا النظام. المبيعات المستوردة سابقًا ما زالت في إدراك.")
          : autoSync ? tx("New sales, refunds, products and stock changes arrive by themselves.", "المبيعات والمرتجعات والأصناف وتغييرات المخزون الجديدة بتوصل لحالها.") : tx("Syncing is manual: use “Sync now” to bring in new sales.", "المزامنة يدوية: استخدم «مزامنة الآن» لجلب المبيعات الجديدة.")}</p>
      )}
      {system.status === "disconnected" && (
        <p className="mt-3 text-[12px] text-ink-3">{tx("Syncing is stopped. Sales imported earlier are still in IDRAK.", "المزامنة متوقفة. المبيعات المستوردة سابقًا ما زالت في إدراك.")}</p>
      )}

      {canManage && (
        <>
          <div className="mt-5 flex flex-wrap gap-2">
            {active.length > 0 && (internalTools(me) || !autoSync) && <Button size="sm" onClick={sync} loading={busy === "sync"} disabled={!!busy}><RefreshCw size={14} />{tx("Sync now", "مزامنة الآن")}</Button>}
            {active.length > 0 && <Button size="sm" variant="secondary" onClick={runTests} loading={busy === "test"} disabled={!!busy}><FlaskConical size={14} />{tx("Test connection", "اختبار الاتصال")}</Button>}
            {system.status === "disconnected" && system.kind === "lab" && !apiKey && labLinking && <Button size="sm" onClick={() => onReconnect("lab")} disabled={!!busy}><PlugZap size={14} />{tx("Reconnect (owner approval)", "إعادة الربط (بموافقة المالك)")}</Button>}
            {apiKey && storeKeys && (system.status !== "connected") && <Button size="sm" onClick={() => onReconnect("storekey")} disabled={!!busy}><KeyRound size={14} />{tx("Reconnect with an API key", "إعادة الربط بمفتاح API")}</Button>}
            {system.status === "disconnected" && system.kind === "demo" && <Button size="sm" onClick={reconnectDemo} loading={busy === "reconnect"} disabled={!!busy}><PlugZap size={14} />{tx("Reconnect", "إعادة الربط")}</Button>}
            {/* T5.2: a state that asks for something must offer the thing it asks
                for. A missing permission is also a reconnection — no amount of
                waiting grants a scope — so it leads to the same place. */}
            {(system.state === "needs_reconnection" || system.state === "disconnected") && vendorCode(system) === "loyverse" && (
              <Button size="sm" onClick={() => onReconnect("loyverse")} disabled={!!busy}><PlugZap size={14} />{tx("Connect Loyverse again", "إعادة ربط Loyverse")}</Button>
            )}
            {(system.state === "needs_reconnection" || system.state === "disconnected") && vendorCode(system) === "woocommerce" && (
              <Button size="sm" onClick={() => onReconnect("woocommerce")} disabled={!!busy}><PlugZap size={14} />{tx("Connect your shop again", "إعادة ربط متجرك")}</Button>
            )}
          </div>
          {/* A shop connected before there was a choice stays exactly as its owner
              approved it, until they choose this. */}
          {(instant === "off" || instant === "problem") && system.state !== "needs_reconnection" && (
            <div className="mt-4 rounded-xl border border-line bg-paper-2/40 p-3">
              <p className="text-[13px] font-medium text-ink">{instant === "off" ? tx("Get updates as they happen", "خلّي التحديثات توصل فوراً") : tx("Instant updates aren't working yet", "التحديثات الفورية لسّا مش شغّالة")}</p>
              <p className="mt-1 text-[12.5px] leading-relaxed text-ink-3">
                {tx("Your shop can tell IDRAK about each order, refund, price and stock change instead of waiting for the next check. You approve it once in your own shop. Everything already imported stays as it is.",
                  "متجرك بيقدر يخبر إدراك عن كل طلب ومرتجع وتغيير سعر ومخزون بدل ما يستنى الفحص الجاي. بتوافق مرة وحدة من متجرك. وكل إشي وصل قبل بيضل زي ما هو.")}
              </p>
              <Button size="sm" variant="secondary" className="mt-2" onClick={() => onReconnect("woocommerce")} disabled={!!busy}><PlugZap size={14} />{instant === "off" ? tx("Turn on instant updates", "تشغيل التحديثات الفورية") : tx("Approve it again", "الموافقة مرة ثانية")}</Button>
            </div>
          )}
          {system.channels.some((c) => c.conn.status_detail?.needs_reconsent) && (
            <p className="mt-2 text-[12.5px] text-ink-2">
              {tx("Reconnecting also asks for the extra permissions this system now needs — your sales keep working meanwhile.",
                "إعادة الربط بتطلب كمان الصلاحيات الإضافية اللي صار يحتاجها هذا النظام — ومبيعاتك بتضل شغالة بالأثناء.")}
            </p>
          )}

          <form onSubmit={rename} className="mt-6">
            <label htmlFor="m-name" className="text-[13px] font-medium text-ink-2">{tx("Shop or branch name", "اسم المحل أو الفرع")}</label>
            <div className="mt-1 flex gap-2">
              <Input id="m-name" value={name} onChange={(e) => setName(e.target.value)} maxLength={60} placeholder={labels.name(system)} />
              <Button type="submit" size="sm" variant="secondary" loading={busy === "rename"} disabled={!!busy || !name.trim()}><Pencil size={13} />{tx("Save", "حفظ")}</Button>
            </div>
          </form>

          {active.length > 0 && (
            <div className="mt-6 rounded-xl border border-line p-3">
              {confirmOff ? (
                <div className="flex flex-wrap items-center gap-2">
                  <span className="flex-1 text-[12.5px] text-ink-2">{tx("Stop syncing this system? Imported sales stay in IDRAK.", "إيقاف مزامنة هذا النظام؟ ستبقى المبيعات المستوردة في إدراك.")}</span>
                  <Button size="sm" variant="danger" onClick={disconnect} loading={busy === "disconnect"}><Unplug size={13} />{tx("Disconnect", "قطع الاتصال")}</Button>
                  <Button size="sm" variant="ghost" onClick={() => setConfirmOff(false)}>{tx("Cancel", "إلغاء")}</Button>
                </div>
              ) : (
                <Button size="sm" variant="ghost" onClick={() => setConfirmOff(true)} disabled={!!busy}><Unplug size={13} />{tx("Disconnect…", "قطع الاتصال…")}</Button>
              )}
              <p className="mt-1 text-[11.5px] text-ink-3">{tx("Stops syncing. The system stays in your list so you can reconnect it.", "يوقف المزامنة، ويبقى النظام في قائمتك لتعيد ربطه.")}</p>
            </div>
          )}

          <div className="mt-3 rounded-xl border border-danger/25 p-3">
            {confirmRemove ? (
              <div role="alertdialog" aria-labelledby="rm-title" aria-describedby="rm-body">
                <p id="rm-title" className="font-medium text-ink">{tx(`Remove “${labels.name(system)}”?`, `إزالة «${labels.name(system)}»؟`)}</p>
                <ul id="rm-body" className="mt-2 list-disc space-y-1 ps-5 text-[12.5px] text-ink-2">
                  <li>{tx("Syncing stops and the connection is turned off at the source.", "تتوقف المزامنة ويُعطَّل الاتصال من جهة النظام.")}</li>
                  <li>{tx("It disappears from your active systems.", "يختفي من قائمة أنظمتك النشطة.")}</li>
                  <li>{tx("All imported invoices, sales, returns, profits and the audit history are kept.", "تبقى كل الفواتير والمبيعات والمرتجعات والأرباح وسجلات التدقيق المستوردة.")}</li>
                  <li>{tx("You can link it again later without duplicate invoices.", "يمكنك ربطه لاحقًا من جديد دون تكرار الفواتير.")}</li>
                </ul>
                <div className="mt-3 flex flex-wrap gap-2">
                  <Button size="sm" variant="danger" onClick={remove} loading={busy === "remove"}><Trash2 size={13} />{tx("Remove system", "إزالة النظام")}</Button>
                  <Button size="sm" variant="ghost" onClick={() => setConfirmRemove(false)} disabled={busy === "remove"}>{tx("Cancel", "إلغاء")}</Button>
                </div>
              </div>
            ) : (
              <>
                <Button size="sm" variant="ghost" onClick={() => setConfirmRemove(true)} disabled={!!busy} className="text-danger"><Trash2 size={13} />{tx("Remove system…", "إزالة النظام…")}</Button>
                <p className="mt-1 text-[11.5px] text-ink-3">{tx("Disconnects and hides it from your systems. Your data stays.", "يقطع الاتصال ويخفيه من أنظمتك، وتبقى بياناتك.")}</p>
              </>
            )}
          </div>

          <details className="mt-6 rounded-xl border border-line bg-paper-2/40 p-3">
            <summary className="cursor-pointer text-[12.5px] text-ink-3">{tx("Advanced details (for support)", "تفاصيل متقدمة (للدعم الفني)")}</summary>
            <dl className="mt-3 space-y-2 text-[12px]">
              {system.channels.map(({ channel, conn }) => (
                <div key={conn.id} className="rounded-lg bg-paper p-2">
                  <dt className="font-medium text-ink-2">{tx(CHANNEL_UI[channel].en, CHANNEL_UI[channel].ar)}</dt>
                  <dd className="mt-1 grid gap-0.5 text-ink-3" dir="ltr">
                    <span>connection: <code>{conn.id}</code></span>
                    <span>connector: <code>{conn.provider_code}</code></span>
                    {conn.account_ref && <span>source account: <code>{conn.account_ref}</code></span>}
                    {conn.last_error && <span>last error: <code className="break-all">{conn.last_error}</code></span>}
                  </dd>
                </div>
              ))}
            </dl>
          </details>
        </>
      )}
    </Drawer>
  );
}

// Where each store's sales land: the owner's only way to see that a store is on the right branch.
function StoreBranches({ id }: { id: string }) {
  const tx = useTx();
  const q = useApiQuery<{ stores: { store_id: string; name: string; branch: string | null; branch_ar: string | null }[] }>(`/integrations/connections/${id}/stores`);
  if (!q.data?.stores.length) return null;
  return (
    <ul className="mt-2 space-y-0.5 text-[12px] text-ink-2">
      {q.data.stores.map((s) => (
        <li key={s.store_id}>{s.branch
          ? tx(`Sales from “${s.name}” go to the ${s.branch} branch`, `مبيعات «${s.name}» بتروح لفرع ${s.branch_ar || s.branch}`)
          : <span className="text-danger">{tx(`“${s.name}” has no branch yet`, `«${s.name}» لسا بدون فرع`)}</span>}</li>
      ))}
    </ul>
  );
}

function ChannelHistory({ id }: { id: string }) {
  const tx = useTx();
  const q = useApiQuery<{ recent_jobs?: Job[]; sales_count?: number }>(`/integrations/connections/${id}`);
  if (q.error) return <p className="mt-2 text-[12px] text-danger">{tx("Couldn't load sync history.", "تعذّر تحميل سجل المزامنة.")}</p>;
  if (!q.data) return <Skeleton className="mt-2 h-5 w-40" />;
  const jobs = (q.data.recent_jobs || []).slice(0, 3);
  return (
    <div className="mt-2 text-[12px] text-ink-3">
      {!!q.data.sales_count && <p>{tx(`${q.data.sales_count} sales imported`, `${q.data.sales_count} فاتورة مستوردة`)}</p>}
      {jobs.length > 0 && (
        <ul className="mt-1 space-y-0.5">
          {jobs.map((j) => (
            <li key={j.id} className="flex items-center gap-1.5">
              <span className={clsx("size-1.5 rounded-full", j.status === "success" ? "bg-olive" : j.status === "failed" ? "bg-danger" : "bg-saffron")} />
              <span>{timeAgo(j.started_at, tx.locale)}</span>
              <span>· {j.status === "failed" ? tx("didn't complete", "لم تكتمل")
                : j.status === "running" ? tx("in progress", "جارية")
                : tx(`${j.counts?.imported ?? 0} new · ${j.counts?.updated ?? 0} updated`, `${j.counts?.imported ?? 0} جديد · ${j.counts?.updated ?? 0} محدّث`)}</span>
            </li>
          ))}
        </ul>
      )}
    </div>
  );
}
