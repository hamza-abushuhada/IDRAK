"use client";
import { useRouter } from "@/lib/router";
import { useEffect, useState } from "react";
import { useLocale, useTx } from "@/i18n";
import { resettingFor, supabase } from "@/lib/supabase";
import { Button, Input, Spinner } from "@/components/ui";
import { AuthField } from "@/components/AuthField";
import { toast } from "@/components/ui/toast";

export default function ResetPage() {
  const locale = useLocale();
  const tx = useTx();
  const router = useRouter();
  const [pw, setPw] = useState("");
  const [loading, setLoading] = useState(false);
  const [who, setWho] = useState<{ id: string; email: string } | null | undefined>(undefined);
  useEffect(() => {
    let here = true;
    resettingFor().catch(() => null).then((w) => { if (here) setWho(w); });
    return () => { here = false; };
  }, []);
  async function submit(e: React.FormEvent) {
    e.preventDefault();
    if (pw.length < 8) return toast(tx("At least 8 characters", "8 أحرف على الأقل"), undefined, "error");
    setLoading(true);
    const { data } = await supabase().auth.getSession();
    if (!who || data.session?.user.id !== who.id) { setLoading(false); return setWho(null); }
    const { error } = await supabase().auth.updateUser({ password: pw });
    setLoading(false);
    if (error) return toast(tx("Couldn't update password", "ما قدرنا نغيّر كلمة المرور"), error.message, "error");
    toast(tx("Password updated", "تم تغيير كلمة المرور"));
    router.replace(`/${locale}/app`);
  }
  if (who === undefined) return <div className="flex justify-center py-16"><Spinner /></div>;
  if (!who) return (
    <div>
      <h1 className="font-serif text-[32px] text-ink">{tx("This link no longer works", "هالرابط ما عاد يشتغل")}</h1>
      <p className="mt-2 text-ink-2">{tx("It expired or was already used. Ask for a new one to change your password.", "انتهى أو انستعمل من قبل. اطلب رابط جديد لتغيّر كلمة المرور.")}</p>
      <Button href={`/${locale}/forgot-password`} size="lg" className="mt-8 w-full">{tx("Send me a new link", "ابعتلي رابط جديد")}</Button>
    </div>
  );
  return (
    <div>
      <h1 className="font-serif text-[32px] text-ink">{tx("Choose a new password", "اختار كلمة مرور جديدة")}</h1>
      <p className="mt-2 text-ink-2">{tx("For the account", "لحساب")} <b dir="ltr" className="break-all">{who.email}</b></p>
      <form onSubmit={submit} className="mt-8 space-y-4">
        <AuthField label={tx("New password", "كلمة المرور الجديدة")}>{(id) => <Input id={id} type="password" autoComplete="new-password" minLength={8} dir="ltr" value={pw} onChange={(e) => setPw(e.target.value)} required />}</AuthField>
        <Button type="submit" size="lg" className="w-full" loading={loading}>{tx("Save password", "حفظ")}</Button>
      </form>
    </div>
  );
}
