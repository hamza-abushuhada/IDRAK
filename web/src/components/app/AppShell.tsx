"use client";
import Link from "next/link";
import { usePathname } from "next/navigation";
import { useRouter } from "@/lib/router";
import { useEffect, useState } from "react";
import clsx from "clsx";
import { Bell, ChevronsUpDown, Database, FileText, Gauge, Lightbulb, Loader2, Menu, PackageSearch, Receipt, Settings, Sparkles, Users, X, ShoppingBasket, Truck } from "lucide-react";
import { useLocale, useTx } from "@/i18n";
import { Logo } from "@/components/Logo";
import { useQueryClient } from "@tanstack/react-query";
import { api, API_URL } from "@/lib/api";
import Avatar from "./Avatar";
import FolderWatch from "./FolderWatch";
import ProfileDialog from "./ProfileDialog";
import { useNotifications } from "./notifications";
import { useSession } from "./session";

type Item = { href: string; en: string; ar: string; icon: React.ComponentType<{ size?: number; className?: string }>; group: 1 | 2 | 3; min?: "cashier" | "accountant" | "manager" | "owner"; also?: string };
const NAV: Item[] = [
  { href: "/app", en: "Idrak Assistant", ar: "مساعد إدراك", icon: Sparkles, group: 1, also: "/app/assistant" },
  { href: "/app/dashboard", en: "Dashboard", ar: "لوحة التحكم", icon: Gauge, group: 1 },
  { href: "/app/sales", en: "Sales", ar: "المبيعات", icon: Receipt, group: 1 },
  { href: "/app/products", en: "Products", ar: "الأصناف", icon: PackageSearch, group: 1 },
  { href: "/app/reorder", en: "Reorder", ar: "الطلبيات", icon: ShoppingBasket, group: 1, min: "accountant" },
  { href: "/app/suppliers", en: "Suppliers", ar: "الموردين", icon: Truck, group: 1, min: "accountant" },
  { href: "/app/customers", en: "Customers", ar: "الزبائن", icon: Users, group: 1 },
  { href: "/app/insights", en: "Insights", ar: "التحليلات", icon: Lightbulb, group: 2, min: "accountant" },
  { href: "/app/reports", en: "Reports", ar: "التقارير", icon: FileText, group: 2, min: "accountant" },
  { href: "/app/data", en: "Data", ar: "البيانات", icon: Database, group: 2, min: "manager", also: "/app/integrations" },
  { href: "/app/notifications", en: "Notifications", ar: "الإشعارات", icon: Bell, group: 3 },
  { href: "/app/settings", en: "Settings", ar: "الإعدادات", icon: Settings, group: 3 },
];

const RANK = { cashier: 1, accountant: 2, manager: 3, owner: 4 };

