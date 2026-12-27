"use client";
import { useState } from "react";
import { BadgeCheck, ExternalLink, MessageSquarePlus, RefreshCw, Unplug } from "lucide-react";
import { useTx } from "@/i18n";
import { useApiMutation, useApiQuery } from "@/lib/useApi";
import { timeAgo } from "@/lib/format";
import { toast } from "@/components/ui/toast";
import { useSession } from "@/components/app/session";
import { WhatsAppIcon } from "@/components/app/WhatsApp";
import { Badge, Button, Field, Input, Skeleton } from "@/components/ui";
import { CopyRow } from "@/components/ui/CopyRow";
import { Modal } from "@/components/ui/Modal";
import { useHref } from "@/components/workspace/common";

export type WhatsAppLink = {
  id: string; display_phone: string; verified_name: string; status: "waiting" | "active" | "error"; last_error: string | null; notice_status: string | null;
  last_message_at: string | null; webhook_verified_at: string | null; webhook_url?: string; verify_token?: string;
};
type WhatsAppState = { available: boolean; connection: WhatsAppLink | null };

export const useWhatsApp = (every?: number) => useApiQuery<WhatsAppState>("/whatsapp/connection", every ? { refetchInterval: every } : {});

export function WhatsAppBadge({ link }: { link: WhatsAppLink }) {
  const tx = useTx();
  return link.status === "active" ? <Badge tone="olive">{tx("Connected", "متصل")}</Badge>
    : link.status === "error" ? <Badge tone="danger">{tx("Connect again", "اربطه من جديد")}</Badge>
      : <Badge tone="saffron">{tx("One step left", "ضايل خطوة")}</Badge>;
}

const EMPTY = { phone_number_id: "", waba_id: "", token: "", app_secret: "" };

export default function WhatsAppConnect({ open, onOpenChange }: { open: boolean; onOpenChange: (o: boolean) => void }) {
  const tx = useTx();
  const href = useHref();
  const { can } = useSession();
  const q = useWhatsApp(open ? 5000 : undefined);
  const [again, setAgain] = useState(false);
  const link = q.data?.connection;
  const form = q.data?.available && can("manager") && (!link || again);
  return (
    <Modal open={open} onOpenChange={(o) => { setAgain(false); onOpenChange(o); }} className="sm:max-w-[540px]"
      title={<span className="inline-flex items-center gap-2"><WhatsAppIcon size={19} className="text-olive" />{tx("WhatsApp orders", "طلبات واتساب")}</span>}>
      {!q.data ? <div className="space-y-3"><Skeleton className="h-10" /><Skeleton className="h-32" /></div>
        : form ? <ConnectForm onDone={() => setAgain(false)} />
          : link ? <Linked link={link} onAgain={() => setAgain(true)} onGone={() => onOpenChange(false)} />
            : <p className="text-[14px] leading-relaxed text-ink-2">{can("manager")
              ? tx("Automatic orders can't be turned on in this copy of Idrak yet. You can still copy a customer's message into Idrak, and it becomes an order.", "الطلبات التلقائية لسا مش مفعّلة بهالنسخة من إدراك. بتقدر تنسخ رسالة الزبون لإدراك وبتصير طلب.")
              : tx("Ask a manager of this business to connect WhatsApp.", "اطلب من مدير المشروع يربط واتساب.")}</p>}
      {q.data && !form && (
        <Button variant={link?.status === "active" ? "primary" : "secondary"} className="mt-5 w-full" href={href("/app/sales?tab=whatsapp")}>
          <MessageSquarePlus size={16} />{tx("Go to WhatsApp orders", "روح على طلبات واتساب")}
        </Button>
      )}
    </Modal>
  );
}

