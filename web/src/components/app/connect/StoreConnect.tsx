"use client";
import { useState } from "react";
import { CheckCircle2, ChevronLeft, ChevronRight, Globe } from "lucide-react";
import { useTx } from "@/i18n";
import { useApiMutation, useApiQuery } from "@/lib/useApi";
import { timeAgo } from "@/lib/format";
import { Button, Field, Input, Skeleton } from "@/components/ui";
import { CopyButton, CopyRow } from "@/components/ui/CopyRow";
import { Modal } from "@/components/ui/Modal";
import { BranchField, useBranchChoice } from "./BranchField";
import { exampleOrder, storeInstructions } from "./storeInstructions";
import { VendorLogo } from "./vendors";

type NewKey = { connection_id: string; key: string; base_url: string };
type StoreState = { key: { hint: string; created_at: string; last_used_at: string | null } | null; last_order_at: string | null; base_url: string };

export default function StoreConnect({ open, onOpenChange, wooAvailable, onWoo, onConnected }: {
  open: boolean; onOpenChange: (o: boolean) => void; wooAvailable: boolean; onWoo: () => void; onConnected: () => void;
}) {
  const tx = useTx();
  const [own, setOwn] = useState(false);
  const [made, setMade] = useState<NewKey | null>(null);
  const choosing = wooAvailable && !own && !made;
  const close = (o: boolean) => {
    if (!o) { setOwn(false); setMade(null); }
    onOpenChange(o);
  };
  return (
    <Modal open={open} onOpenChange={close} className="sm:max-w-[540px]"
      title={<span className="inline-flex items-center gap-2"><Globe size={19} className="text-sky" />{made ? tx("Your store's key", "مفتاح متجرك") : tx("Online store", "المتجر الإلكتروني")}</span>}>
      {choosing ? <StoreKinds onOwn={() => setOwn(true)} onWoo={() => { close(false); onWoo(); }} />
        : made ? (
          <div className="space-y-5">
            <KeyShown made={made} />
            <FirstOrder id={made.connection_id} />
            <Button className="w-full" onClick={() => close(false)}>{tx("I saved the key", "حفظت المفتاح")}</Button>
          </div>
        ) : <NewStore onMade={(k) => { setMade(k); onConnected(); }} />}
    </Modal>
  );
}

function StoreKinds({ onOwn, onWoo }: { onOwn: () => void; onWoo: () => void }) {
  const tx = useTx();
  const Next = tx.isAr ? ChevronLeft : ChevronRight;
  const row = "flex w-full items-center gap-4 rounded-2xl border border-line bg-[#FFFCF7] p-4 text-start transition hover:border-terra/60 hover:shadow-[var(--shadow-paper)]";
  return (
    <div className="space-y-3">
      <button type="button" className={row} onClick={onOwn} data-basira="store-own">
        <span className="grid h-11 w-[96px] shrink-0 place-items-center rounded-xl bg-[#DCE7EA] text-sky"><Globe size={22} /></span>
        <span className="min-w-0 flex-1"><span className="block font-medium text-ink">{tx("My own website", "موقعي الخاص")}</span><span className="block text-[13px] text-ink-3">{tx("Any website, with an Idrak key", "أي موقع، بمفتاح من إدراك")}</span></span>
        <Next size={17} className="text-ink-3" />
      </button>
      <button type="button" className={row} onClick={onWoo} data-basira="store-woo">
        <VendorLogo code="woocommerce" name="WooCommerce" />
        <span className="min-w-0 flex-1"><span className="block font-medium text-ink">WooCommerce</span><span className="block text-[13px] text-ink-3">{tx("Approve it in your shop", "وافق عليه من متجرك")}</span></span>
        <Next size={17} className="text-ink-3" />
      </button>
    </div>
  );
}

function NewStore({ onMade }: { onMade: (k: NewKey) => void }) {
  const tx = useTx();
  const choice = useBranchChoice();
  const [name, setName] = useState("");
  const create = useApiMutation<{ name: string; branch_id: string }, NewKey>("POST", "/integrations/store-api", {
    invalidate: ["/integrations"], errorTitle: tx("Couldn't create the key", "ما قدرنا نعمل المفتاح"), onSuccess: onMade,
  });
  return (
    <form className="space-y-4" onSubmit={(e) => { e.preventDefault(); create.mutate({ name: name.trim(), branch_id: choice.branch }); }}>
      <p className="text-[14px] leading-relaxed text-ink-2">{tx("Idrak gives your website a key. The website uses it to send each order here by itself.", "إدراك بيعطي موقعك مفتاح. الموقع بيستعمله ليبعث كل طلب لهون لحاله.")}</p>
      <Field label={tx("Store name", "اسم المتجر")}><Input value={name} maxLength={60} autoFocus onChange={(e) => setName(e.target.value)} placeholder={tx("e.g. Our website", "مثال: موقعنا")} /></Field>
      <BranchField choice={choice} label={tx("Orders go to branch", "الطلبات بتروح لفرع")} />
      <Button type="submit" className="w-full" loading={create.isPending} disabled={!name.trim() || !choice.branch}>{tx("Create the key", "اعمل المفتاح")}</Button>
    </form>
  );
}

