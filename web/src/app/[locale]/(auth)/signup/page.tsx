"use client";
import Link from "next/link";
import { useSearchParams } from "next/navigation";
import { Suspense, useState } from "react";
import { useLocale, useTx } from "@/i18n";
import { supabase } from "@/lib/supabase";
import { inviteIn, localPath } from "@/lib/invite";
import { Button, Field, Input } from "@/components/ui";
import { toast } from "@/components/ui/toast";
import GoogleButton, { OrDivider } from "@/components/GoogleButton";

function SignupInner() {
  const locale = useLocale();
  const tx = useTx();
  const params = useSearchParams();
  const next = localPath(params.get("next"));
  const invite = inviteIn(next);
  const invited = invite ? params.get("email") : null;
  const loginHref = `/${locale}/login${next ? `?${new URLSearchParams({ ...(invited && { email: invited }), next })}` : ""}`;
  const [form, setForm] = useState({ name: "", email: params.get("email") || "" });
  const [loading, setLoading] = useState(false);
  const [sent, setSent] = useState(false);

  /** The address is proved first and the password chosen after, so one set earlier by somebody else is always replaced. */
  async function submit(e: React.FormEvent) {
    e.preventDefault();
    setLoading(true);
    const { error } = await supabase().auth.signInWithOtp({
      email: form.email,
      options: { data: { full_name: form.name, locale, ...(invite && { invite }) }, emailRedirectTo: `${window.location.origin}${invite ? next : `/${locale}/onboarding`}` },
    });
    setLoading(false);
    if (error) return toast(tx("Couldn't send the email", "ما قدرنا نبعث الإيميل"), error.message, "error");
    setSent(true);
  }

  if (sent) {
    return (
      <div>
        <h1 className="font-serif text-[32px] text-ink">{tx("Check your email", "شيّك إيميلك")}</h1>
        <p className="mt-3 text-ink-2">{invite
          ? tx(`We sent a link to ${form.email}. Open it to choose your password and accept the invitation.`, `بعتنا رابط على ${form.email}. افتحه عشان تختار كلمة المرور وتقبل الدعوة.`)
          : tx(`We sent a link to ${form.email}. Open it to choose your password and start your 14-day trial.`, `بعتنا رابط على ${form.email}. افتحه عشان تختار كلمة المرور وتبدأ تجربتك المجانية لمدة 14 يوم.`)}</p>
        <p className="mt-6 text-sm text-ink-3">{tx("No email? Check spam, or wait a minute and try again.", "ما وصلك إيميل؟ شيّك البريد المزعج، أو استنى دقيقة وجرّب مرة ثانية.")}{!invite && " "}{!invite && tx("Just exploring? Use one of the demo accounts on the sign-in page.", "بس حابب تتفرج؟ استعمل حساب من الحسابات التجريبية بصفحة الدخول.")}</p>
        <Button href={loginHref} variant="secondary" className="mt-6">{tx("Back to sign in", "رجوع لتسجيل الدخول")}</Button>
      </div>
    );
  }

  return (
    <div>
      <h1 className="font-serif text-[34px] leading-tight text-ink">{invite ? tx("Create your account to join", "أنشئ حسابك وانضم") : tx("Start your free trial", "ابدأ تجربتك المجانية")}</h1>
      <p className="mt-2 text-ink-2">{invite ? tx("Use the address the invitation was sent to. We'll email you a link, then you choose your password and accept.", "استعمل الإيميل اللي وصلته الدعوة. بنبعتلك عليه رابط، وبعدها بتختار كلمة المرور وبتقبل الدعوة.") : tx("14 days, no card. We'll email you a link, then you choose your password and start.", "14 يوم بدون بطاقة. بنبعتلك رابط على إيميلك، وبعدها بتختار كلمة المرور وبتبدأ.")}</p>
      <div className="mt-8"><GoogleButton next={next || undefined} /></div>
      <OrDivider />
      <form onSubmit={submit} className="space-y-4">
        <Field label={tx("Your name", "اسمك")}><Input value={form.name} onChange={(e) => setForm({ ...form, name: e.target.value })} required autoComplete="name" /></Field>
        <Field label={tx("Work email", "إيميل الشغل")}><Input type="email" dir="ltr" readOnly={!!invited} value={form.email} onChange={(e) => setForm({ ...form, email: e.target.value })} required autoComplete="email" /></Field>
        <Button type="submit" size="lg" className="w-full" loading={loading}>{tx("Email me the link", "ابعتلي الرابط")}</Button>
        <p className="text-xs text-ink-3">{tx("By continuing you agree to our Terms and Privacy Policy.", "بالمتابعة إنت موافق على الشروط وسياسة الخصوصية.")}</p>
      </form>
      <p className="mt-6 text-center text-sm text-ink-2">{tx("Already have an account?", "عندك حساب؟")} <Link href={loginHref} className="font-medium text-terra">{tx("Sign in", "سجّل دخول")}</Link></p>
    </div>
  );
}

export default function SignupPage() {
  return <Suspense><SignupInner /></Suspense>;
}