function ConnectForm({ onDone }: { onDone: () => void }) {
  const tx = useTx();
  const [f, setF] = useState(EMPTY);
  const [sent, setSent] = useState(EMPTY);
  const save = useApiMutation<typeof EMPTY, WhatsAppState>("POST", "/whatsapp/connection", {
    invalidate: ["/whatsapp"], errorTitle: tx("Couldn't connect", "ما زبط الربط"),
    onSuccess: () => { setF(EMPTY); onDone(); },
  });
  // An error belongs to the value that was sent: it goes away as soon as that box is edited.
  const wrong = (k: keyof typeof EMPTY) => (f[k] === sent[k] ? save.error?.fields[k] : undefined);
  // "new-password" keeps the browser from filling a saved login password in; it ignores "off" on password boxes.
  const field = (k: keyof typeof EMPTY, label: string, { hidden = false, hint }: { hidden?: boolean; hint?: string } = {}) => (
    <Field label={label} hint={hint} error={wrong(k)}>
      <Input dir="ltr" name={`whatsapp_${k}`} aria-label={label} aria-invalid={!!wrong(k)} className={wrong(k) && "border-danger"} type={hidden ? "password" : "text"}
        autoComplete={hidden ? "new-password" : "off"} spellCheck={false} value={f[k]} onChange={(e) => setF((s) => ({ ...s, [k]: e.target.value }))} />
    </Field>
  );
  return (
    <form className="space-y-4" onSubmit={(e) => { e.preventDefault(); setSent(f); save.mutate(f); }}>
      <p className="text-[13.5px] leading-relaxed text-ink-2">
        {tx("You need a WhatsApp Business number on Meta's platform. Copy these four values from your Meta app: the first three are under WhatsApp → API Setup, the last under App settings → Basic.",
          "بتحتاج رقم واتساب أعمال على منصة Meta. انسخ هالأربع قيم من تطبيقك بـ Meta: أول ثلاثة من WhatsApp ← API Setup، والأخيرة من App settings ← Basic.")}
      </p>
      <a href="https://developers.facebook.com/apps" target="_blank" rel="noopener noreferrer" className="inline-flex items-center gap-1.5 text-[13.5px] font-medium text-terra underline-offset-4 hover:underline">{tx("Open my Meta apps", "افتح تطبيقاتي بـ Meta")}<ExternalLink size={13} /></a>
      <div className="grid gap-4 sm:grid-cols-2">
        {field("phone_number_id", tx("Phone number ID", "معرّف رقم الهاتف"), { hint: tx("Not the phone number itself", "مش رقم التلفون نفسه") })}
        {field("waba_id", tx("WhatsApp Business account ID", "معرّف حساب واتساب للأعمال"), { hint: tx("Digits only", "أرقام بس") })}
      </div>
      {field("token", tx("Access token", "رمز الدخول"), { hidden: true })}
      {field("app_secret", tx("App secret", "سر التطبيق"), { hidden: true, hint: tx("32 characters", "32 خانة") })}
      <p className="text-[12.5px] text-ink-3">{tx("They are stored encrypted. Meta may charge you for messages you send.", "بتنحفظ مشفّرة. Meta ممكن تحاسبك على الرسائل اللي بتبعثها.")}</p>
      <Button type="submit" variant="olive" className="w-full" loading={save.isPending} disabled={Object.values(f).some((v) => !v.trim())}><WhatsAppIcon />{tx("Connect WhatsApp", "اربط واتساب")}</Button>
    </form>
  );
}

