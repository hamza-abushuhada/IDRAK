"use client";
import { useParams } from "next/navigation";
import { useRouter } from "@/lib/router";
import { useEffect, useState } from "react";
import { useLocale, useTx } from "@/i18n";
import { supabase } from "@/lib/supabase";
import { api, ApiError, publicApi, setOrgId } from "@/lib/api";
import { type Invitation, inviteState, sameEmail } from "@/lib/invite";
import { Logo } from "@/components/Logo";
import { Button, Card, Spinner } from "@/components/ui";
import { toast } from "@/components/ui/toast";

export default function InvitePage() {
  const { token } = useParams<{ token: string }>();
  const locale = useLocale();
  const tx = useTx();
  const router = useRouter();
  const [inv, setInv] = useState<Invitation | "none" | "unreachable" | undefined>(undefined);
  // Who this browser is signed in as: null for nobody, undefined until it is known.
  const [account, setAccount] = useState<string | null | undefined>(undefined);
  const [loading, setLoading] = useState(false);
  useEffect(() => {
    publicApi<Invitation>(`/invitations/${token}`).then(setInv)
      .catch((e) => setInv(e instanceof ApiError && e.status === 404 ? "none" : "unreachable"));
    // Followed, not read once: the sign-in can change in another tab while this page is open.
    const { data } = supabase().auth.onAuthStateChange((_e, s) => setAccount(s?.user.email ?? null));
    return () => data.subscription.unsubscribe();
  }, [token]);
  async function accept() {
    setLoading(true);
    try {
      const r = await api<{ org_id: string }>(`/invitations/${token}/accept`, { method: "POST" });
      setOrgId(r.org_id);
      router.replace(`/${locale}/app`);
    } catch (e) {
      toast(tx("Couldn't accept", "ما زبط القبول"), (e as Error).message, "error");
      setLoading(false);
    }
  }
  /** Sign this browser out, and only this browser, and stay on the invitation. */
  async function switchAccount() {
    setLoading(true);
    const { error } = await supabase().auth.signOut({ scope: "local" });
    setLoading(false);
    if (error) return toast(tx("Couldn't sign out", "ما زبط تسجيل الخروج"), error.message, "error");
    setOrgId(null);
  }
  const roles: Record<string, [string, string]> = { owner: ["Owner", "مالك"], manager: ["Manager", "مدير"], accountant: ["Accountant", "محاسب"], cashier: ["Cashier", "كاشير"] };
  const next = encodeURIComponent(`/${locale}/invite/${token}`);
  const found = typeof inv === "object" ? inv : null;
  const state = found && inviteState(found);
  const address = (email: string) => <b dir="ltr" className="break-all">{email}</b>;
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
            : account === null ? (
              <div className="mt-8 grid gap-2">
                <Button href={`/${locale}/signup?email=${encodeURIComponent(found.email)}&next=${next}`} size="lg">{tx("Create account to join", "أنشئ حساب وانضم")}</Button>
                <Button href={`/${locale}/login?email=${encodeURIComponent(found.email)}&next=${next}`} variant="secondary">{tx("I already have an account", "عندي حساب")}</Button>
              </div>
            ) : sameEmail(account, found.email) ? (
              <Button className="mt-8 w-full" size="lg" loading={loading} onClick={accept}>{tx("Accept invitation", "قبول الدعوة")}</Button>
            ) : (
              <div className="mt-6 grid gap-4">
                <div role="alert" className="rounded-lg bg-saffron-soft px-4 py-3 text-start text-sm text-ink">
                  <p>{tx("This browser is signed in as", "هاد المتصفح داخل بحساب")} {address(account)}</p>
                  <p className="mt-1">{tx("The invitation is for", "والدعوة لـ")} {address(found.email)}</p>
                </div>
                <Button className="w-full" size="lg" loading={loading} onClick={switchAccount}>{tx("Use the invited address", "استعمل الإيميل المدعو")}</Button>
                <p className="text-xs text-ink-3">{tx("You'll be signed out here first, in every tab of this browser. Then sign in or create an account with the invited address.", "أول إشي رح نطلعك من حسابك هون، بكل تبويبات هاد المتصفح. بعدها سجّل دخول أو أنشئ حساب بالإيميل المدعو.")}</p>
              </div>
            )}
          </>
        )}
      </Card>
    </div>
  );
}
