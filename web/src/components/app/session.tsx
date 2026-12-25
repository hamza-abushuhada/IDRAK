"use client";
import { createContext, useCallback, useContext, useEffect, useRef, useState } from "react";
import { usePathname } from "next/navigation";
import { useRouter } from "@/lib/router";
import { useQueryClient } from "@tanstack/react-query";
import type { Session } from "@supabase/supabase-js";
import { supabase } from "@/lib/supabase";
import { api, getOrgId, setOrgId } from "@/lib/api";
import { holdTab, releaseTab, stillOurs } from "@/lib/tab";
import { useAssistant } from "@/components/assistant/store";
import { useLocale } from "@/i18n";

export type Role = "owner" | "manager" | "accountant" | "cashier";
export type Org = { id: string; name: string; name_ar: string | null; industry: string; city: string | null; plan: string; role: Role; is_demo: boolean; branches: number };
export type Me = { id: string; email: string; full_name: string | null; locale: string; is_super_admin: boolean; orgs: Org[] };

type Ctx = {
  session: Session | null;
  me: Me | null;
  org: Org | null;
  role: Role | null;
  loading: boolean;
  // Set once we have stopped trying to reach the API. Signed in, but the
  // server never answered — the shell must say so instead of spinning.
  unreachable: boolean;
  retry: () => void;
  switchOrg: (id: string) => void;
  refresh: () => Promise<Me | null>;
  signOut: () => Promise<void>;
  // Set when another tab signed in to a different account and this one followed it.
  followed: boolean;
  dismissFollowed: () => void;
  can: (min: Role) => boolean;
};

const RANK: Record<Role, number> = { cashier: 1, accountant: 2, manager: 3, owner: 4 };
// The last answer to "who am I and which businesses are mine", kept beside the
// sign-in it belongs to, so a reload opens the workspace at once while the server
// is asked again. It decides nothing: every request is authorised by the server.
const ME_KEY = "basira_me";
function rememberedMe(userId: string): Me | null {
  try {
    const m = JSON.parse(localStorage.getItem(ME_KEY) || "null") as Me | null;
    return m && m.id === userId && Array.isArray(m.orgs) && m.orgs.length ? m : null;
  } catch { return null; }
}
function rememberMe(m: Me | null) {
  try { if (m) localStorage.setItem(ME_KEY, JSON.stringify(m)); else localStorage.removeItem(ME_KEY); } catch { /* storage full or blocked */ }
}

const FOLLOWED = "basira_followed";

const SessionCtx = createContext<Ctx | null>(null);

