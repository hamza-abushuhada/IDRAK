"use client";
import { useCallback, useEffect, useRef, useState } from "react";
import Link from "next/link";
import { usePathname, useSearchParams } from "next/navigation";
import { useRouter } from "@/lib/router";
import clsx from "clsx";
import * as Dialog from "@radix-ui/react-dialog";
import { ArrowLeft, ArrowRight, Search, X } from "lucide-react";
import { useLocale, useTx } from "@/i18n";
import { Card, Skeleton } from "@/components/ui";
import { useSession, type Role } from "@/components/app/session";

export function useHref() {
  const locale = useLocale();
  return useCallback((p: string) => `/${locale}${p}`, [locale]);
}

export function useDebounced<T>(value: T, ms = 300) {
  const [v, setV] = useState(value);
  useEffect(() => {
    const t = setTimeout(() => setV(value), ms);
    return () => clearTimeout(t);
  }, [value, ms]);
  return v;
}

export function useQueryParams() {
  const sp = useSearchParams();
  const router = useRouter();
  const pathname = usePathname();
  const get = useCallback((k: string) => sp.get(k) ?? "", [sp]);
  const set = useCallback(
    (patch: Record<string, string | null | undefined>) => {
      const n = new URLSearchParams(sp.toString());
      for (const [k, v] of Object.entries(patch)) {
        if (v === null || v === undefined || v === "") n.delete(k);
        else n.set(k, v);
      }
      const qs = n.toString();
      router.replace(qs ? `${pathname}?${qs}` : pathname, { scroll: false });
    },
    [sp, router, pathname],
  );
  return { get, set };
}

export function SearchBox({ value, onChange, placeholder, id, className, autoFocus }: { value: string; onChange: (v: string) => void; placeholder: string; id?: string; className?: string; autoFocus?: boolean }) {
  const tx = useTx();
  const input = useRef<HTMLInputElement>(null);
  return (
    <div data-basira={id} role="search"
      className={clsx("group flex h-[52px] w-full items-center gap-3 rounded-2xl border border-line bg-[#FFFCF7] ps-2 pe-2 shadow-[0_1px_2px_rgba(43,33,27,.04)] transition-[border-color,box-shadow] duration-200 hover:border-sand-2 focus-within:border-terra/50 focus-within:shadow-[0_0_0_4px_rgba(194,89,58,.12)]", className)}>
      <span className="grid size-9 shrink-0 place-items-center rounded-xl bg-sand/70 text-ink-3 transition-colors duration-200 group-focus-within:bg-terra-soft group-focus-within:text-terra-2">
        <Search size={17} aria-hidden />
      </span>
      <input ref={input} type="search" autoFocus={autoFocus} value={value} onChange={(e) => onChange(e.target.value)} placeholder={placeholder} aria-label={placeholder}
        onKeyDown={(e) => { if (e.key === "Escape" && value) { e.preventDefault(); onChange(""); } }}
        className="h-full min-w-0 flex-1 bg-transparent text-[15px] text-ink outline-none placeholder:text-ink-3 [&::-webkit-search-cancel-button]:hidden" />
      {value && (
        <button type="button" onClick={() => { onChange(""); input.current?.focus(); }} aria-label={tx("Clear search", "امسح البحث")}
          className="idrak-pop grid size-9 shrink-0 place-items-center rounded-xl text-ink-3 outline-none hover:bg-sand hover:text-ink focus-visible:bg-sand">
          <X size={16} />
        </button>
      )}
    </div>
  );
}

export function Drawer({ open, onOpenChange, title, subtitle, children, footer }: {
  open: boolean; onOpenChange: (o: boolean) => void; title: React.ReactNode; subtitle?: React.ReactNode; children: React.ReactNode; footer?: React.ReactNode;
}) {
  const tx = useTx();
  return (
    <Dialog.Root open={open} onOpenChange={onOpenChange}>
      <Dialog.Portal>
        <Dialog.Overlay className="fixed inset-0 z-50 bg-ink/25" />
        <Dialog.Content
          className="fixed inset-y-0 end-0 z-50 flex w-full max-w-[520px] flex-col border-s border-line bg-paper shadow-[var(--shadow-lift)] outline-none"
          aria-describedby={undefined}
        >
          <div className="flex items-start justify-between gap-3 border-b border-line px-6 py-4">
            <div className="min-w-0">
              <Dialog.Title className="font-serif text-[20px] leading-tight text-ink">{title}</Dialog.Title>
              {subtitle && <div className="mt-1 text-[13px] text-ink-3">{subtitle}</div>}
            </div>
            <Dialog.Close className="rounded-full p-1.5 text-ink-3 hover:bg-sand hover:text-ink" aria-label={tx("Close", "إغلاق")}>
              <X size={18} />
            </Dialog.Close>
          </div>
          <div className="flex-1 overflow-y-auto px-6 py-5">{children}</div>
          {footer && <div className="border-t border-line px-6 py-3">{footer}</div>}
        </Dialog.Content>
      </Dialog.Portal>
    </Dialog.Root>
  );
}

