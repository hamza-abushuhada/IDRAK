"use client";
import { useEffect, useState } from "react";
import clsx from "clsx";
import { ExternalLink, Mail, Send } from "lucide-react";
import { useTx } from "@/i18n";
import { openLater, waLink, waNumber } from "@/lib/whatsapp";
import { toast } from "@/components/ui/toast";
import { Button, Field, Input, Textarea } from "@/components/ui";
import { Modal } from "@/components/ui/Modal";
import { useSession } from "./session";
import { WhatsAppIcon } from "./WhatsApp";

const EMAIL = /^[^@\s,;]+@[^@\s,;]+\.[^@\s,;]{2,}$/;

export function SendDialog({ open, onOpenChange, title, what, onEmail, message }: {
  open: boolean; onOpenChange: (o: boolean) => void; title: string; what?: React.ReactNode;
  onEmail: (to: string[], note: string) => Promise<string[]>; message: (note: string) => Promise<string>;
}) {
  const tx = useTx();
  const { me } = useSession();
  const [way, setWay] = useState<"email" | "whatsapp">("email");
  const [to, setTo] = useState("");
  const [phone, setPhone] = useState("");
  const [note, setNote] = useState("");
  const [busy, setBusy] = useState(false);
  const [made, setMade] = useState<{ asked: string; url: string } | null>(null);
  const asked = [way, phone, note].join("|");
  const ready = made?.asked === asked ? made.url : null;
  useEffect(() => { if (open) { setTo(me?.email || ""); setMade(null); setBusy(false); } }, [open, me?.email]);

  const list = to.split(/[\s,;،]+/).filter(Boolean);
  const emailsOk = list.length > 0 && list.length <= 5 && list.every((a) => EMAIL.test(a));
  const phoneOk = !phone.trim() || !!waNumber(phone);

  const email = async () => {
    setBusy(true);
    try {
      const went = await onEmail(list, note.trim());
      toast(tx("Sent", "انبعت"), tx(`Emailed to ${went.join(", ")}`, `وصل على ${went.join("، ")}`));
      onOpenChange(false);
    } catch (e) {
      toast(tx("Couldn't send", "ما قدرنا نبعث"), e instanceof Error ? e.message : "", "error");
    } finally { setBusy(false); }
  };
  const whatsapp = async () => {
    const go = openLater();
    setBusy(true);
    try {
      const url = waLink(await message(note.trim()), phone);
      setMade({ asked, url });
      go(url);
    } catch (e) {
      go("");
      toast(tx("Couldn't prepare the message", "ما قدرنا نجهّز الرسالة"), e instanceof Error ? e.message : "", "error");
    } finally { setBusy(false); }
  };

  return (
    <Modal open={open} onOpenChange={onOpenChange} title={title}>
      <form onSubmit={(e) => { e.preventDefault(); if (way === "email" ? emailsOk : phoneOk) void (way === "email" ? email() : whatsapp()); }} className="space-y-4">
        {what && <p className="text-[13.5px] text-ink-2">{what}</p>}
        <div role="radiogroup" aria-label={tx("Send by", "ابعث عن طريق")} className="grid grid-cols-2 gap-2.5">
          {([["email", tx("Email", "إيميل"), <Mail key="m" size={20} />], ["whatsapp", tx("WhatsApp", "واتساب"), <WhatsAppIcon key="w" size={20} />]] as const).map(([v, label, icon]) => (
            <button key={v} type="button" role="radio" aria-checked={way === v} onClick={() => setWay(v)}
              className={clsx("flex h-[74px] flex-col items-center justify-center gap-1.5 rounded-2xl border text-[14px] font-medium outline-none transition focus-visible:ring-2 focus-visible:ring-terra/25",
                way === v ? (v === "email" ? "border-terra bg-terra-soft text-terra-2" : "border-olive bg-olive-soft text-olive") : "border-line text-ink-2 hover:bg-sand")}>
              {icon}{label}
            </button>
          ))}
        </div>
        <div key={way} className="idrak-rise space-y-4">
          {way === "email" ? (
            <Field label={tx("Email address", "الإيميل")}>
              <Input dir="ltr" value={to} onChange={(e) => setTo(e.target.value)} placeholder="name@example.com, name2@example.com" inputMode="email" autoComplete="email" aria-invalid={!!to && !emailsOk} />
            </Field>
          ) : (
            <Field label={tx("Phone number (optional)", "رقم التلفون (اختياري)")}>
              <Input dir="ltr" type="tel" value={phone} onChange={(e) => setPhone(e.target.value)} placeholder="07XXXXXXXX" aria-invalid={!phoneOk} />
            </Field>
          )}
          <Field label={tx("Note (optional)", "ملاحظة (اختياري)")}>
            <Textarea rows={2} maxLength={600} value={note} onChange={(e) => setNote(e.target.value)} />
          </Field>
          {way === "email" ? (
            <Button type="submit" className="w-full" loading={busy} disabled={!emailsOk}><Send size={15} />{tx("Send email", "ابعث الإيميل")}</Button>
          ) : ready ? (
            <a href={ready} target="_blank" rel="noopener noreferrer" className="flex h-10 w-full items-center justify-center gap-2 rounded-full bg-olive text-sm font-medium text-paper hover:brightness-95">
              <ExternalLink size={15} />{tx("Open the message in WhatsApp", "افتح الرسالة بواتساب")}
            </a>
          ) : (
            <Button type="submit" variant="olive" className="w-full" loading={busy} disabled={!phoneOk}><WhatsAppIcon />{tx("Open WhatsApp", "افتح واتساب")}</Button>
          )}
        </div>
      </form>
    </Modal>
  );
}