export default function AppShell({ children }: { children: React.ReactNode }) {
  const locale = useLocale();
  const tx = useTx();
  const pathname = usePathname();
  const router = useRouter();
  const { me, org, role, signOut, loading, unreachable, retry } = useSession();
  const [mobileNav, setMobileNav] = useState(false);
  const [profile, setProfile] = useState(false);
  const rel = pathname.replace(/^\/(ar|en)/, "") || "/";
  const onChat = rel === "/app";

  useEffect(() => {
    const onKey = (e: KeyboardEvent) => {
      if ((e.ctrlKey || e.metaKey) && e.key.toLowerCase() === "k") { e.preventDefault(); router.push(`/${locale}/app`); }
    };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [router, locale]);
  const [pendingHref, setPendingHref] = useState<string | null>(null);
  useFreshSales(org?.id);
  useEffect(() => { setMobileNav(false); setPendingHref(null); }, [pathname]);

  if (!loading && unreachable) {
    return (
      <div className="grid min-h-dvh place-items-center bg-paper px-5">
        <div className="w-full max-w-md text-center">
          <div className="mb-6 flex justify-center"><Logo locale={locale} /></div>
          <h1 className="text-[20px] font-semibold text-ink">{tx("We can't reach the server", "ما قدرنا نوصل للسيرفر")}</h1>
          <p className="mt-2 text-[14px] leading-relaxed text-ink-2">
            {tx("Your workspace couldn't load. This is usually a connection problem — your data is safe and nothing was changed.",
                "ما قدرنا نفتح مساحة شغلك. غالباً مشكلة اتصال — بياناتك بأمان وما تغيّر إشي.")}
          </p>
          <div className="mt-6 flex items-center justify-center gap-3">
            <button onClick={retry} className="rounded-full bg-ink px-5 py-2.5 text-[14px] font-medium text-paper hover:opacity-90">
              {tx("Try again", "جرّب مرة ثانية")}
            </button>
            <button onClick={signOut} className="rounded-full border border-line px-5 py-2.5 text-[14px] text-ink-2 hover:bg-[#FFFCF7]">
              {tx("Sign out", "تسجيل خروج")}
            </button>
          </div>
          <p className="mt-6 text-[12px] text-ink-3" dir="ltr">{API_URL}</p>
        </div>
      </div>
    );
  }

  if (loading || !me || !org) {
    return (
      <div className="grid min-h-dvh place-items-center bg-paper">
        <div className="flex flex-col items-center gap-3 text-ink-3"><Logo locale={locale} /><span className="text-sm">{tx("Opening your workspace…", "عم نفتح مساحة شغلك…")}</span></div>
      </div>
    );
  }

  const under = (p: string) => rel === p || rel.startsWith(p + "/");
  const isActive = (i: Item) => (i.href === "/app" ? rel === "/app" : under(i.href)) || (!!i.also && under(i.also));

  const items = NAV.filter((i) => !i.min || RANK[role!] >= RANK[i.min]);
  const shop = locale === "ar" ? org.name_ar || org.name : org.name;
  const link = (i: Item) => {
    const on = pendingHref ? pendingHref === i.href : isActive(i);
    return (
      <Link key={i.href} href={`/${locale}${i.href}`} data-basira={`nav-${i.href.replace(/\//g, "-").slice(1)}`} aria-current={on ? "page" : undefined}
        onClick={() => { setMobileNav(false); if (!isActive(i)) setPendingHref(i.href); }}
        className={clsx("group flex items-center gap-3 rounded-xl px-3 py-2.5 text-[15.5px] transition", on ? "bg-sand font-medium text-ink" : "text-ink-2 hover:bg-sand/50 hover:text-ink")}>
        <i.icon size={19} className={on ? "text-terra" : "text-ink-3 group-hover:text-ink-2"} />
        {tx(i.en, i.ar)}
        {pendingHref === i.href ? <Loader2 size={14} className="ms-auto animate-spin text-terra" />
          : i.href === "/app/notifications" && <Unread />}
      </Link>
    );
  };

  const nav = (
    <nav className="flex h-full flex-col" aria-label={tx("Menu", "القائمة")}>
      <div className="flex h-[80px] shrink-0 items-center gap-1 px-3">
        <button type="button" onClick={() => { setMobileNav(false); setProfile(true); }} data-basira="profile-button"
          aria-label={`${tx("My account", "حسابي")}: ${shop}`} title={shop}
          className="flex min-w-0 flex-1 items-center gap-2.5 rounded-2xl p-1.5 text-start transition hover:bg-sand/60">
          <Avatar size={44} />
          <span className="line-clamp-2 min-w-0 flex-1 text-[15px] font-medium leading-tight text-ink"><bdi>{shop}</bdi></span>
          <ChevronsUpDown size={16} className="shrink-0 text-ink-3" />
        </button>
        <button className="grid size-9 shrink-0 place-items-center rounded-full text-ink-3 hover:bg-sand lg:hidden" onClick={() => setMobileNav(false)} aria-label={tx("Close menu", "سكّر القائمة")}><X size={18} /></button>
      </div>
      <div className="flex flex-1 flex-col overflow-y-auto px-3 pb-4 pt-2">
        <div className="space-y-0.5">{items.filter((i) => i.group === 1).map(link)}</div>
        {items.some((i) => i.group === 2) && <div className="mt-3 space-y-0.5 border-t border-line pt-3">{items.filter((i) => i.group === 2).map(link)}</div>}
        <div className="mt-auto pt-3"><div className="space-y-0.5 border-t border-line pt-3">{items.filter((i) => i.group === 3).map(link)}</div></div>
      </div>
    </nav>
  );

  return (
    <div className="flex min-h-dvh bg-paper">
      <aside className="no-print sticky top-0 hidden h-dvh w-[248px] shrink-0 border-e border-line bg-paper lg:block">{nav}</aside>
      <button className="width-before-scroll-bar no-print fixed start-3 top-3 z-40 grid size-11 place-items-center rounded-full border border-line bg-paper text-ink-2 shadow-[var(--shadow-paper)] lg:hidden"
        onClick={() => setMobileNav(true)} aria-label={tx("Open menu", "افتح القائمة")} data-basira="open-menu"><Menu size={20} /></button>
      {mobileNav && (
        <div className="fixed inset-0 z-50 lg:hidden">
          <div className="idrak-fade absolute inset-0 bg-ink/30" onClick={() => setMobileNav(false)} />
          <aside className="idrak-slide absolute inset-y-0 start-0 w-[280px] bg-paper shadow-xl">{nav}</aside>
        </div>
      )}
      <ProfileDialog open={profile} onOpenChange={setProfile} />
      <FolderWatch key={org.id} orgId={org.id} />
      {onChat ? (
        <main key={`${org.id}:${org.role}`} className="min-w-0 flex-1">{children}</main>
      ) : (
        <main key={`${org.id}:${org.role}`} className="min-w-0 flex-1 px-4 pb-8 pt-[72px] sm:px-8 lg:pt-8">
          <div className="mx-auto max-w-[1280px]">{children}</div>
        </main>
      )}
    </div>
  );
}

function Unread() {
  const { data } = useNotifications();
  if (!data?.unread) return null;
  return <span className="num ms-auto grid h-5 min-w-5 place-items-center rounded-full bg-terra px-1.5 text-[11px] text-paper">{data.unread}</span>;
}

const FRESH_EVERY = 3 * 60_000;

function useFreshSales(orgId: string | undefined) {
  const qc = useQueryClient();
  useEffect(() => {
    if (!orgId) return;
    let last = 0;
    const timers = new Set<ReturnType<typeof setTimeout>>();
    const ask = () => {
      if (document.visibilityState !== "visible" || Date.now() - last < FRESH_EVERY - 5000) return;
      last = Date.now();
      api<{ started?: number; imported?: number }>("/integrations/catch-up", { method: "POST" }).then((r) => {
        if (!r.started && !r.imported) return;
        timers.add(setTimeout(() => void qc.invalidateQueries({
          predicate: (q) => /^\/(ws|insights|integrations)\//.test(String(q.queryKey[1] || "")) }), 25_000));
      }).catch(() => {});
    };
    const first = setTimeout(ask, 4000);
    const every = setInterval(ask, FRESH_EVERY);
    document.addEventListener("visibilitychange", ask);
    return () => { clearTimeout(first); clearInterval(every); timers.forEach(clearTimeout); document.removeEventListener("visibilitychange", ask); };
  }, [orgId, qc]);
}
