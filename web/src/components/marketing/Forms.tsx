"use client";
import { useState } from "react";
import { ApiError, publicApi } from "@/lib/http";
import { Button, Input, Textarea } from "@/components/ui";
import { useCopy } from "./use-copy";
import { EMAIL_RE } from "./copy";
import { Arrow } from "./primitives";

const lbl = "mb-1.5 block text-[14.5px] font-medium text-ink";
const fieldErr = "mt-1.5 text-[15px] text-danger";

export function ContactForm() {
  const { c, locale } = useCopy();
  const F = c.contact.form;
  const [v, setV] = useState({ name: "", email: "", phone: "", message: "" });
  const [busy, setBusy] = useState(false);
  const [err, setErr] = useState("");
  const [sent, setSent] = useState(false);
  const set = (k: keyof typeof v) => (e: React.ChangeEvent<HTMLInputElement | HTMLTextAreaElement>) => setV((s) => ({ ...s, [k]: e.target.value }));

  async function submit(e: React.FormEvent) {
    e.preventDefault();
    if (!v.name.trim() || !v.email.trim() || !v.message.trim()) return setErr(F.required);
    if (!EMAIL_RE.test(v.email.trim())) return setErr(F.invalidEmail);
    setErr("");
    setBusy(true);
    try {
      await publicApi("/public/contact", { method: "POST", json: { name: v.name.trim(), email: v.email.trim(), phone: v.phone.trim() || null, message: v.message.trim(), locale } });
      setSent(true);
    } catch (e) {
      // Kept in our inbox even when the notice email to the team didn't go out, so sending it again would only repeat it.
      if (e instanceof ApiError && e.status === 503 && e.message.startsWith("Message saved")) setSent(true);
      else setErr(`${F.errorTitle}. ${e instanceof ApiError && e.status === 429 ? F.busyBody : F.errorBody}`);
    } finally {
      setBusy(false);
    }
  }

  if (sent) {
    return (
      <div role="status" className="rounded-[16px] border border-olive/30 bg-olive-soft/50 p-8">
        <p className="font-serif text-[26px] text-ink rtl:font-semibold">{F.successTitle}</p>
        <p className="mt-2 text-[16px] text-ink-2">{F.successBody}</p>
      </div>
    );
  }

  return (
    <form onSubmit={submit} noValidate className="space-y-5">
      <div className="grid grid-cols-1 gap-5 sm:grid-cols-2">
        <div>
          <label htmlFor="cf-name" className={lbl}>{F.name}</label>
          <Input id="cf-name" autoComplete="name" value={v.name} onChange={set("name")} maxLength={200} className="h-11 bg-[#FFFCF7] text-[16px]" required />
        </div>
        <div>
          <label htmlFor="cf-email" className={lbl}>{F.email}</label>
          <Input id="cf-email" type="email" dir="ltr" autoComplete="email" value={v.email} onChange={set("email")} maxLength={200} className="h-11 bg-[#FFFCF7] text-[16px] rtl:text-right" required />
        </div>
      </div>
      <div>
        <label htmlFor="cf-phone" className={lbl}>{F.phone} <span className="font-normal text-ink-3">({F.optional})</span></label>
        <Input id="cf-phone" type="tel" dir="ltr" autoComplete="tel" placeholder={F.phonePlaceholder} value={v.phone} onChange={set("phone")} className="h-11 bg-[#FFFCF7] text-[16px] rtl:text-right" />
      </div>
      <div>
        <label htmlFor="cf-msg" className={lbl}>{F.message}</label>
        <Textarea id="cf-msg" rows={6} placeholder={F.messagePlaceholder} value={v.message} onChange={set("message")} maxLength={5000} className="bg-[#FFFCF7] text-[16px]" required />
      </div>
      {err && <p role="alert" className={fieldErr}>{err}</p>}
      <Button type="submit" size="lg" loading={busy}>
        {F.send} {!busy && <Arrow size={15} />}
      </Button>
    </form>
  );
}
