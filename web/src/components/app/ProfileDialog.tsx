"use client";
import { useRef, useState } from "react";
import Link from "next/link";
import clsx from "clsx";
import { Camera, Check, Crown, Loader2, LogOut, Plus, Trash2 } from "lucide-react";
import { useLocale, useTx } from "@/i18n";
import { api } from "@/lib/api";
import { squarePhoto } from "@/lib/photo";
import { useRouter } from "@/lib/router";
import { Modal } from "@/components/ui/Modal";
import { toast } from "@/components/ui/toast";
import { useRoleLabel } from "@/components/workspace/common";
import Avatar from "./Avatar";
import { useSession, type Org } from "./session";

export default function ProfileDialog({ open, onOpenChange }: { open: boolean; onOpenChange: (o: boolean) => void }) {
  const tx = useTx();
  const locale = useLocale();
  const router = useRouter();
  const { me, org, switchOrg, signOut, refresh } = useSession();
  const roleLabel = useRoleLabel();
  const fileRef = useRef<HTMLInputElement>(null);
  const [busy, setBusy] = useState(false);
  if (!me || !org) return null;
  const orgName = (o: Org) => (locale === "ar" ? o.name_ar || o.name : o.name);

  const save = async (work: () => Promise<unknown>) => {
    setBusy(true);
    try { await work(); await refresh(); }
    catch (e) {
      const m = (e as Error).message;
      toast(tx("Couldn't save the photo", "ما قدرنا نحفظ الصورة"),
        m === "network" ? tx("Can't reach the Idrak server.", "ما قدرنا نوصل لسيرفر إدراك.") : m === "not-an-image" ? tx("Choose a JPG, PNG or WebP picture.", "اختار صورة JPG أو PNG أو WebP.") : m, "error");
    } finally { setBusy(false); }
  };
  const upload = (file: File | undefined) => file && save(async () => {
    const body = new FormData();
    body.append("file", await squarePhoto(file), "photo.jpg");
    await api("/me/avatar", { method: "POST", body });
  });

  return (
    <Modal open={open} onOpenChange={onOpenChange} title={tx("My account", "حسابي")}>
      <div className="flex flex-col items-center text-center">
        <button type="button" onClick={() => fileRef.current?.click()} disabled={busy} data-basira="profile-photo"
          aria-label={tx("Change photo", "غيّر الصورة")} title={tx("Change photo", "غيّر الصورة")}
          className="group relative rounded-full outline-offset-4">
          <Avatar size={92} />
          <span className="absolute bottom-0 end-0 grid size-8 place-items-center rounded-full border-2 border-paper bg-ink text-paper transition group-hover:bg-terra">
            {busy ? <Loader2 size={14} className="animate-spin" /> : <Camera size={14} />}
          </span>
        </button>
        <input ref={fileRef} type="file" accept="image/jpeg,image/png,image/webp" className="hidden"
          onChange={(e) => { void upload(e.target.files?.[0]); e.target.value = ""; }} />
        <p className="mt-3 font-serif text-[20px] leading-tight text-ink">{me.full_name || me.email}</p>
        {me.full_name && <p className="mt-0.5 text-[13px] text-ink-3" dir="ltr">{me.email}</p>}
        <span className="mt-2 rounded-full bg-terra-soft px-3 py-0.5 text-[12.5px] font-medium text-terra-2">{roleLabel(org.role)}</span>
        {me.avatar_url && (
          <button type="button" disabled={busy} onClick={() => void save(() => api("/me/avatar", { method: "DELETE" }))}
            className="mt-2 inline-flex items-center gap-1 text-[12.5px] text-ink-3 hover:text-danger">
            <Trash2 size={12} />{tx("Remove photo", "احذف الصورة")}
          </button>
        )}
      </div>

      <p className="mb-1.5 mt-6 text-[12.5px] text-ink-3">{tx("My businesses", "مشاريعي")}</p>
      <ul className="overflow-hidden rounded-2xl border border-line bg-[#FFFCF7]" data-basira="my-businesses">
        {me.orgs.map((o) => {
          const current = o.id === org.id;
          return (
            <li key={o.id} className="border-b border-line/70 last:border-0">
              <button type="button" aria-current={current || undefined}
                onClick={() => { if (!current) switchOrg(o.id); onOpenChange(false); }}
                className={clsx("flex w-full items-center gap-3 px-3.5 py-2.5 text-start transition", current ? "bg-sand/60" : "hover:bg-sand/50")}>
                <span className="grid size-9 shrink-0 place-items-center rounded-xl bg-saffron-soft font-serif text-[15px] text-terra-2">{orgName(o).slice(0, 1)}</span>
                <span className="min-w-0 flex-1">
                  <span className="block truncate text-[14px] font-medium text-ink">{orgName(o)}</span>
                  <span className="block text-[12px] text-ink-3">
                    {roleLabel(o.role)} · {o.branches === 1 ? tx("1 branch", "فرع واحد") : <><span className="num">{o.branches}</span> {tx("branches", "فروع")}</>}
                  </span>
                </span>
                {current && <Check size={17} className="shrink-0 text-olive" />}
              </button>
            </li>
          );
        })}
        <li>
          <button type="button" onClick={() => { onOpenChange(false); router.push(`/${locale}/onboarding?new=1`); }}
            className="flex w-full items-center gap-3 px-3.5 py-2.5 text-start text-[14px] text-terra hover:bg-sand/50">
            <span className="grid size-9 shrink-0 place-items-center rounded-xl border border-dashed border-terra/50"><Plus size={16} /></span>
            {tx("Add a business", "أضف مشروع")}
          </button>
        </li>
      </ul>

      <div className="mt-4 space-y-1">
        {me.is_super_admin && (
          <Link href={`/${locale}/admin`} className="flex items-center gap-3 rounded-xl px-3.5 py-2.5 text-[14px] text-plum hover:bg-sand">
            <Crown size={17} />{tx("Founder console", "لوحة المؤسس")}
          </Link>
        )}
        <button type="button" onClick={signOut} className="flex w-full items-center gap-3 rounded-xl px-3.5 py-2.5 text-start text-[14px] text-danger hover:bg-danger/5">
          <LogOut size={17} className="rtl:-scale-x-100" />{tx("Sign out", "تسجيل الخروج")}
        </button>
      </div>
    </Modal>
  );
}
