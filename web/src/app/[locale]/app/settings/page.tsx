"use client";
import { useEffect, useState } from "react";
import { usePathname } from "next/navigation";
import { useRouter } from "@/lib/router";
import { Combine, MapPin, Pencil, Plus, Trash2 } from "lucide-react";
import { useLocale, useTx } from "@/i18n";
import { api } from "@/lib/api";
import { useApiMutation, useApiQuery } from "@/lib/useApi";
import { date } from "@/lib/format";
import { ErrorBox, PageHeader, Section, useName } from "@/components/app/kit";
import { useSession } from "@/components/app/session";
import { Button, Field, Input, Select, Skeleton, Tabs } from "@/components/ui";
import { Modal } from "@/components/ui/Modal";
import { toast } from "@/components/ui/toast";
import SettingsNav from "@/components/workspace/SettingsNav";
import { OwnerNote } from "@/components/workspace/common";
import { CITIES, INDUSTRIES, type OrgFull } from "@/components/workspace/org";

type Form = { name: string; name_ar: string; industry: string; city: string; locale: string };
const toForm = (o: OrgFull): Form => ({
  name: o.name || "", name_ar: o.name_ar || "", industry: o.industry || "minimarket", city: o.city || "",
  locale: o.locale || "ar",
});

export default function SettingsPage() {
  const tx = useTx();
  const { can } = useSession();
  if (can("accountant")) return <BusinessSettings />;
  return (
    <div>
      <PageHeader title={tx("Settings", "الإعدادات")} />
      <div className="max-w-md"><LanguageCard /></div>
    </div>
  );
}

function BusinessSettings() {
  const tx = useTx();
  const { data: org, error, refetch } = useApiQuery<OrgFull>("/org");
  const { can } = useSession();
  const owner = can("owner") && !org?.is_demo;

  return (
    <div>
      <PageHeader title={tx("Settings", "الإعدادات")} />
      <SettingsNav />
      {error ? <ErrorBox error={error} retry={refetch} /> : !org ? (
        <div className="grid gap-5 lg:grid-cols-5 xl:grid-cols-3"><Skeleton className="h-[460px] lg:col-span-3 xl:col-span-2" /><Skeleton className="h-[300px] lg:col-span-2 xl:col-span-1" /></div>
      ) : (
        <div className="grid gap-5 lg:grid-cols-5 xl:grid-cols-3">
          <div className="min-w-0 space-y-5 lg:col-span-3 xl:col-span-2">
            <BusinessForm org={org} owner={owner} />
          </div>
          <div className="min-w-0 space-y-5 lg:col-span-2 xl:col-span-1">
            <LanguageCard />
            <BranchesCard org={org} owner={owner} />
            <DangerCard org={org} owner={owner} />
          </div>
        </div>
      )}
    </div>
  );
}