function KeyShown({ made }: { made: NewKey }) {
  const tx = useTx();
  return (
    <div className="space-y-4">
      <p className="rounded-xl bg-saffron-soft/60 p-3 text-[13.5px] leading-relaxed text-ink">{tx("The key is shown only now. Copy it before you close this.", "المفتاح بيظهر هلأ بس. انسخه قبل ما تسكّر.")}</p>
      <CopyRow label={tx("Key", "المفتاح")} value={made.key} />
      <CopyRow label={tx("Address", "العنوان")} value={made.base_url} />
      <div className="rounded-2xl border border-line bg-[#FFFCF7] p-4">
        <p className="text-[14px] font-medium text-ink">{tx("Someone else built your website?", "حدا ثاني عمل موقعك؟")}</p>
        <p className="mt-0.5 text-[13px] text-ink-3">{tx("Send them this. It has the key, so send it only to them.", "ابعثله هاد. فيه المفتاح، فلا تبعثه لغيره.")}</p>
        <CopyButton value={storeInstructions(made.base_url, made.key)} size="md" className="mt-3 w-full">{tx("Copy the instructions", "انسخ التعليمات")}</CopyButton>
        <details className="mt-3">
          <summary className="cursor-pointer text-[13px] text-ink-2">{tx("See an example order", "شوف مثال لطلب")}</summary>
          <pre dir="ltr" className="mt-2 max-h-56 overflow-auto rounded-xl bg-sand/60 p-3 text-left font-mono text-[12px] leading-relaxed text-ink-2">{`POST ${made.base_url}/orders\n\n${exampleOrder}`}</pre>
        </details>
      </div>
    </div>
  );
}

const useStore = (id: string, every?: number) => useApiQuery<StoreState>(`/integrations/store-api/${id}`, every ? { refetchInterval: every } : {});

function FirstOrder({ id }: { id: string }) {
  const tx = useTx();
  const { data } = useStore(id, 5000);
  if (data?.last_order_at) return <p role="status" className="flex items-center gap-2 text-[13.5px] text-olive"><CheckCircle2 size={17} />{tx("The first order arrived", "وصل أول طلب")}</p>;
  return (
    <p role="status" className="flex items-center gap-2 text-[13px] text-ink-2"><span className="idrak-dots"><i /><i /><i /></span>
      {data?.key?.last_used_at ? tx("The key works. Waiting for the first order", "المفتاح شغّال. عم نستنى أول طلب") : tx("Waiting for the first order", "عم نستنى أول طلب")}</p>
  );
}

export function StoreKey({ id, canManage }: { id: string; canManage: boolean }) {
  const tx = useTx();
  const { data } = useStore(id, 15000);
  const [sure, setSure] = useState(false);
  const [made, setMade] = useState<NewKey | null>(null);
  const renew = useApiMutation<undefined, NewKey>("POST", `/integrations/store-api/${id}/key`, {
    invalidate: ["/integrations"], errorTitle: tx("Couldn't create a new key", "ما قدرنا نعمل مفتاح جديد"), onSuccess: (k) => { setMade(k); setSure(false); },
  });
  if (made) return <KeyShown made={made} />;
  if (!data) return <Skeleton className="h-28" />;
  return (
    <div className="space-y-4">
      <div className="rounded-2xl border border-line bg-[#FFFCF7] p-4">
        <p className="text-[13px] text-ink-3">{tx("Key", "المفتاح")}</p>
        <p className="mt-0.5 font-mono text-[14px] text-ink" dir="ltr" style={{ textAlign: "start" }}>{data.key ? `idk_…${data.key.hint}` : "-"}</p>
        <p className="mt-2 text-[13px] text-ink-2">{data.key?.last_used_at ? tx(`Last used ${timeAgo(data.key.last_used_at, tx.locale)}`, `آخر استعمال ${timeAgo(data.key.last_used_at, tx.locale)}`) : tx("Not used yet", "لسا ما انستعمل")}</p>
        {canManage && (sure ? (
          <div className="mt-3 space-y-2">
            <p className="text-[13px] text-ink-2">{tx("The old key stops working now. Your website sends no orders until it gets the new one.", "المفتاح القديم بيوقف هلأ. موقعك ما ببعث طلبات لحد ما ياخذ الجديد.")}</p>
            <div className="flex gap-2">
              <Button size="sm" loading={renew.isPending} onClick={() => renew.mutate(undefined)}>{tx("Create a new key", "اعمل مفتاح جديد")}</Button>
              <Button size="sm" variant="ghost" onClick={() => setSure(false)}>{tx("Cancel", "إلغاء")}</Button>
            </div>
          </div>
        ) : <Button size="sm" variant="secondary" className="mt-3" onClick={() => setSure(true)}>{data.key ? tx("New key", "مفتاح جديد") : tx("Create a key", "اعمل مفتاح")}</Button>)}
      </div>
      <CopyRow label={tx("Address", "العنوان")} value={data.base_url} />
    </div>
  );
}
