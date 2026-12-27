"use client";
import { useRouter } from "@/lib/router";
import { useEffect, useState } from "react";
import clsx from "clsx";
import { Check, Plus, Trash2 } from "lucide-react";
import { useLocale, useTx } from "@/i18n";
import { choosePassword, supabase } from "@/lib/supabase";
import { api, setOrgId } from "@/lib/api";
import { type Invitation, mustChoosePassword } from "@/lib/invite";
import { releaseTab } from "@/lib/tab";
import { Logo } from "@/components/Logo";
import { Button, Card, Field, Input, Select, Spinner } from "@/components/ui";
import { toast } from "@/components/ui/toast";
import { useRoleLabel } from "@/components/workspace/common";

const INDUSTRIES = [
  { v: "minimarket", en: "Mini-market / grocery", ar: "ميني ماركت / بقالة" },
  { v: "pharmacy", en: "Pharmacy", ar: "صيدلية" },
  { v: "restaurant", en: "Restaurant / café / bakery", ar: "مطعم / كافيه / مخبز" },
  { v: "fashion", en: "Fashion & retail", ar: "ألبسة ومحلات تجزئة" },
  { v: "other", en: "Other", ar: "غير ذلك" },
];
const CITIES = ["Amman", "Irbid", "Zarqa", "Aqaba", "Salt", "Madaba", "Jerash", "Karak", "Mafraq", "Ajloun"];
const CITIES_AR: Record<string, string> = { Amman: "عمّان", Irbid: "إربد", Zarqa: "الزرقاء", Aqaba: "العقبة", Salt: "السلط", Madaba: "مادبا", Jerash: "جرش", Karak: "الكرك", Mafraq: "المفرق", Ajloun: "عجلون" };

type Waiting = Pick<Invitation, "role" | "name" | "name_ar"> & { token: string | null };