function Linked({ link, onAgain, onGone }: { link: WhatsAppLink; onAgain: () => void; onGone: () => void }) {
  const tx = useTx();
  const { can } = useSession();
  const [sure, setSure] = useState(false);
  const [naming, setNaming] = useState(false);
  const check = useApiMutation<undefined>("POST", "/whatsapp/connection/check", { invalidate: ["/whatsapp"], errorTitle: tx("The check didn't pass", "الفحص ما زبط"), onSuccess: () => toast(tx("The number answers", "الرقم شغّال")) });
  const off = useApiMutation<undefined>("DELETE", "/whatsapp/connection", { invalidate: ["/whatsapp"], errorTitle: tx("Couldn't disconnect", "ما قدرنا نفصل"), onSuccess: () => { toast(tx("WhatsApp disconnected", "انفصل واتساب"), tx("Your orders are kept.", "طلباتك محفوظة.")); onGone(); } });
  return (
    <div className="space-y-5">
      <div className="flex items-center gap-3">
        <span className="grid size-12 shrink-0 place-items-center rounded-2xl bg-olive-soft text-olive"><WhatsAppIcon size={24} /></span>
        <div className="min-w-0 flex-1">
          <p className="truncate font-medium text-ink"><bdi>{link.verified_name || link.display_phone}</bdi></p>
          <p className="num text-[13px] text-ink-3" dir="ltr" style={{ textAlign: "start" }}>{link.display_phone}</p>
        </div>
        <WhatsAppBadge link={link} />
      </div>
      {link.status === "error" && <p role="alert" className="rounded-xl bg-danger/10 p-3 text-[13px] text-danger">{tx("WhatsApp no longer accepts the access token. Connect the number again with a new one.", "واتساب ما عاد يقبل رمز الدخول. اربط الرقم من جديد برمز جديد.")}</p>}
      {link.status === "waiting" && link.webhook_url && link.verify_token && (
        <div className="space-y-3 rounded-2xl bg-saffron-soft/60 p-4">
          <p className="text-[13.5px] leading-relaxed text-ink">{tx("Last step: in your Meta app open WhatsApp → Configuration, paste these two, press Verify, then subscribe to “messages”.", "آخر خطوة: بتطبيقك بـ Meta افتح WhatsApp ← Configuration، الصق هدول، اضغط Verify، وبعدين اشترك بـ messages.")}</p>
          <CopyRow label={tx("Callback URL", "رابط Callback URL")} value={link.webhook_url} />
          <CopyRow label={tx("Verify token", "رمز Verify token")} value={link.verify_token} />
          <p className="flex items-center gap-2 text-[12.5px] text-ink-2"><span className="idrak-dots"><i /><i /><i /></span>{tx("Waiting for Meta to answer", "عم نستنى رد Meta")}</p>
        </div>
      )}
      {link.status === "active" && <p className="text-[13.5px] text-ink-2">{link.last_message_at ? tx(`Last message ${timeAgo(link.last_message_at, tx.locale)}`, `آخر رسالة ${timeAgo(link.last_message_at, tx.locale)}`) : tx("No messages yet. Send one to this number to try it.", "لسا ما وصلت رسائل. ابعث رسالة لهالرقم لتجرّبه.")}</p>}
      {link.verified_name === "Test Number" && <p className="rounded-xl bg-saffron-soft p-3 text-[13px] leading-relaxed text-ink">{tx("This is Meta's test number, not your shop's. It only reaches phone numbers you added and verified under WhatsApp → API Setup. To answer real customers, connect your shop's own number.", "هاد رقم تجريبي من Meta، مش رقم محلك. رسائله بتوصل بس للأرقام اللي ضفتها وأكدتها من WhatsApp ← API Setup. لترد على زبائن حقيقيين، اربط رقم محلك.")}</p>}
      {link.notice_status && link.notice_status !== "APPROVED" && <p className="text-[12.5px] text-ink-3">{tx("Alerts by WhatsApp start after Meta approves Idrak's message, usually within a day.", "التنبيهات بواتساب بتبلّش بعد ما توافق Meta على رسالة إدراك، عادةً خلال يوم.")}</p>}
      {can("manager") && (
        <div className="flex flex-wrap gap-2">
          <Button size="sm" variant="secondary" loading={check.isPending} onClick={() => check.mutate(undefined)}><RefreshCw size={14} />{tx("Check the number", "افحص الرقم")}</Button>
          <Button size="sm" variant="secondary" onClick={onAgain}>{tx("Change details", "غيّر البيانات")}</Button>
          {link.status !== "error" && <Button size="sm" variant="secondary" aria-expanded={naming} onClick={() => setNaming((v) => !v)}><BadgeCheck size={14} />{tx("Activate a new name", "فعّل اسم جديد")}</Button>}
          {sure ? <Button size="sm" variant="danger" loading={off.isPending} onClick={() => off.mutate(undefined)}>{tx("Yes, disconnect", "أيوه، افصله")}</Button>
            : <Button size="sm" variant="ghost" onClick={() => setSure(true)}><Unplug size={14} />{tx("Disconnect", "افصل")}</Button>}
        </div>
      )}
      {naming && can("manager") && link.status !== "error" && <NewName onDone={() => setNaming(false)} />}
    </div>
  );
}

