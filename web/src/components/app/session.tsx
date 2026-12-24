"use client";
import { createContext, useCallback, useContext, useEffect, useState } from "react";
import { usePathname } from "next/navigation";
import { useRouter } from "@/lib/router";
import { useQueryClient } from "@tanstack/react-query";
import type { Session } from "@supabase/supabase-js";
import { supabase } from "@/lib/supabase";
import { api, getOrgId, setOrgId } from "@/lib/api";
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

  const accept = useCallback((m: Me) => {
    setMe(m);
    let current = getOrgId();
    if (!current || !m.orgs.some((o) => o.id === current)) {
      current = m.orgs[0]?.id ?? null;
      setOrgId(current);
    }
    setOrg(current);
  }, []);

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
    const { data: sub } = supabase().auth.onAuthStateChange((_e, s) => setSession(s));
    return () => { alive = false; sub.subscription.unsubscribe(); };
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [attempt]);

  const org = me?.orgs.find((o) => o.id === orgId) ?? null;
  const value: Ctx = {
    session, me, org, role: org?.role ?? null, loading, refresh, unreachable,
    // Reset here rather than in the effect, so the effect never sets state as
    // it runs; bumping `attempt` is what makes it run again.
    retry: () => { setUnreachable(false); setLoading(true); setAttempt((n) => n + 1); },
    switchOrg: (id) => { setOrgId(id); setOrg(id); qc.clear(); router.push(`/${locale}/app`); },
    signOut: async () => { await supabase().auth.signOut(); rememberMe(null); setOrgId(null); qc.clear(); router.replace(`/${locale}/login`); },
    can: (min) => !!org && RANK[org.role] >= RANK[min],
  };
  return <SessionCtx.Provider value={value}>{children}</SessionCtx.Provider>;
}

export function useSession() {
  const c = useContext(SessionCtx);
  if (!c) throw new Error("useSession outside SessionProvider");
  return c;
}
