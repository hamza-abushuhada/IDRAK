"use client";
import { useEffect, useState } from "react";
import { useQueryClient } from "@tanstack/react-query";
import { AlertTriangle, CheckCircle2, Info, PlugZap, Settings2, XCircle } from "lucide-react";
import { useTx } from "@/i18n";
import { useApiQuery } from "@/lib/useApi";
import { timeAgo } from "@/lib/format";
import { ErrorBox } from "@/components/app/kit";
import { Button, Card, Empty, Skeleton } from "@/components/ui";
import { useHref } from "@/components/workspace/common";
import { useSession } from "@/components/app/session";
import ConnectChoices, { type Kind } from "@/components/app/connect/ConnectChoices";
import FolderConnect from "@/components/app/connect/FolderConnect";
import StoreConnect from "@/components/app/connect/StoreConnect";
import WhatsAppConnect, { useWhatsApp, WhatsAppBadge, type WhatsAppLink } from "@/components/app/connect/WhatsAppConnect";
import { WhatsAppIcon } from "@/components/app/WhatsApp";
import ConnectWizard, { type Choice, type SystemType } from "@/components/app/connect/ConnectWizard";
import { takeFlash, type Flash } from "@/components/app/connect/pending";
import { groupSystems, internalParam, shopAddress, systemAutoSync, type Connection, type Provider } from "@/components/app/connect/model";
import { SystemCard } from "@/components/app/connect/SystemCard";
import { ManageSystem } from "@/components/app/connect/ManageSystem";