function BusinessForm({ org, owner }: { org: OrgFull; owner: boolean }) {
  const tx = useTx();
  const { refresh } = useSession();
  const [f, setF] = useState<Form>(() => toForm(org));
  useEffect(() => setF(toForm(org)), [org]);
  const initial = toForm(org);
  const dirty = (Object.keys(f) as (keyof Form)[]).some((k) => f[k] !== initial[k]);
  const up = (k: keyof Form) => (e: React.ChangeEvent<HTMLInputElement | HTMLSelectElement>) => setF((s) => ({ ...s, [k]: e.target.value }));

  const save = useApiMutation("PATCH", "/org", {
    invalidate: ["/org"],
    errorTitle: tx("Couldn't save settings", "ما قدرنا نحفظ الإعدادات"),
    onSuccess: () => { toast(tx("Settings saved", "انحفظت الإعدادات")); refresh(); },
  });
  const submit = (e: React.FormEvent) => {
    e.preventDefault();
    if (!owner || !f.name.trim()) return;
    save.mutate({
      name: f.name.trim(), name_ar: f.name_ar.trim() || null, industry: f.industry, city: f.city || null,
      locale: f.locale,
    });
  };

  return (
    <Section title={tx("Business details", "معلومات المشروع")}>
      <form onSubmit={submit} className="space-y-5">
        {!owner && <OwnerNote>{tx("Only the owner can change business settings. You can see them here.", "بس المالك بيقدر يغيّر إعدادات المشروع. بتقدر تشوفها هون.")}</OwnerNote>}
        <div data-basira="org-name" className="grid gap-4 sm:grid-cols-2">
          <Field label={tx("Business name (English)", "اسم المشروع (إنجليزي)")}><Input value={f.name} onChange={up("name")} disabled={!owner} required dir="ltr" /></Field>
          <Field label={tx("Business name (Arabic)", "اسم المشروع (عربي)")}><Input value={f.name_ar} onChange={up("name_ar")} disabled={!owner} dir="rtl" /></Field>
        </div>
        <div className="grid gap-4 sm:grid-cols-2">
          <Field label={tx("Industry", "نوع النشاط")}>
            <Select value={f.industry} onChange={up("industry")} disabled={!owner} className="w-full">
              {INDUSTRIES.map((i) => <option key={i.v} value={i.v}>{tx(i.en, i.ar)}</option>)}
            </Select>
          </Field>
          <Field label={tx("City", "المدينة")}>
            <Select value={f.city} onChange={up("city")} disabled={!owner} className="w-full">
              <option value="">—</option>
              {f.city && !CITIES.some((c) => c.v === f.city) && <option value={f.city}>{f.city}</option>}
              {CITIES.map((c) => <option key={c.v} value={c.v}>{tx(c.v, c.ar)}</option>)}
            </Select>
          </Field>
        </div>
        <Field label={tx("Language for emails & invitations", "لغة الإيميلات والدعوات")}>
          <Select value={f.locale} onChange={up("locale")} disabled={!owner} className="w-full sm:w-60">
            <option value="ar">العربية</option>
            <option value="en">English</option>
          </Select>
        </Field>
        {owner && (
          <div className="flex items-center gap-2 border-t border-line/70 pt-4">
            <Button type="submit" loading={save.isPending} disabled={!dirty || !f.name.trim()}>{tx("Save changes", "احفظ التغييرات")}</Button>
            {dirty && <Button type="button" variant="ghost" size="sm" onClick={() => setF(initial)}>{tx("Discard", "تجاهل")}</Button>}
          </div>
        )}
      </form>
    </Section>
  );
}

function LanguageCard() {
  const tx = useTx();
  const locale = useLocale();
  const router = useRouter();
  const pathname = usePathname();
  const [busy, setBusy] = useState(false);
  const change = async (l: "ar" | "en") => {
    if (l === locale) return;
    setBusy(true);
    try { await api("/me", { method: "PATCH", json: { locale: l } }); } catch {  }
    document.cookie = `basira_locale=${l};path=/;max-age=31536000`;
    router.push(pathname.replace(/^\/(ar|en)/, `/${l}`));
  };
  return (
    <Section id="language-switch" title={tx("Language", "اللغة")}>
      <Tabs value={locale} onChange={(v) => !busy && change(v)} items={[{ value: "ar", label: "العربية" }, { value: "en", label: "English" }]} />
    </Section>
  );
}

const plain = (s: string | null) => (s || "").trim().replace(/\s+/g, " ").toLowerCase();

