"use client";
import { useRef, useState } from "react";
import clsx from "clsx";
import { Paperclip, Sparkles } from "lucide-react";
import { useTx } from "@/i18n";
import { useApiMutation } from "@/lib/useApi";
import { ACCEPT } from "@/components/attachments/attach";
import { FileTray } from "@/components/attachments/FileTray";
import { useAttachments } from "@/components/attachments/useAttachments";
import { Button, Field, Textarea } from "@/components/ui";
import { Modal } from "@/components/ui/Modal";
import { CustomerPicker, type PickedCustomer } from "@/components/workspace/customers/CustomerPicker";
import type { Order } from "./orders";

type Body = { text: string; customer_id: string | null; name: string; phone: string; files: { name: string; data: string }[] };

export function PasteOrder({ open, onOpenChange, onAdded }: { open: boolean; onOpenChange: (o: boolean) => void; onAdded: (o: Order) => void }) {
  const tx = useTx();
  const [text, setText] = useState("");
  const [customer, setCustomer] = useState<PickedCustomer | null>(null);
  const [over, setOver] = useState(false);
  const { files, reading, add, drop, take } = useAttachments();
  const picker = useRef<HTMLInputElement>(null);
  const send = useApiMutation<Body, Order>("POST", "/whatsapp/orders/paste", {
    invalidate: ["/whatsapp/orders"], errorTitle: tx("Couldn't add the order", "ما قدرنا نضيف الطلب"),
    onSuccess: (o) => { setText(""); setCustomer(null); take(); onAdded(o); },
  });
  const ok = !reading && (text.trim().length > 1 || files.length > 0);
  const submit = () => send.mutate({
    text, customer_id: customer?.id ?? null, name: customer?.id ? "" : customer?.name ?? "", phone: customer?.id ? "" : customer?.phone ?? "",
    files: files.map((f) => ({ name: f.name, data: f.data })),
  });
  return (
    <Modal open={open} onOpenChange={(o) => { if (!send.isPending) onOpenChange(o); }} title={tx("Add from a message", "ضيف من رسالة")} className="sm:max-w-[540px]">
      {send.isPending ? (
        <div role="status" className="py-4">
          {text.trim() && <p dir="auto" className="idrak-pop max-h-52 overflow-hidden whitespace-pre-wrap rounded-2xl rounded-ss-sm bg-olive-soft px-4 py-3 text-start text-[14px] leading-relaxed text-ink">{text}</p>}
          <FileTray files={files} reading={false} className="mt-3" />
          <p className="mt-5 flex items-center justify-center gap-2 text-[14px] text-ink-2"><Sparkles size={16} className="text-saffron" />{tx("Finding the products and quantities", "عم نلاقي الأصناف والكميات")}<span className="idrak-dots"><i /><i /><i /></span></p>
        </div>
      ) : (
        <form className="space-y-4" onSubmit={(e) => { e.preventDefault(); if (ok) submit(); }}
          onDragOver={(e) => { if (e.dataTransfer.types.includes("Files")) { e.preventDefault(); setOver(true); } }}
          onDragLeave={(e) => { if (!e.currentTarget.contains(e.relatedTarget as Node | null)) setOver(false); }}
          onDrop={(e) => { setOver(false); if (e.dataTransfer.files.length) { e.preventDefault(); void add([...e.dataTransfer.files]); } }}>
          <Field label={tx("Customer", "الزبون")}><CustomerPicker value={customer} onChange={setCustomer} fromMessage /></Field>
          <Field label={tx("What the customer sent", "شو بعث الزبون")}>
            <div className={clsx("rounded-2xl border bg-[#FFFCF7] p-2.5 transition focus-within:border-terra/50 focus-within:ring-4 focus-within:ring-terra/10", over ? "border-dashed border-terra bg-terra-soft/40" : "border-line")}>
              <Textarea dir="auto" rows={5} maxLength={6000} value={text} onChange={(e) => setText(e.target.value)} autoFocus
                className="resize-none border-0 bg-transparent px-1.5 py-1 focus:ring-0" placeholder={tx("Paste the message here", "الصق الرسالة هون")} aria-label={tx("Message", "الرسالة")}
                onPaste={(e) => { if (e.clipboardData.files.length) { e.preventDefault(); void add([...e.clipboardData.files]); } }} />
              <FileTray files={files} reading={reading} onDrop={drop} className="px-1 pb-2 pt-1" />
              <button type="button" onClick={() => picker.current?.click()} data-basira="order-attach"
                className="inline-flex h-10 items-center gap-2 rounded-full border border-line bg-paper px-4 text-[13.5px] text-ink-2 outline-none transition hover:border-terra/40 hover:text-ink focus-visible:ring-2 focus-visible:ring-terra/25">
                <Paperclip size={16} className="text-terra" />{tx("Photo, voice note or file", "صورة أو تسجيل أو ملف")}
              </button>
              <input ref={picker} type="file" multiple accept={ACCEPT} className="hidden" data-testid="order-files"
                onChange={(e) => { void add([...(e.target.files || [])]); e.target.value = ""; }} />
            </div>
          </Field>
          <Button type="submit" className="w-full" disabled={!ok}><Sparkles size={16} />{tx("Read the order", "اقرأ الطلب")}</Button>
        </form>
      )}
    </Modal>
  );
}
