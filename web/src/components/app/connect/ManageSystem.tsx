"use client";
import { useState } from "react";
import clsx from "clsx";
import { AlertTriangle, CheckCircle2, CircleOff, FlaskConical, KeyRound, Pencil, PlugZap, RefreshCw, Trash2, Unplug, XCircle } from "lucide-react";
import { useTx } from "@/i18n";
import { api, ApiError } from "@/lib/api";
import { useApiQuery } from "@/lib/useApi";
import { date, timeAgo } from "@/lib/format";
import { toast } from "@/components/ui/toast";
import { Badge, Button, Input, Skeleton } from "@/components/ui";
import { Drawer } from "@/components/workspace/common";
import { useSession } from "@/components/app/session";
import { FolderPanel } from "@/components/app/connect/FolderConnect";
import { StoreKey } from "@/components/app/connect/StoreConnect";
import { type Choice } from "@/components/app/connect/ConnectWizard";
import { friendlyError, instantUpdates, internalTools, stoppedUntilReconnected, updatesBy, type ConnectedSystem, type CoverageKind, type Job, syncReason } from "@/components/app/connect/model";
import { CHANNEL_UI, COVERAGE_UI, STATE_UI, byApiKey, pushed, syncSystem, useSystemLabels, vendorCode } from "@/components/app/connect/system";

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

export function ManageSystem({ system, canManage, autoSync, labLinking, storeKeys, onClose, onChanged, onReconnect }: {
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
  const own = pushed(system);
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

      {own && system.status !== "disconnected" ? (own.kind === "folder" ? <FolderPanel id={own.id} canManage={canManage} /> : <StoreKey id={own.id} canManage={canManage} />) : <>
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
              {t === true && conn.status_detail?.state === "needs_reconnection" && <p className="mt-1 text-[12px] text-ink-2">
                {tx("This system can be reached again. Connect it again below to restart updates.", "صار في وصول لهذا النظام. أعد ربطه من تحت لترجع التحديثات.")}
              </p>}
              {conn.history_from && <p className="mt-1 text-[12px] text-ink-2">
                {tx(`${conn.provider_name} shares this account's sales from ${date(conn.history_from, tx.locale)}. For older sales, upload a file in Data hub.`,
                    `${conn.provider_name_ar || conn.provider_name} بيشارك مبيعات هالحساب من ${date(conn.history_from, tx.locale)}. للمبيعات الأقدم، ارفع ملف من مركز البيانات.`)}
              </p>}
              {(() => {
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

      </>}
      {canManage && (
        <>
          <div className="mt-5 flex flex-wrap gap-2">
            {active.length > 0 && !own && (internalTools(me) || !autoSync) && <Button size="sm" onClick={sync} loading={busy === "sync"} disabled={!!busy}><RefreshCw size={14} />{tx("Sync now", "مزامنة الآن")}</Button>}
            {active.length > 0 && !own && <Button size="sm" variant="secondary" onClick={runTests} loading={busy === "test"} disabled={!!busy}><FlaskConical size={14} />{tx("Test connection", "اختبار الاتصال")}</Button>}
            {system.status === "disconnected" && system.kind === "lab" && !apiKey && labLinking && <Button size="sm" onClick={() => onReconnect("lab")} disabled={!!busy}><PlugZap size={14} />{tx("Reconnect (owner approval)", "إعادة الربط (بموافقة المالك)")}</Button>}
            {apiKey && storeKeys && (system.status !== "connected") && <Button size="sm" onClick={() => onReconnect("storekey")} disabled={!!busy}><KeyRound size={14} />{tx("Reconnect with an API key", "إعادة الربط بمفتاح API")}</Button>}
            {system.status === "disconnected" && system.kind === "demo" && <Button size="sm" onClick={reconnectDemo} loading={busy === "reconnect"} disabled={!!busy}><PlugZap size={14} />{tx("Reconnect", "إعادة الربط")}</Button>}
            {(system.state === "needs_reconnection" || system.state === "disconnected") && vendorCode(system) === "loyverse" && (
              <Button size="sm" onClick={() => onReconnect("loyverse")} disabled={!!busy}><PlugZap size={14} />{tx("Connect Loyverse again", "إعادة ربط Loyverse")}</Button>
            )}
            {(system.state === "needs_reconnection" || system.state === "disconnected") && vendorCode(system) === "woocommerce" && (
              <Button size="sm" onClick={() => onReconnect("woocommerce")} disabled={!!busy}><PlugZap size={14} />{tx("Connect your shop again", "إعادة ربط متجرك")}</Button>
            )}
          </div>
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

          {active.length > 0 && !own && (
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
