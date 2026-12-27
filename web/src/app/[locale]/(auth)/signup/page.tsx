"use client";
import Link from "next/link";
import { useSearchParams } from "next/navigation";
import { useRouter } from "@/lib/router";
import { Suspense, useState } from "react";
import { useLocale, useTx } from "@/i18n";
import { signInAs, supabase } from "@/lib/supabase";
import { inviteIn, localPath } from "@/lib/invite";
import { Button, Field, Input } from "@/components/ui";
import { toast } from "@/components/ui/toast";
import GoogleButton, { OrDivider } from "@/components/GoogleButton";

function SignupInner() {
  const locale = useLocale();
  const tx = useTx();
  const router = useRouter();
  const params = useSearchParams();
  const next = localPath(params.get("next"));
  const invite = inviteIn(next);
  const invited = invite ? params.get("email") : null;
  const loginHref = `/${locale}/login${next ? `?${new URLSearchParams({ ...(invited && { email: invited }), next })}` : ""}`;
  const [form, setForm] = useState({ name: "", email: params.get("email") || "", password: "" });
  const [loading, setLoading] = useState(false);
  const [sent, setSent] = useState(false);

  /** An invited person proves the address first and chooses a password on the invitation page, so one set earlier by somebody else is replaced. */
  async function confirmFirst() {
    setLoading(true);
    const { error } = await supabase().auth.signInWithOtp({
      email: form.email, options: { data: { full_name: form.name, locale, invite }, emailRedirectTo: `${window.location.origin}${next}` },
    });
    setLoading(false);
    if (error) return toast(tx("Couldn't send the email", "ما قدرنا نبعث الإيميل"), error.message, "error");
    setSent(true);
  }

  async function submit(e: React.FormEvent) {
    e.preventDefault();
    if (invite) return confirmFirst();
    if (form.password.length < 8) return toast(tx("Password must be at least 8 characters", "كلمة المرور لازم تكون 8 أحرف أو أكثر"), undefined, "error");
    setLoading(true);
    const { session, error, moved } = await signInAs(form.email, (auth) => auth.signUp({
      email: form.email, password: form.password,
      options: { data: { full_name: form.name, locale }, emailRedirectTo: `${window.location.origin}/${locale}/onboarding` },
    }));
    if (moved) return window.location.replace(next || `/${locale}/onboarding`);
    setLoading(false);
    if (error) return toast(tx("Couldn't create the account", "ما قدرنا ننشئ الحساب"), error.message, "error");
    if (session) {
      router.replace(next || `/${locale}/onboarding`);
    } else setSent(true);
  }

  if (sent) {
    return (
      <div>
        <h1 className="font-serif text-[32px] text-ink">{tx("Check your email", "شيّك إيميلك")}</h1>
        <p className="mt-3 text-ink-2">{invite
          ? tx(`We sent a link to ${form.email}. Open it to choose your password and accept the invitation.`, `بعتنا رابط على ${form.email}. افتحه عشان تختار كلمة المرور وتقبل الدعوة.`)
          : tx(`We sent a confirmation link to ${form.email}. Open it to start your 14-day trial.`, `بعتنا رابط تأكيد على ${form.email}. افتحه وابدأ تجربتك المجانية لمدة 14 يوم.`)}</p>
        <p className="mt-6 text-sm text-ink-3">{invite ? tx("No email? Check spam, or wait a minute and try again.", "ما وصلك إيميل؟ شيّك البريد المزعج، أو استنى دقيقة وجرّب مرة ثانية.") : tx("Just exploring? Use one of the demo accounts on the sign-in page.", "بس حابب تتفرج؟ استعمل حساب من الحسابات التجريبية بصفحة الدخول.")}</p>
        <Button href={loginHref} variant="secondary" className="mt-6">{tx("Back to sign in", "رجوع لتسجيل الدخول")}</Button>
      </div>
    );
  }

  return (
    <div>
      <h1 className="font-serif text-[34px] leading-tight text-ink">{invite ? tx("Create your account to join", "أنشئ حسابك وانضم") : tx("Start your free trial", "ابدأ تجربتك المجانية")}</h1>
      <p className="mt-2 text-ink-2">{invite ? tx("Use the address the invitation was sent to. We'll email you a link, then you choose your password and accept.", "استعمل الإيميل اللي وصلته الدعوة. بنبعتلك عليه رابط، وبعدها بتختار كلمة المرور وبتقبل الدعوة.") : tx("14 days, no card. Upload a file and see your Health Score in a minute.", "14 يوم بدون بطاقة. ارفع ملف وشوف صحة بياناتك خلال دقيقة.")}</p>
      <div className="mt-8"><GoogleButton next={next || undefined} /></div>
      <OrDivider />
      <form onSubmit={submit} className="space-y-4">
        <Field label={tx("Your name", "اسمك")}><Input value={form.name} onChange={(e) => setForm({ ...form, name: e.target.value })} required autoComplete="name" /></Field>
        <Field label={tx("Work email", "إيميل الشغل")}><Input type="email" dir="ltr" readOnly={!!invited} value={form.email} onChange={(e) => setForm({ ...form, email: e.target.value })} required autoComplete="email" /></Field>
        {!invite && <Field label={tx("Password", "كلمة المرور")} hint={tx("At least 8 characters", "8 أحرف على الأقل")}><Input type="password" dir="ltr" value={form.password} onChange={(e) => setForm({ ...form, password: e.target.value })} required autoComplete="new-password" /></Field>}
        <Button type="submit" size="lg" className="w-full" loading={loading}>{invite ? tx("Email me the link", "ابعتلي الرابط") : tx("Create account", "إنشاء الحساب")}</Button>
        <p className="text-xs text-ink-3">{tx("By continuing you agree to our Terms and Privacy Policy.", "بالمتابعة إنت موافق على الشروط وسياسة الخصوصية.")}</p>
      </form>
      <p className="mt-6 text-center text-sm text-ink-2">{tx("Already have an account?", "عندك حساب؟")} <Link href={loginHref} className="font-medium text-terra">{tx("Sign in", "سجّل دخول")}</Link></p>
    </div>
  );
}

export default function SignupPage() {
  return <Suspense><SignupInner /></Suspense>;
}