function DangerCard({ org, owner }: { org: OrgFull; owner: boolean }) {
  const tx = useTx();
  const name = useName();
  const [asking, setAsking] = useState(false);
  const [typed, setTyped] = useState("");
  const shown = name(org.name, org.name_ar);
  const matches = !!plain(typed) && [plain(org.name), plain(org.name_ar)].includes(plain(typed));
  const { refresh } = useSession();
  const clear = useApiMutation<{ shop_name: string }>("POST", "/data/clear-all", {
    invalidate: ["/org", "/data/uploads", "/ws", "/insights"],
    errorTitle: tx("Couldn't clear the data", "ما قدرنا نمسح الداتا"),
  });
  if (!owner) return null;
  return (
    <Section title={tx("Start over", "ابدأ من جديد")}
      subtitle={tx("Wipes the sales, purchases, suppliers, customers, products, staff and branches brought in by your files, and keeps your account, team and settings. Use it after testing with sample files.",
                  "يمسح المبيعات والمشتريات والموردين والزبائن والأصناف والموظفين والفروع اللي إجت من ملفاتك، وبينحفظ حسابك وفريقك وإعداداتك. استخدمه بعد ما تجرّب بملفات تجريبية.")}>
      <Button variant="danger" size="sm" onClick={() => { setTyped(""); setAsking(true); }}>{tx("Clear all data", "امسح كل الداتا")}</Button>
      <Modal open={asking} onOpenChange={(o) => { if (!clear.isPending) setAsking(o); }} title={tx("Clear all data?", "بدك تمسح كل الداتا؟")}
        footer={
          <div className="flex justify-end gap-2">
            <Button variant="secondary" size="sm" disabled={clear.isPending} onClick={() => setAsking(false)}>{tx("Keep it", "خلّيها")}</Button>
            <Button variant="danger" size="sm" type="submit" form="clear-all-data" loading={clear.isPending} disabled={!matches}>{tx("Delete everything", "احذف كل إشي")}</Button>
          </div>
        }>
        <form id="clear-all-data" className="space-y-4" onSubmit={(e) => {
          e.preventDefault();
          if (!matches || clear.isPending) return;
          clear.mutate({ shop_name: typed }, { onSuccess: () => { setAsking(false); toast(tx("Workspace cleared", "انمسحت الداتا")); refresh(); } });
        }}>
          <p className="text-[14px] leading-relaxed text-ink-2">
            {tx("This deletes ALL your sales, purchases, suppliers, customers, products, staff and branches, your WhatsApp orders and messages, your chats with the assistant, and the names Idrak learned from your files. It cannot be undone. A system that is still connected will keep sending its new sales: disconnect it first if you don't want them.", "هاد بيحذف كل المبيعات والمشتريات والموردين والزبائن والأصناف والموظفين والفروع، وطلبات ورسائل واتساب، ومحادثاتك مع المساعد، والأسماء اللي تعلّمها إدراك من ملفاتك. ما بينتراجع عنه. إذا في نظام لسا مربوط، بيضل يبعث مبيعاته الجديدة: افصله قبل إذا ما بدك ياها.")}
          </p>
          <Field label={tx(`To confirm, type: ${shown}`, `للتأكيد، اكتب: ${shown}`)}>
            <Input value={typed} onChange={(e) => setTyped(e.target.value)} aria-label={tx("Business name", "اسم المحل")} autoComplete="off" autoFocus />
          </Field>
        </form>
      </Modal>
    </Section>
  );
}