export default function ConnectTab() {
  const tx = useTx();
  const qc = useQueryClient();
  const { can, me } = useSession();
  const canManage = can("manager");
  const internal = internalParam(me);
  const providersQ = useApiQuery<Provider[]>(`/integrations/providers${internal}`);
  const statusQ = useApiQuery<{ auto_sync_active: boolean; lab_linking?: boolean; loyverse_available?: boolean; store_key_available?: boolean; woocommerce_available?: boolean }>("/integrations/status");
  const connsQ = useApiQuery<Connection[]>(`/integrations/connections${internal}`, { refetchInterval: 15000, refetchOnWindowFocus: true });
  const conflictsQ = useApiQuery<{ open: number }>("/integrations/conflicts/summary", { refetchInterval: 60000 });
  const [wizard, setWizard] = useState<{ open: boolean; choice: Choice | null; type?: SystemType; shopUrl?: string }>({ open: false, choice: null });
  const [dialog, setDialog] = useState<Kind | null>(null);
  const closeDialog = (o: boolean) => { if (!o) setDialog(null); };
  const whatsapp = useWhatsApp(30000).data?.connection;
  const storeKeys = !!statusQ.data?.store_key_available;
  const reviewHref = useHref()("/app/integrations/review");
  const [manageKey, setManageKey] = useState<string | null>(null);
  const [flash, setFlash] = useState<Flash | null>(null);
  useEffect(() => {
    const value = takeFlash();
    // eslint-disable-next-line react-hooks/set-state-in-effect
    if (value) setFlash(value);
  }, []);
  const systems = connsQ.data ? groupSystems(connsQ.data) : undefined;
  const managed = systems?.find((s) => s.key === manageKey) ?? null;
  const refresh = () => {
    void qc.invalidateQueries({ predicate: (q) => /^\/(integrations\/connections|ws\/)/.test(String(q.queryKey[1] || "")) });
  };
  const autoSync = statusQ.data?.auto_sync_active;
  const labLinking = !!statusQ.data?.lab_linking;
  useEffect(() => {
    if (!canManage || !labLinking) return;
    const params = new URLSearchParams(window.location.search);
    if (params.get("connect") !== "lab") return;
    params.delete("connect");
    window.history.replaceState(null, "", window.location.pathname + (params.size ? `?${params}` : ""));
    // eslint-disable-next-line react-hooks/set-state-in-effect
    setWizard({ open: true, choice: "lab" });
  }, [canManage, labLinking]);

  return (
    <div>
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

      {autoSync === false && systems?.some((s) => s.status !== "disconnected" && !systemAutoSync(s, false)) && (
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

      {canManage && (
        <section className="mb-9">
          <h2 className="mb-3 font-serif text-[19px] text-ink">{tx("What do you want to connect?", "شو بدك تربط؟")}</h2>
          <ConnectChoices linked={{ whatsapp: whatsapp ? whatsapp.display_phone || tx("Connected", "متصل") : undefined }}
            onPick={(k) => (k !== "whatsapp" && internal ? setWizard({ open: true, choice: null, type: k }) : setDialog(k))} />
        </section>
      )}

      {connsQ.error ? <ErrorBox error={connsQ.error} retry={() => connsQ.refetch()} /> : !systems ? <Skeleton className="h-28 w-full" />
        : (systems.length > 0 || whatsapp) ? (
          <section data-basira="pos-connections">
            <h2 className="mb-3 font-serif text-[19px] text-ink">{tx("Connected now", "المربوط هلأ")}</h2>
            <Card className="divide-y divide-line/60 overflow-hidden">
              {systems.map((s) => <SystemCard key={s.key} system={s} canManage={canManage} autoSync={systemAutoSync(s, !!autoSync)} onManage={() => setManageKey(s.key)} onChanged={refresh} />)}
              {whatsapp && <WhatsAppRow link={whatsapp} onManage={() => setDialog("whatsapp")} />}
            </Card>
          </section>
        ) : !canManage && (
          <Card><Empty icon={<PlugZap size={28} />} title={tx("No systems connected yet", "لا توجد أنظمة مرتبطة بعد")} body={tx("Ask a manager of this business to connect a sales system.", "اطلب من مدير المؤسسة ربط نظام مبيعات.")} /></Card>
        )}
      <WhatsAppConnect open={dialog === "whatsapp"} onOpenChange={closeDialog} />
      <FolderConnect open={dialog === "pos"} onOpenChange={closeDialog} onConnected={refresh}
        onLoyverse={statusQ.data?.loyverse_available ? () => setWizard({ open: true, choice: "loyverse" }) : undefined} />
      <StoreConnect open={dialog === "store"} onOpenChange={closeDialog} onConnected={refresh}
        wooAvailable={!!statusQ.data?.woocommerce_available} onWoo={() => setWizard({ open: true, choice: "woocommerce" })} />

      {canManage && (
        <ConnectWizard key={`${wizard.choice}-${wizard.type}-${wizard.open}`} open={wizard.open} initialChoice={wizard.choice} initialType={wizard.type} initialShopUrl={wizard.shopUrl} labLinking={labLinking} loyverseAvailable={!!statusQ.data?.loyverse_available}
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

function WhatsAppRow({ link, onManage }: { link: WhatsAppLink; onManage: () => void }) {
  const tx = useTx();
  return (
    <div className="flex flex-col gap-3 px-4 py-4 sm:flex-row sm:items-center sm:px-5">
      <span className="grid size-11 shrink-0 place-items-center rounded-xl bg-olive-soft text-olive"><WhatsAppIcon size={21} /></span>
      <div className="min-w-0 flex-1">
        <p className="flex flex-wrap items-center gap-2 font-medium text-ink"><bdi>{link.verified_name || "WhatsApp"}</bdi><WhatsAppBadge link={link} /></p>
        <p className="mt-0.5 text-[12.5px] text-ink-3"><span className="num" dir="ltr">{link.display_phone}</span>{link.last_message_at && <> · {tx(`Last message ${timeAgo(link.last_message_at, tx.locale)}`, `آخر رسالة ${timeAgo(link.last_message_at, tx.locale)}`)}</>}</p>
      </div>
      <Button size="sm" variant="secondary" onClick={onManage}><Settings2 size={14} />{tx("Manage connection", "إدارة الاتصال")}</Button>
    </div>
  );
}