export default function Onboarding() {
  const locale = useLocale();
  const tx = useTx();
  const router = useRouter();
  const roleLabel = useRoleLabel();
  const [email, setEmail] = useState("");
  const [waiting, setWaiting] = useState<Waiting[] | "unreachable" | undefined>(undefined);
  const [linkSent, setLinkSent] = useState(false);
  const [choose, setChoose] = useState(false);
  const [password, setPassword] = useState("");
  const [step, setStep] = useState(0);
  const [loading, setLoading] = useState(false);
  const [name, setName] = useState("");
  const [nameAr, setNameAr] = useState("");
  const [industry, setIndustry] = useState("minimarket");
  const [city, setCity] = useState("Amman");
  const [tax, setTax] = useState("");
  const [branches, setBranches] = useState([{ name: "", name_ar: "", area: "" }]);

  useEffect(() => {
    supabase().auth.getSession().then(({ data }) => {
      const s = data.session;
      if (!s) return router.replace(`/${locale}/login?next=/${locale}/onboarding`);
      setEmail(s.user.email ?? "");
      if (new URLSearchParams(window.location.search).has("new")) return setWaiting([]);
      Promise.all([api<Waiting[]>("/me/invitations"), api<{ orgs: unknown[] }>("/me")]).then(([invitations, { orgs }]) => {
        if (orgs.length && !invitations.length) return router.replace(`/${locale}/app`);
        setChoose(!orgs.length && mustChoosePassword(s.access_token, s.user.app_metadata?.providers));
        setWaiting(invitations);
      }, () => setWaiting("unreachable"));
    });
  }, [locale, router]);

  async function savePassword(e: React.FormEvent) {
    e.preventDefault();
    if (password.length < 8) return toast(tx("At least 8 characters", "8 أحرف على الأقل"), undefined, "error");
    setLoading(true);
    try {
      await choosePassword(password);
      setChoose(false);
    } catch (err) {
      toast(tx("Couldn't save the password", "ما قدرنا نحفظ كلمة المرور"), (err as Error).message, "error");
    }
    setLoading(false);
  }

  async function emailLink() {
    setLoading(true);
    const { error } = await supabase().auth.signInWithOtp({ email, options: { emailRedirectTo: `${window.location.origin}/${locale}/onboarding`, shouldCreateUser: false } });
    setLoading(false);
    if (error) return toast(tx("Couldn't send the link", "ما قدرنا نبعث الرابط"), error.message, "error");
    setLinkSent(true);
  }

  async function signOut() {
    releaseTab();
    await supabase().auth.signOut();
    setOrgId(null);
    window.location.replace(`/${locale}/login`);
  }

  async function create(then: "upload" | "app") {
    setLoading(true);
    try {
      const res = await api<{ id: string }>("/orgs", { method: "POST", json: {
        name: name || nameAr, name_ar: nameAr || null, industry, city, locale, tax_number: tax || null,
        branches: branches.filter((b) => b.name || b.name_ar).map((b) => ({ name: b.name || b.name_ar, name_ar: b.name_ar || null, city, area: b.area || null })),
      } });
      setOrgId(res.id);
      router.replace(`/${locale}/app${then === "upload" ? "/data" : ""}`);
    } catch (e) {
      toast(tx("Couldn't create your business", "ما قدرنا ننشئ المشروع"), (e as Error).message, "error");
      setLoading(false);
    }
  }
  async function demo() {
    setLoading(true);
    try {
      const r = await api<{ id: string }>("/me/join-demo", { method: "POST" });
      setOrgId(r.id);
      router.replace(`/${locale}/app`);
    } catch (e) {
      toast(tx("Demo not available", "العرض التجريبي مش متاح"), (e as Error).message, "error");
      setLoading(false);
    }
  }

  const steps = [tx("Your business", "مشروعك"), tx("Branches", "الفروع"), tx("Start", "البداية")];
  if (!waiting) return <div className="grain grid min-h-dvh place-items-center bg-paper"><Spinner /></div>;
  const top = (
    <div className="flex flex-wrap items-center justify-between gap-x-6 gap-y-3">
      <Logo locale={locale} />
      <p className="text-[13px] text-ink-2">
        {tx("Signed in as", "إنت داخل بحساب")} <b dir="ltr" className="break-all">{email}</b>.{" "}
        <button type="button" onClick={signOut} className="font-medium text-terra underline-offset-4 hover:underline">{tx("Not you? Sign out", "مش إنت؟ سجّل خروج")}</button>
      </p>
    </div>
  );
  if (waiting === "unreachable" || waiting.length > 0) return (
    <div className="grain min-h-dvh bg-paper px-5 py-8">
      <div className="mx-auto max-w-2xl">
        {top}
        <Card className="mt-10 p-7">
          {waiting === "unreachable" ? (
            <>
              <p className="text-ink-2">{tx("We couldn't load your account. Check your connection and try again.", "ما قدرنا نفتح حسابك. تأكد من الإنترنت وجرّب مرة ثانية.")}</p>
              <Button className="mt-6" onClick={() => window.location.reload()}>{tx("Try again", "جرّب مرة ثانية")}</Button>
            </>
          ) : (
            <>
              <h1 className="font-serif text-[28px] text-ink">{waiting.length > 1 ? tx("You have invitations", "عندك دعوات") : tx("You have an invitation", "عندك دعوة")}</h1>
              <p className="mt-1 text-ink-2">{waiting.length > 1 ? tx("Open the one you want and accept to join the team.", "افتح الدعوة اللي بدك ياها واقبلها عشان تنضم للفريق.") : tx("Open it and accept to join the team.", "افتحها واقبلها عشان تنضم للفريق.")}</p>
              <ul className="mt-6 grid gap-3">
                {waiting.map((i, n) => (
                  <li key={i.token ?? n} className="flex flex-wrap items-center justify-between gap-3 rounded-xl border border-line p-4">
                    <div className="min-w-0">
                      <p className="break-words font-medium text-ink">{tx(i.name, i.name_ar || i.name)}</p>
                      <p className="text-[13px] text-ink-2">{tx("As", "كـ")} {roleLabel(i.role)}</p>
                    </div>
                    {i.token && <Button href={`/${locale}/invite/${i.token}`}>{tx("See the invitation", "شوف الدعوة")}</Button>}
                  </li>
                ))}
              </ul>
              {waiting.some((i) => !i.token) && (linkSent
                ? <p className="mt-6 rounded-lg bg-olive-soft px-4 py-3 text-sm text-olive">{tx(`We sent a link to ${email}. Open it to see the invitation.`, `بعتنا رابط على ${email}. افتحه عشان تشوف الدعوة.`)}</p>
                : (
                  <div className="mt-6">
                    <p className="text-sm text-ink-2">{tx("To be sure it's you, open it from your email.", "عشان نتأكد إنه إنت، افتحها من إيميلك.")}</p>
                    <Button className="mt-3" loading={loading} onClick={emailLink}>{tx("Email me the link", "ابعتلي الرابط")}</Button>
                  </div>
                ))}
              <button type="button" onClick={() => setWaiting([])} className="mt-6 text-sm text-ink-2 underline-offset-4 hover:text-terra hover:underline">{tx("No, I want to open my own business", "لا، بدي أفتح مشروعي الخاص")}</button>
            </>
          )}
        </Card>
      </div>
    </div>
  );
  if (choose) return (
    <div className="grain min-h-dvh bg-paper px-5 py-8">
      <div className="mx-auto max-w-2xl">
        {top}
        <Card className="mt-10 p-7">
          <h1 className="font-serif text-[28px] text-ink">{tx("Choose your password", "اختار كلمة المرور")}</h1>
          <p className="mt-1 text-ink-2">{tx("Your email is confirmed. One step before we set up your business.", "إيميلك تأكد. ضايل خطوة وحدة قبل ما نجهّز مشروعك.")}</p>
          <form onSubmit={savePassword} className="mt-6 grid gap-4 sm:max-w-sm">
            <Field label={tx("Password", "كلمة المرور")} hint={tx("At least 8 characters. You'll use it to sign in next time.", "8 أحرف على الأقل. رح تدخل فيها المرة الجاي.")}>
              <Input type="password" dir="ltr" value={password} onChange={(e) => setPassword(e.target.value)} required autoComplete="new-password" />
            </Field>
            <Button type="submit" loading={loading}>{tx("Continue", "متابعة")}</Button>
          </form>
        </Card>
      </div>
    </div>
  );
  return (
    <div className="grain min-h-dvh bg-paper px-5 py-8">
      <div className="mx-auto max-w-2xl">
        {top}
        <div className="mt-10 flex items-center gap-3 text-[13px]">
          {steps.map((s, i) => (
            <div key={s} className="flex items-center gap-3">
              <span className={clsx("grid size-7 place-items-center rounded-full border text-[12px]", i < step ? "border-olive bg-olive text-paper" : i === step ? "border-ink bg-ink text-paper" : "border-line text-ink-3")}>
                {i < step ? <Check size={14} /> : i + 1}
              </span>
              <span className={i === step ? "text-ink" : "text-ink-3"}>{s}</span>
              {i < steps.length - 1 && <span className="h-px w-8 bg-line" />}
            </div>
          ))}
        </div>

        <Card className="mt-8 p-7">
          {step === 0 && (
            <div className="space-y-5">
              <div>
                <h1 className="font-serif text-[28px] text-ink">{tx("Tell us about your business", "احكيلنا عن مشروعك")}</h1>
                <p className="mt-1 text-ink-2">{tx("Idrak tunes its cleaning rules and insights to your type of shop.", "إدراك بيظبط قواعد التنظيف والتحليلات حسب نوع محلّك.")}</p>
              </div>
              <div className="grid gap-4 sm:grid-cols-2">
                <Field label={tx("Business name (English)", "اسم المشروع (إنجليزي)")}><Input value={name} onChange={(e) => setName(e.target.value)} placeholder="Al-Salam Market" dir="ltr" /></Field>
                <Field label={tx("Business name (Arabic)", "اسم المشروع (عربي)")}><Input value={nameAr} onChange={(e) => setNameAr(e.target.value)} placeholder="سوق السلام" dir="rtl" /></Field>
                <Field label={tx("Type", "النوع")}>
                  <Select value={industry} onChange={(e) => setIndustry(e.target.value)} className="w-full">{INDUSTRIES.map((i) => <option key={i.v} value={i.v}>{tx(i.en, i.ar)}</option>)}</Select>
                </Field>
                <Field label={tx("City", "المدينة")}>
                  <Select value={city} onChange={(e) => setCity(e.target.value)} className="w-full">{CITIES.map((c) => <option key={c} value={c}>{tx(c, CITIES_AR[c])}</option>)}</Select>
                </Field>
                <Field label={tx("Tax number (optional)", "الرقم الضريبي (اختياري)")} hint={tx("Needed for the e-invoice readiness check", "بنحتاجه لفحص جاهزية الفوترة الإلكترونية")}>
                  <Input value={tax} onChange={(e) => setTax(e.target.value)} dir="ltr" />
                </Field>
              </div>
              <div className="flex justify-end"><Button disabled={!name && !nameAr} onClick={() => setStep(1)}>{tx("Continue", "متابعة")}</Button></div>
            </div>
          )}
          {step === 1 && (
            <div className="space-y-5">
              <div>
                <h1 className="font-serif text-[28px] text-ink">{tx("Your branches", "فروعك")}</h1>
                <p className="mt-1 text-ink-2">{tx("Add each location. You can change this later in settings.", "أضف كل فرع. بتقدر تعدّل لاحقاً من الإعدادات.")}</p>
              </div>
              {branches.map((b, i) => (
                <div key={i} className="grid items-end gap-3 sm:grid-cols-[1fr_1fr_1fr_auto]">
                  <Field label={tx("Name (EN)", "الاسم (EN)")}><Input value={b.name} dir="ltr" placeholder="Khalda" onChange={(e) => setBranches(branches.map((x, j) => (j === i ? { ...x, name: e.target.value } : x)))} /></Field>
                  <Field label={tx("Name (AR)", "الاسم (ع)")}><Input value={b.name_ar} placeholder="خلدا" onChange={(e) => setBranches(branches.map((x, j) => (j === i ? { ...x, name_ar: e.target.value } : x)))} /></Field>
                  <Field label={tx("Area / street", "المنطقة / الشارع")}><Input value={b.area} onChange={(e) => setBranches(branches.map((x, j) => (j === i ? { ...x, area: e.target.value } : x)))} /></Field>
                  <button onClick={() => setBranches(branches.filter((_, j) => j !== i))} disabled={branches.length === 1} className="mb-2 text-ink-3 hover:text-danger disabled:opacity-30"><Trash2 size={16} /></button>
                </div>
              ))}
              <button onClick={() => setBranches([...branches, { name: "", name_ar: "", area: "" }])} className="inline-flex items-center gap-1.5 text-sm text-terra"><Plus size={15} />{tx("Add another branch", "أضف فرع ثاني")}</button>
              <div className="flex justify-between"><Button variant="ghost" onClick={() => setStep(0)}>{tx("Back", "رجوع")}</Button><Button onClick={() => setStep(2)}>{tx("Continue", "متابعة")}</Button></div>
            </div>
          )}
          {step === 2 && (
            <div className="space-y-5">
              <div>
                <h1 className="font-serif text-[28px] text-ink">{tx("How do you want to start?", "كيف حابب تبدأ؟")}</h1>
                <p className="mt-1 text-ink-2">{tx("Most owners start by uploading one POS export.", "أغلب أصحاب المحلات بيبدأوا برفع ملف واحد من نظام الكاشير.")}</p>
              </div>
              <div className="grid gap-3 sm:grid-cols-2">
                <button disabled={loading} onClick={() => create("upload")} className="rounded-xl border border-ink bg-ink p-5 text-start text-paper hover:bg-ink-2">
                  <p className="font-serif text-lg">{tx("Upload my data", "ارفع بياناتي")}</p>
                  <p className="mt-1 text-[13px] text-paper/70">{tx("Excel or CSV from your POS, or a supplier list.", "ملف إكسل أو CSV من الكاشير، أو قائمة مورد.")}</p>
                </button>
                <button disabled={loading} onClick={() => create("app")} className="rounded-xl border border-line p-5 text-start hover:bg-sand">
                  <p className="font-serif text-lg text-ink">{tx("Open my empty workspace", "افتح مساحة شغلي فاضية")}</p>
                  <p className="mt-1 text-[13px] text-ink-3">{tx("Invite your team first, upload later.", "ادعِ فريقك أول وارفع لاحقاً.")}</p>
                </button>
              </div>
              <div className="rounded-xl border border-dashed border-sand-2 p-4 text-sm text-ink-2">
                {tx("Just want to look around?", "بس حابب تتفرج؟")}{" "}
                <button disabled={loading} onClick={demo} className="font-medium text-terra underline-offset-4 hover:underline">{tx("Explore the demo mini-market (Al-Nashama Market, Amman)", "استكشف الميني ماركت التجريبي (أسواق النشامى، عمّان)")}</button>
              </div>
              <div className="flex justify-start"><Button variant="ghost" onClick={() => setStep(1)}>{tx("Back", "رجوع")}</Button></div>
            </div>
          )}
        </Card>
      </div>
    </div>
  );
}
