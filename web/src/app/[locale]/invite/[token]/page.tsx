"use client";
import { useParams } from "next/navigation";
import { useRouter } from "@/lib/router";
import { useEffect, useState } from "react";
import { useLocale, useTx } from "@/i18n";
import { supabase } from "@/lib/supabase";
import { api, ApiError, publicApi, setOrgId } from "@/lib/api";
import { type Invitation, inviteState, mustChoosePassword, sameEmail } from "@/lib/invite";
import { Logo } from "@/components/Logo";
import { Button, Card, Field, Input, Spinner } from "@/components/ui";
import { toast } from "@/components/ui/toast";

export default function InvitePage() {
  const { token } = useParams<{ token: string }>();
  const locale = useLocale();
  const tx = useTx();
  const router = useRouter();
  const [inv, setInv] = useState<Invitation | "none" | "unreachable" | undefined>(undefined);
  const [account, setAccount] = useState<string | null | undefined>(undefined);
  const [choose, setChoose] = useState<boolean | undefined>(undefined);
  const [password, setPassword] = useState("");
  const [loading, setLoading] = useState(false);
  useEffect(() => {
    publicApi<Invitation>(`/invitations/${token}`).then(setInv)
      .catch((e) => setInv(e instanceof ApiError && e.status === 404 ? "none" : "unreachable"));
    const { data } = supabase().auth.onAuthStateChange((_e, s) => {
      setAccount(s?.user.email ?? null);
      setChoose((was) => was ?? (s ? mustChoosePassword(s.access_token, s.user.app_metadata?.providers) : undefined));
    });
    return () => data.subscription.unsubscribe();
  }, [token]);
  async function accept(e: React.FormEvent) {
    e.preventDefault();
    if (choose && password.length < 8) return toast(tx("At least 8 characters", "8 أحرف على الأقل"), undefined, "error");
    setLoading(true);
    try {
      if (choose) {
        const { error } = await supabase().auth.updateUser({ password });
        if (error && error.code !== "same_password") throw error;
        setChoose(false);
      }
      const r = await api<{ org_id: string }>(`/invitations/${token}/accept`, { method: "POST" });
      setOrgId(r.org_id);
      router.replace(`/${locale}/app`);
    } catch (e) {
      toast(tx("Couldn't accept", "ما زبط القبول"), (e as Error).message, "error");
      setLoading(false);
    }
  }
  const roles: Record<string, [string, string]> = { owner: ["Owner", "مالك"], manager: ["Manager", "مدير"], accountant: ["Accountant", "محاسب"], cashier: ["Cashier", "كاشير"] };
  const next = encodeURIComponent(`/${locale}/invite/${token}`);
  const found = typeof inv === "object" ? inv : null;
  const state = found && inviteState(found);
  const address = (email: string) => <b dir="ltr" className="break-all">{email}</b>;
  const choices = found && (
    <div className="grid gap-2">
      <Button href={`/${locale}/signup?email=${encodeURIComponent(found.email)}&next=${next}`} size="lg">{tx("Create account to join", "أنشئ حساب وانضم")}</Button>
      <Button href={`/${locale}/login?email=${encodeURIComponent(found.email)}&next=${next}`} variant="secondary">{tx("I already have an account", "عندي حساب")}</Button>
    </div>
  );
  return (
    <div className="grain grid min-h-dvh place-items-center bg-paper px-5">
      <Card className="w-full max-w-md p-8 text-center">
        <div className="flex justify-center"><Logo locale={locale} /></div>
        {(inv === undefined || (found && account === undefined)) && <div className="mt-8 flex justify-center"><Spinner /></div>}
        {inv === "none" && <p className="mt-8 text-ink-2">{tx("This invitation is invalid or has expired.", "الدعوة مش صالحة أو انتهت.")}</p>}
        {inv === "unreachable" && (
          <>
            <p className="mt-8 text-ink-2">{tx("We couldn't load this invitation. Check your connection and try again.", "ما قدرنا نفتح الدعوة. تأكد من الإنترنت وجرّب مرة ثانية.")}</p>
            <Button className="mt-6 w-full" size="lg" onClick={() => window.location.reload()}>{tx("Try again", "جرّب مرة ثانية")}</Button>
          </>
        )}
        {found && account !== undefined && (
          <>
            <h1 className="mt-8 font-serif text-[26px] text-ink">{tx(`Join ${found.name}`, `انضم لـ ${found.name_ar || found.name}`)}</h1>
            <p className="mt-2 text-ink-2">{tx("You've been invited as", "انعزمت كـ")} <b>{tx(...(roles[found.role] || [found.role, found.role]))}</b> · <span dir="ltr">{found.email}</span></p>
            {state === "accepted" ? <p className="mt-6 text-sm text-ink-3">{tx("This invitation was already used.", "الدعوة مستخدمة.")}</p>
            : state === "revoked" ? <p className="mt-6 text-sm text-ink-3">{tx("This invitation was withdrawn. Ask the business for a new one.", "الدعوة انسحبت. اطلب من المشروع دعوة جديدة.")}</p>
            : state === "expired" ? <p className="mt-6 text-sm text-ink-3">{tx("This invitation has expired. Ask the business for a new one.", "الدعوة انتهت. اطلب من المشروع دعوة جديدة.")}</p>
            : account === null ? <div className="mt-8">{choices}</div>
            : sameEmail(account, found.email) ? (
              <form onSubmit={accept} className="mt-8 grid gap-4 text-start">
                {choose && (
                  <Field label={tx("Choose your password", "اختار كلمة المرور")} hint={tx("At least 8 characters. You'll use it to sign in next time.", "8 أحرف على الأقل. رح تدخل فيها المرة الجاي.")}>
                    <Input type="password" dir="ltr" value={password} onChange={(e) => setPassword(e.target.value)} required autoComplete="new-password" />
                  </Field>
                )}
                <Button type="submit" className="w-full" size="lg" loading={loading}>{tx("Accept invitation", "قبول الدعوة")}</Button>
              </form>
            ) : (
              <div className="mt-6 grid gap-4">
                <div role="alert" className="rounded-lg bg-saffron-soft px-4 py-3 text-start text-sm text-ink">
                  <p>{tx("You're signed in as", "إنت داخل بحساب")} {address(account)}</p>
                  <p className="mt-1">{tx("The invitation is for", "والدعوة لـ")} {address(found.email)}</p>
                </div>
                {choices}
                <p className="text-xs text-ink-3">{tx("Only this tab will use the invited address. Your other tabs stay signed in as they are.", "بس هاد التبويب رح يستعمل الإيميل المدعو. باقي التبويبات بتضل داخلة متل ما هي.")}</p>
              </div>
            )}
          </>
        )}
      </Card>
    </div>
  );
}