function BranchesCard({ org, owner }: { org: OrgFull; owner: boolean }) {
  const tx = useTx();
  const locale = useLocale();
  const name = useName();
  const { refresh } = useSession();
  const [adding, setAdding] = useState(false);
  const [b, setB] = useState({ name: "", name_ar: "", city: org.city || "Amman", area: "" });
  const add = useApiMutation<{ name: string; name_ar: string | null; city: string | null; area: string | null }>("POST", "/org/branches", {
    invalidate: ["/org", "/ws/branches"],
    errorTitle: tx("Couldn't add the branch", "ما قدرنا نضيف الفرع"),
    onSuccess: () => { toast(tx("Branch added", "انضاف الفرع")); setAdding(false); setB({ name: "", name_ar: "", city: org.city || "Amman", area: "" }); refresh(); },
  });
  const [merging, setMerging] = useState<string | null>(null);
  const [mergeInto, setMergeInto] = useState("");
  const [asking, setAsking] = useState<string | null>(null);
  const [editing, setEditing] = useState<{ id: string; name: string; name_ar: string; city: string | null; area: string } | null>(null);
  const rename = useApiMutation<{ name: string; name_ar: string | null; city: string | null; area: string | null }>("PATCH", () => `/org/branches/${editing?.id}`, {
    invalidate: ["/org", "/ws/branches", "/insights/dashboard", "/ws/sales"],
    errorTitle: tx("Couldn't save the branch", "ما قدرنا نحفظ الفرع"),
    onSuccess: () => { toast(tx("Branch saved", "انحفظ الفرع"), tx("The old name is remembered for your next files.", "الاسم القديم انحفظ لملفاتك الجاية.")); setEditing(null); refresh(); },
  });
  const removeBranch = useApiMutation<{ id: string }>("DELETE", (b) => `/org/branches/${b.id}`, {
    invalidate: ["/org", "/ws/branches", "/insights/dashboard"],
    errorTitle: tx("Couldn't delete the branch", "ما قدرنا نحذف الفرع"),
    onSuccess: () => { toast(tx("Branch deleted", "انحذف الفرع")); setAsking(null); refresh(); },
  });
  const merge = useApiMutation<{ into: string }, { moved: { sales: number; employees: number; goals: number } }>(
    "POST", () => `/org/branches/${merging}/merge`, {
      invalidate: ["/org", "/ws/branches", "/insights/dashboard", "/ws/sales"],
      errorTitle: tx("Couldn't merge", "ما قدرنا ندمج"),
      onSuccess: (res) => {
        toast(tx("Branches merged", "اندمجت الفروع"),
          tx(`${res.moved.sales} sales moved. The old name is now remembered for future imports.`,
             `انتقلت ${res.moved.sales} عملية بيع. الاسم القديم انحفظ لملفاتك الجاية.`), "ok");
        setMerging(null); setMergeInto(""); refresh();
      },
    });

  return (
    <Section id="branches-list" title={tx("Branches", "الفروع")}
      action={owner && !adding ? <Button size="sm" variant="secondary" onClick={() => setAdding(true)}><Plus size={14} />{tx("Add", "أضف")}</Button> : undefined}
      bodyClass="p-0">
      <ul className="divide-y divide-line/60">
        {org.branches.map((br) => (
          <li key={br.id} className="px-5 py-3">
            <div className="flex items-start justify-between gap-3">
              <div className="min-w-0">
                <p className="text-[14px] text-ink">{name(br.name, br.name_ar)}</p>
                <p className="mt-0.5 flex items-center gap-1 text-[12px] text-ink-3"><MapPin size={11} />{[br.area, br.city].filter(Boolean).join(tx(", ", "، ")) || "—"}</p>
                {br.opened_at && <p className="mt-0.5 text-[12px] text-ink-3">{tx("Since", "من")} {date(br.opened_at, locale, { month: "short", year: "numeric" })}</p>}
              </div>
              <div className="flex shrink-0 items-center">
                {owner && !merging && !asking && !editing && (
                  <button onClick={() => setEditing({ id: br.id, name: br.name, name_ar: br.name_ar || "", city: br.city, area: br.area || "" })}
                    className="rounded p-1.5 text-ink-3 transition hover:bg-sand hover:text-ink"
                    title={tx("Rename this branch", "غيّر اسم هالفرع")}>
                    <Pencil size={14} />
                  </button>
                )}
                {owner && org.branches.length > 1 && !merging && !asking && !editing && (
                  <>
                    <button onClick={() => { setMerging(br.id); setMergeInto(""); }}
                      className="rounded p-1.5 text-ink-3 transition hover:bg-sand hover:text-ink"
                      title={tx("Merge into another branch", "ادمج مع فرع ثاني")}>
                      <Combine size={14} />
                    </button>
                    <button onClick={() => setAsking(br.id)}
                      className="rounded p-1.5 text-ink-3 transition hover:bg-danger/10 hover:text-danger"
                      title={tx("Delete this branch", "احذف هالفرع")}>
                      <Trash2 size={14} />
                    </button>
                  </>
                )}
              </div>
            </div>
            {editing?.id === br.id && (
              <form className="mt-3 space-y-3 rounded-lg border border-line bg-paper-2/70 p-3"
                onSubmit={(e) => { e.preventDefault(); if (editing.name.trim()) rename.mutate({ name: editing.name.trim(), name_ar: editing.name_ar.trim() || null, city: editing.city, area: editing.area.trim() || null }); }}>
                <Field label={tx("Name (English)", "الاسم (إنجليزي)")}><Input value={editing.name} onChange={(e) => setEditing({ ...editing, name: e.target.value })} required dir="auto" /></Field>
                <Field label={tx("Name (Arabic)", "الاسم (عربي)")}><Input value={editing.name_ar} onChange={(e) => setEditing({ ...editing, name_ar: e.target.value })} dir="rtl" /></Field>
                <Field label={tx("Area / street", "المنطقة / الشارع")}><Input value={editing.area} onChange={(e) => setEditing({ ...editing, area: e.target.value })} /></Field>
                <div className="flex gap-2">
                  <Button type="submit" size="sm" loading={rename.isPending} disabled={!editing.name.trim()}>{tx("Save", "احفظ")}</Button>
                  <Button type="button" size="sm" variant="ghost" onClick={() => setEditing(null)}>{tx("Cancel", "إلغاء")}</Button>
                </div>
              </form>
            )}
            {asking === br.id && (
              <div role="alertdialog" aria-label={tx("Delete this branch", "احذف هالفرع")} className="mt-3 rounded-lg border border-danger/25 bg-paper-2/70 p-3">
                <p className="text-[12.5px] text-ink-2">
                  {tx(`Delete "${name(br.name, br.name_ar)}"? This can't be undone. A branch with sales, staff, stock or a linked store is never deleted; merge it instead.`,
                      `نحذف «${name(br.name, br.name_ar)}»؟ ما بينرجع. الفرع اللي عليه مبيعات أو موظفين أو مخزون أو محل مربوط ما بينحذف؛ ادمجه بداله.`)}
                </p>
                <div className="mt-2 flex flex-wrap items-center gap-2">
                  <Button size="sm" variant="danger" loading={removeBranch.isPending} onClick={() => removeBranch.mutate({ id: br.id })}>{tx("Delete branch", "احذف الفرع")}</Button>
                  <Button size="sm" variant="ghost" onClick={() => setAsking(null)}>{tx("Cancel", "إلغاء")}</Button>
                </div>
              </div>
            )}
            {merging === br.id && (
              <div className="mt-3 rounded-lg border border-line bg-paper-2/70 p-3">
                <p className="text-[12.5px] text-ink-2">
                  {tx(`Move everything in "${name(br.name, br.name_ar)}" into another branch, then delete it. Use this when the same branch appears twice — once in Arabic, once in English.`,
                      `انقل كل شي بـ«${name(br.name, br.name_ar)}» لفرع ثاني، وبعدها ينحذف. استخدمها لما نفس الفرع يطلع مرتين — مرة عربي ومرة إنجليزي.`)}
                </p>
                <div className="mt-2 flex flex-wrap items-center gap-2">
                  <Select value={mergeInto} onChange={(e) => setMergeInto(e.target.value)} className="h-9 min-w-[180px]">
                    <option value="">{tx("Choose the branch to keep…", "اختار الفرع اللي بضل…")}</option>
                    {org.branches.filter((x) => x.id !== br.id).map((x) => (
                      <option key={x.id} value={x.id}>{name(x.name, x.name_ar)}</option>
                    ))}
                  </Select>
                  <Button size="sm" variant="danger" disabled={!mergeInto} loading={merge.isPending}
                    onClick={() => merge.mutate({ into: mergeInto })}>
                    {tx("Merge & delete", "ادمج واحذف")}
                  </Button>
                  <Button size="sm" variant="ghost" onClick={() => { setMerging(null); setMergeInto(""); }}>
                    {tx("Cancel", "إلغاء")}
                  </Button>
                </div>
              </div>
            )}
          </li>
        ))}
        {!org.branches.length && <li className="px-5 py-6 text-center text-[13px] text-ink-3">{tx("No branches yet.", "لسا ما في فروع.")}</li>}
      </ul>
      {adding && (
        <form className="space-y-3 border-t border-line bg-paper-2/60 px-5 py-4"
          onSubmit={(e) => { e.preventDefault(); if (b.name.trim()) add.mutate({ name: b.name.trim(), name_ar: b.name_ar.trim() || null, city: b.city || null, area: b.area.trim() || null }); }}>
          <Field label={tx("Name (English)", "الاسم (إنجليزي)")}><Input value={b.name} onChange={(e) => setB({ ...b, name: e.target.value })} required dir="ltr" placeholder="Abdoun" /></Field>
          <Field label={tx("Name (Arabic)", "الاسم (عربي)")}><Input value={b.name_ar} onChange={(e) => setB({ ...b, name_ar: e.target.value })} dir="rtl" placeholder="عبدون" /></Field>
          <div className="grid grid-cols-2 gap-3">
            <Field label={tx("City", "المدينة")}>
              <Select value={b.city} onChange={(e) => setB({ ...b, city: e.target.value })} className="w-full">
                {CITIES.map((c) => <option key={c.v} value={c.v}>{tx(c.v, c.ar)}</option>)}
              </Select>
            </Field>
            <Field label={tx("Area / street", "المنطقة / الشارع")}><Input value={b.area} onChange={(e) => setB({ ...b, area: e.target.value })} /></Field>
          </div>
          <div className="flex gap-2">
            <Button type="submit" size="sm" loading={add.isPending} disabled={!b.name.trim()}>{tx("Add branch", "أضف الفرع")}</Button>
            <Button type="button" size="sm" variant="ghost" onClick={() => setAdding(false)}>{tx("Cancel", "إلغاء")}</Button>
          </div>
        </form>
      )}
      {!owner && <div className="border-t border-line/60 px-5 py-3"><OwnerNote>{tx("Only the owner can add branches.", "بس المالك بيقدر يضيف فروع.")}</OwnerNote></div>}
    </Section>
  );
}