export function SessionProvider({ children, requireOrg = true }: { children: React.ReactNode; requireOrg?: boolean }) {
  const [session, setSession] = useState<Session | null>(null);
  const [me, setMe] = useState<Me | null>(null);
  const [orgId, setOrg] = useState<string | null>(null);
  const [loading, setLoading] = useState(true);
  const [unreachable, setUnreachable] = useState(false);
  const [attempt, setAttempt] = useState(0);
  const router = useRouter();
  const pathname = usePathname();
  const locale = useLocale();
  const qc = useQueryClient();
  const [followed, setFollowed] = useState(false);
  const shown = useRef<string | null>(null);
  const asked = useRef({ routine: 0, denied: 0 });

  const forget = useCallback(() => { qc.clear(); useAssistant.getState().forget(); }, [qc]);

  const accept = useCallback((m: Me) => {
    let current = getOrgId();
    if (!current || !m.orgs.some((o) => o.id === current)) {
      current = m.orgs[0]?.id ?? null;
      setOrgId(current);
    }
    // What was read in one business, or with one role, is not carried into another.
    const now = `${m.id}:${current}:${m.orgs.find((o) => o.id === current)?.role}`;
    if (shown.current && shown.current !== now) forget();
    shown.current = now;
    setMe(m);
    setOrg(current);
  }, [forget]);

  const refresh = useCallback(async () => {
    try {
      const m = await api<Me>("/me");
      rememberMe(m);
      accept(m);
      return m;
    } catch {
      return null;
    }
  }, [accept]);

  /** Ask again who this is here: the owner may have changed the role since the page opened. */
  const recheck = useCallback(async (why: "routine" | "denied") => {
    // A refusal is newer than any routine answer, so it has a clock of its own.
    if (!shown.current || Date.now() - asked.current[why] < (why === "denied" ? 5_000 : 30_000)) return;
    asked.current[why] = Date.now();
    const m = await refresh();
    if (m && requireOrg && m.orgs.length === 0) router.replace(`/${locale}/onboarding`);
  }, [refresh, requireOrg, router, locale]);

  /** The browser's sign-in is no longer the one shown here. Load the page afresh: nothing the
   *  tab remembers may stay on screen for whoever is signed in now, or for nobody. */
  const leave = useCallback((now: string | null) => {
    setMe(null);
    setLoading(true);
    forget();
    sessionStorage.removeItem("basira_org");
    if (now) sessionStorage.setItem(FOLLOWED, "1"); else sessionStorage.removeItem(FOLLOWED);
    window.location.replace(now ? `/${locale}/app` : `/${locale}/login?next=${encodeURIComponent(window.location.pathname)}`);
  }, [forget, locale]);

  useEffect(() => {
    let alive = true;
    supabase().auth.getSession().then(async ({ data }) => {
      if (!alive) return;
      setSession(data.session);
      if (!data.session) {
        rememberMe(null);
        setLoading(false);
        router.replace(`/${locale}/login?next=${encodeURIComponent(pathname)}`);
        return;
      }
      if (holdTab(data.session.user.id, leave, () => void recheck("denied"))) forget();
      setFollowed(!!sessionStorage.getItem(FOLLOWED));
      asked.current.routine = Date.now();
      // A business made or joined a moment ago is not in the remembered list. Opening
      // from that list would swap it for the first one, so wait for the server.
      const known = rememberedMe(data.session.user.id);
      const picked = getOrgId();
      if (known && (!picked || known.orgs.some((o) => o.id === picked))) { accept(known); setLoading(false); }
      // The API is serverless and can be cold, so a first failure is not yet
      // news. Keep trying for about a minute — then stop and say so. Spinning
      // on forever tells the user nothing and offers them no way out.
      let m = await refresh();
      for (let i = 0; !m && alive && i < 20; i++) {
        await new Promise((r) => setTimeout(r, 3000));
        m = await refresh();
      }
      if (!alive) return;
      setLoading(false);
      if (!m) { setUnreachable(true); return; }
      if (requireOrg && m.orgs.length === 0) router.replace(`/${locale}/onboarding`);
    });
    const { data: sub } = supabase().auth.onAuthStateChange((_e, s) => { if (stillOurs(s?.user.id ?? null)) setSession(s); });
    return () => { alive = false; sub.subscription.unsubscribe(); releaseTab(); };
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [attempt]);

  useEffect(() => { void recheck("routine"); }, [pathname, recheck]);
  useEffect(() => {
    const back = () => {
      if (document.visibilityState !== "visible" || !shown.current) return;
      setOrgId(getOrgId()); // a link opened from here in a new tab opens in this tab's business
      void recheck("routine");
    };
    document.addEventListener("visibilitychange", back);
    window.addEventListener("focus", back);
    return () => { document.removeEventListener("visibilitychange", back); window.removeEventListener("focus", back); };
  }, [recheck]);

  const org = me?.orgs.find((o) => o.id === orgId) ?? null;
  const value: Ctx = {
    session, me, org, role: org?.role ?? null, loading, refresh, unreachable,
    // Reset here rather than in the effect, so the effect never sets state as
    // it runs; bumping `attempt` is what makes it run again.
    retry: () => { setUnreachable(false); setLoading(true); setAttempt((n) => n + 1); },
    switchOrg: (id) => { setOrgId(id); if (me) accept(me); router.push(`/${locale}/app`); },
    followed, dismissFollowed: () => { sessionStorage.removeItem(FOLLOWED); setFollowed(false); },
    signOut: async () => { releaseTab(); sessionStorage.removeItem(FOLLOWED); await supabase().auth.signOut(); rememberMe(null); setOrgId(null); shown.current = null; forget(); router.replace(`/${locale}/login`); },
    can: (min) => !!org && RANK[org.role] >= RANK[min],
  };
  return <SessionCtx.Provider value={value}>{children}</SessionCtx.Provider>;
}

export function useSession() {
  const c = useContext(SessionCtx);
  if (!c) throw new Error("useSession outside SessionProvider");
  return c;
}