type NameState = { name: string; new_name: string; stage: "pending" | "declined" | "approved" | null };

function NewName({ onDone }: { onDone: () => void }) {
  const tx = useTx();
  const [pin, setPin] = useState("");
  const [sent, setSent] = useState("");
  const q = useApiQuery<NameState>("/whatsapp/connection/name", { retry: false, staleTime: 0 });
  const save = useApiMutation<{ pin: string }>("POST", "/whatsapp/connection/name", {
    invalidate: ["/whatsapp"], errorTitle: tx("The name wasn't activated", "ما تفعّل الاسم"),
    onSuccess: () => { toast(tx("The number is registered again", "انعاد تسجيل الرقم"), tx("Customers see the new name once WhatsApp updates it.", "الزبائن بيشوفوا الاسم الجديد لما واتساب يحدّثه.")); onDone(); },
  });
  const wrong = pin === sent ? save.error?.fields.pin : undefined;
  if (q.isPending) return <Skeleton className="h-28" />;
  if (q.isError) return <p role="alert" className="rounded-xl bg-danger/10 p-3 text-[13px] text-danger">{q.error.message === "network" ? tx("Can't reach the Idrak server", "ما قدرنا نوصل لسيرفر إدراك") : q.error.message}</p>;
  const { name, new_name, stage } = q.data;
  return (
    <div className="space-y-3 rounded-2xl bg-saffron-soft/60 p-4 text-[13.5px] leading-relaxed text-ink">
      <p>{tx("Name on WhatsApp: ", "الاسم على واتساب: ")}<bdi className="font-medium">{name || "—"}</bdi>{new_name && new_name !== name && <><br />{tx("New name: ", "الاسم الجديد: ")}<bdi className="font-medium">{new_name}</bdi></>}</p>
      {stage === "pending" ? <p>{tx("Meta is still reviewing the name. Come back here after it is approved.", "Meta لسا بتراجع الاسم. ارجع لهون بعد ما توافق عليه.")}</p>
        : stage === "declined" ? <p>{tx("Meta declined this name. Change it in WhatsApp Manager and wait for approval.", "Meta رفضت هالاسم. غيّره من WhatsApp Manager واستنى الموافقة.")}</p>
          : (
            <form className="space-y-3" onSubmit={(e) => { e.preventDefault(); setSent(pin); save.mutate({ pin }); }}>
              <p>{tx("Only do this if you changed the name in WhatsApp Manager and Meta approved it. You have 14 days from the approval.", "اعملها بس إذا غيّرت الاسم من WhatsApp Manager ووافقت عليه Meta. معك 14 يوم من الموافقة.")}</p>
              <Field label={tx("The number's PIN", "الرقم السري لرقم واتساب")} error={wrong}
                hint={tx("The 6-digit two-step PIN. If you never set one, choose one now and keep it.", "رقم التحقق بخطوتين، 6 أرقام. إذا ما عملت واحد قبل، اختار واحد هلأ واحفظه.")}>
                <Input dir="ltr" name="whatsapp_pin" type="password" inputMode="numeric" autoComplete="new-password" maxLength={6} aria-invalid={!!wrong} className={wrong && "border-danger"}
                  aria-label={tx("The number's PIN", "الرقم السري لرقم واتساب")} value={pin} onChange={(e) => setPin(e.target.value)} />
              </Field>
              <Button type="submit" size="sm" variant="olive" loading={save.isPending} disabled={pin.trim().length !== 6}>{tx("Activate the name", "فعّل الاسم")}</Button>
            </form>
          )}
    </div>
  );
}