export function BackLink({ href, children }: { href: string; children: React.ReactNode }) {
  const tx = useTx();
  const Icon = tx.isAr ? ArrowRight : ArrowLeft;
  return (
    <Link href={href} className="mb-3 inline-flex items-center gap-1.5 text-[13px] text-ink-3 hover:text-terra">
      <Icon size={14} />{children}
    </Link>
  );
}

export function DetailSkeleton() {
  return (
    <div>
      <Skeleton className="h-3 w-24" />
      <Skeleton className="mt-3 h-8 w-72" />
      <div className="mt-6 grid gap-3 sm:grid-cols-2 lg:grid-cols-4">
        {Array.from({ length: 4 }).map((_, i) => <Card key={i} className="px-5 py-4"><Skeleton className="h-3 w-20" /><Skeleton className="mt-3 h-7 w-28" /></Card>)}
      </div>
      <Card className="mt-6 p-5"><Skeleton className="h-56 w-full" /></Card>
    </div>
  );
}

export function KV({ k, v, className }: { k: React.ReactNode; v: React.ReactNode; className?: string }) {
  return (
    <div className={clsx("flex items-baseline justify-between gap-4 border-b border-line/60 py-2 text-[13.5px] last:border-0", className)}>
      <span className="text-ink-3">{k}</span>
      <span className="text-end text-ink">{v}</span>
    </div>
  );
}

export const ROLES: { v: Role; en: string; ar: string; descEn: string; descAr: string }[] = [
  { v: "owner", en: "Owner", ar: "المالك", descEn: "Everything, including billing, business settings and the team.", descAr: "كل إشي، ومعه الاشتراك وإعدادات المشروع والفريق." },
  { v: "manager", en: "Manager", ar: "مدير", descEn: "Upload & clean data, edit prices and stock, send supplier orders, see the audit log.", descAr: "يرفع وينظّف البيانات، يعدّل الأسعار والمخزون، يبعث طلبيات للموردين، ويشوف سجل النشاط." },
  { v: "accountant", en: "Accountant", ar: "محاسب", descEn: "Read everything plus finance and e-invoice readiness.", descAr: "يشوف كل إشي ومعه المالية وجاهزية الفوترة." },
  { v: "cashier", en: "Cashier", ar: "كاشير", descEn: "Dashboard, sales, products & stock, and customers. Read only, without costs or profit.", descAr: "لوحة التحكم والمبيعات والأصناف والمخزون والزبائن. قراءة بس، وبلا تكاليف ولا أرباح." },
];

export function useRoleLabel() {
  const tx = useTx();
  return useCallback((r: string | null | undefined) => {
    const x = ROLES.find((i) => i.v === r);
    return x ? tx(x.en, x.ar) : r || "—";
  }, [tx]);
}

export const PAYMENTS = [
  { v: "cash", en: "Cash", ar: "كاش" },
  { v: "card", en: "Card", ar: "بطاقة" },
  { v: "cliq", en: "CliQ", ar: "كليك" },
  { v: "wallet", en: "Wallet", ar: "محفظة" },
  { v: "online", en: "Online", ar: "أونلاين" },
  { v: "other", en: "Not recorded", ar: "غير مسجّلة" },
  { v: "mixed", en: "Split payment", ar: "أكثر من طريقة" },
  { v: "check", en: "Cheque", ar: "شيك" },
  { v: "unspecified", en: "Not stated", ar: "غير محدّدة" },
];
export const SALE_STATUSES = [
  { v: "completed", en: "Completed", ar: "مكتملة", tone: "olive" as const },
  { v: "void", en: "Voided", ar: "ملغاة", tone: "danger" as const },
  { v: "returned", en: "Returned", ar: "مرتجعة", tone: "saffron" as const },
];

export const SEGMENT_TONE: Record<string, "olive" | "terra" | "saffron" | "danger" | "sky" | "neutral"> = {
  champions: "olive", loyal: "sky", regular: "neutral", new: "saffron", at_risk: "terra", lost: "danger",
};

export function RoleNote({ children }: { children: React.ReactNode }) {
  return <p className="rounded-lg border border-dashed border-sand-2 bg-paper-2 px-3 py-2 text-[12.5px] text-ink-2">{children}</p>;
}

/** Why an owner-only form is closed: the reason given, or that this is the demo business. */
export function OwnerNote({ children }: { children: React.ReactNode }) {
  const tx = useTx();
  const { org } = useSession();
  return <RoleNote>{org?.is_demo ? tx("This is the demo business. Its team and settings can't be changed.", "هاد المشروع التجريبي. ما بتقدر تغيّر فريقه أو إعداداته.") : children}</RoleNote>;
}

export function useScrollToHighlighted(tableId: string, active: unknown, ready: boolean) {
  useEffect(() => {
    if (!active || !ready) return;
    const t = setTimeout(() => {
      const row = document.querySelector<HTMLElement>(`[data-basira="${tableId}"] tr[class*="saffron-soft"]`);
      row?.scrollIntoView({ behavior: "smooth", block: "center" });
    }, 150);
    return () => clearTimeout(t);
  }, [tableId, active, ready]);
}
