// Pure view-model for IDRAK Connect: groups channel connections into the
// systems a shop owner thinks in, derives one honest status per system, and
// keeps technical identifiers out of everyday labels.

export type ConnStatus = "pending" | "connected" | "paused" | "error" | "disconnected";
export type Counts = { imported?: number; updated?: number; skipped?: number; failed?: number };
export type Job = {
  id: string; trigger: string; status: "running" | "success" | "partial" | "failed";
  counts: Counts; error: string | null; started_at: string; finished_at: string | null;
};
export type Connection = {
  id: string; provider_code: string; provider_name: string; provider_name_ar: string | null;
  provider_category: string; display_name: string; status: ConnStatus;
  last_sync_at: string | null; last_success_at: string | null; last_error: string | null;
  /** Set when the source's plan shares only recent sales: the oldest day it gave. */
  history_from?: string | null;
  sync_count: number; open_errors: number; group_key: string;
  account_ref?: string; // managers only (advanced details)
  config?: { channel?: string; auto_sync?: boolean; paired_lab?: boolean; store_api_key?: boolean } | null;
  auto_sync_effective?: boolean; // server truth: syncs without "Sync now" right now
  status_detail?: StatusDetail;   // T5.2: the honest state and coverage
  permissions?: { granted: string[]; missing: string[]; needs_reconsent: boolean } | null; // managers only
};
/** What the server says about one connection, all of it derived from real data:
 *  the granted consent, the live job rows, the recorded errors. There is no
 *  progress figure here and there never will be — a source that reports only
 *  "what changed since" cannot honestly be rendered as a percentage. */
export type CoverageKind = "sales" | "catalog" | "inventory" | "cost" | "customers" | "employees" | "expenses";
export type CoverageValue = "yes" | "partial" | "no";
export type ConnState = "connected" | "syncing" | "update_delayed" | "needs_review" | "needs_reconnection" | "disconnected";
export type StatusDetail = {
  state: ConnState;
  coverage: Partial<Record<CoverageKind, CoverageValue>>;
  unavailable: CoverageKind[];
  partial: CoverageKind[];
  updates_by: "webhook" | "polling" | "manual";
  /** WooCommerce only: whether this shop tells IDRAK about a sale as it happens. */
  instant_updates?: InstantUpdates | null;
  last_success_at: string | null;
  sync?: SyncHealth;
  needs_reconsent: boolean;
};
/** "on" is what the shop itself confirmed, never what was asked for. */
export type InstantUpdates = "on" | "setting_up" | "problem" | "off";
/** Why the sync is or is not running — a finer question than the badge. A link
 *  can be fine, trying again on its own, stopped until something changes, or
 *  waiting on the merchant; only the last of those is theirs to act on. */
export type SyncHealthKind = "ok" | "retrying" | "stopped" | "blocked";
export type SyncHealth = {
  health: SyncHealthKind;
  reason: string | null;
  attempts: number;
  last_success_at: string | null;
};
/** The reason in the merchant's words. A network outage is never dressed up as
 *  a consent problem: no re-authorisation fixes a store that is off the air, so
 *  the text says what broke and what will happen next, not "reconnect". */
export function syncReason(sync: SyncHealth | undefined): { en: string; ar: string } | null {
  if (!sync || sync.health === "ok") return null;
  if (sync.health === "blocked")
    return { en: "Authorisation is needed before this can sync again.",
             ar: "المزامنة متوقفة حتى تتم إعادة التفويض." };
  if (sync.health === "retrying")
    return { en: "A sync did not go through. It will try again on its own.",
             ar: "لم تكتمل إحدى المزامنات. ستتم إعادة المحاولة تلقائيًا." };
  return sync.reason === "source_unreachable"
    ? { en: "The store could not be reached, so syncing has stopped. It resumes by itself once the store is back — your connection is still authorised.",
        ar: "تعذّر الوصول إلى المتجر فتوقّفت المزامنة. ستُستأنف تلقائيًا عند عودته، والاتصال ما زال مُفوَّضًا." }
    : { en: "Syncing has stopped after repeated failures. It is retried automatically — your connection is still authorised.",
        ar: "توقّفت المزامنة بعد محاولات متكرّرة. ستتم إعادة المحاولة تلقائيًا، والاتصال ما زال مُفوَّضًا." };
}

export type Provider = {
  code: string; name: string; name_ar: string | null; category: string;
  status: "demo" | "available" | "coming_soon"; is_implemented: boolean;
  capabilities: Record<string, boolean>; description: string | null; description_ar: string | null;
};

export type SystemKind = "lab" | "demo" | "other";
/** The client-facing states, the most actionable first. "needs_review" is not a
 *  late sync: everything is arriving, and a record or two waits for an answer. */
export const CONN_STATES = ["needs_reconnection", "update_delayed", "needs_review", "syncing", "connected", "disconnected"] as const;
export type SystemStatus = "connected" | "attention" | "disconnected";
export type Channel = "in_store" | "online" | "other";
export type ConnectedSystem = {
  key: string; kind: SystemKind; customName: string | null; ordinal: number;
  channels: { channel: Channel; conn: Connection }[];
  status: SystemStatus; state: ConnState; lastSuccess: string | null; openErrors: number;
};

export const LAB_CODES = new Set(["lab_pos", "lab_web"]);

/** IDRAK's own test connectors — Demo POS and the Connect Lab — are internal
 *  tooling, not a merchant's choice. IDRAK support asks for them with
 *  ?internal=1; for anyone else the address does nothing. This only decides what
 *  is drawn. What is allowed is decided by the server, on every request. Every
 *  existing connection keeps working, syncing and counting in every figure. */
export const internalTools = (me: { is_super_admin?: boolean } | null | undefined) =>
  me?.is_super_admin === true
  && typeof window !== "undefined" && new URLSearchParams(window.location.search).get("internal") === "1";
/** The query string to append so a request includes them. */
export const internalParam = (me: { is_super_admin?: boolean } | null | undefined) => (internalTools(me) ? "?include_internal=1" : "");

export function systemKind(providerCode: string): SystemKind {
  return LAB_CODES.has(providerCode) ? "lab" : providerCode === "demo" ? "demo" : "other";
}

export function channelOf(c: Connection): Channel {
  const ch = c.config?.channel;
  return ch === "in_store" || ch === "online" ? ch : c.provider_code === "lab_web" ? "online" : c.provider_code === "lab_pos" || c.provider_code === "demo" ? "in_store" : "other";
}

/** A name the owner chose, or null when the stored name is a technical default. */
export function customName(c: Connection): string | null {
  const n = (c.display_name || "").trim();
  if (!n || n.startsWith("Paired Lab ") || n === c.provider_name || n === c.provider_name_ar) return null;
  return n;
}

function channelNeedsAttention(c: Connection): boolean {
  return c.status === "error" || c.status === "pending" || c.status === "paused" || (c.status === "connected" && (!!c.last_error || c.open_errors > 0));
}

export function systemStatus(conns: Connection[]): SystemStatus {
  const active = conns.filter((c) => c.status !== "disconnected");
  if (!active.length) return "disconnected";
  if (active.length < conns.length || active.some(channelNeedsAttention)) return "attention";
  return "connected";
}

/** One state for a whole system, from its channels' own server-derived states.
 *  The most actionable wins: a merchant can only do one thing next, and asking
 *  them to reconnect matters more than telling them something is a little late. */
export function systemState(conns: Connection[]): ConnState {
  const active = conns.filter((c) => c.status !== "disconnected");
  if (!active.length) return "disconnected";
  const states = active.map((c) => c.status_detail?.state ?? fallbackState(c));
  for (const want of CONN_STATES) if (states.includes(want)) return want;
  return "connected";
}

/** Only for a server that has not sent status_detail yet (an older deployment,
 *  or a cached response): derived from the same real fields, never optimistic. */
function fallbackState(c: Connection): ConnState {
  if (c.status === "disconnected") return "disconnected";
  if (c.last_error === "reconnect_required") return "needs_reconnection";
  if (c.last_error || !c.last_success_at) return "update_delayed";
  if (c.open_errors > 0) return "needs_review";
  return "connected";
}

/** Whether nothing can arrive until this is connected again. A link that only
 *  lacks a newer permission asks for the same thing, but keeps syncing meanwhile. */
export function stoppedUntilReconnected(c: Connection): boolean {
  if ((c.status_detail?.state ?? fallbackState(c)) !== "needs_reconnection") return false;
  return !c.status_detail?.needs_reconsent || !!c.last_error;
}

/** How updates really arrive for this system. "webhook" is never assumed: the
 *  server says so only where a hook can actually deliver, so a polling-only
 *  WooCommerce store is never shown as near-real-time.
 *
 *  Only a channel that can sync counts. One that has stopped brings nothing in,
 *  however it used to: "paused" until it is connected again, and "off" once
 *  nothing is connected at all. */
export function updatesBy(conns: Connection[]): "webhook" | "polling" | "manual" | "paused" | "off" {
  const active = conns.filter((c) => c.status !== "disconnected");
  if (!active.length) return "off";
  const live = active.filter((c) => !stoppedUntilReconnected(c));
  if (!live.length) return "paused";
  if (live.some((c) => c.status_detail?.updates_by === "webhook")) return "webhook";
  if (live.some((c) => c.status_detail?.updates_by === "polling")) return "polling";
  return "manual";
}

/** Where a WooCommerce shop stands with instant updates; null for any other system. */
export function instantUpdates(conns: Connection[]): InstantUpdates | null {
  return conns.filter((c) => c.status !== "disconnected").map((c) => c.status_detail?.instant_updates).find(Boolean) ?? null;
}

/** The shop's own address, to fill in when its owner approves it again. */
export function shopAddress(conns: Connection[]): string {
  const ref = conns.find((c) => c.provider_code === "woocommerce")?.account_ref?.split("~")[0];
  return ref ? `https://${ref}` : "";
}

/** What this system does not bring at all — shown as unavailable, never as zero. */
export function unavailableKinds(conns: Connection[]): CoverageKind[] {
  const out = new Set<CoverageKind>();
  const active = conns.filter((c) => c.status !== "disconnected");
  for (const kind of ["sales", "catalog", "inventory", "cost", "customers", "employees", "expenses"] as CoverageKind[]) {
    const values = active.map((c) => c.status_detail?.coverage?.[kind]).filter(Boolean);
    if (values.length && values.every((v) => v === "no")) out.add(kind);
  }
  return [...out];
}

const CHANNEL_ORDER: Record<Channel, number> = { in_store: 0, online: 1, other: 2 };

export function groupSystems(conns: Connection[]): ConnectedSystem[] {
  const map = new Map<string, Connection[]>();
  for (const c of conns) {
    const key = c.group_key || c.id;
    map.set(key, [...(map.get(key) || []), c]);
  }
  const systems: ConnectedSystem[] = [...map.entries()].map(([key, list]) => {
    const channels = list.map((conn) => ({ channel: channelOf(conn), conn }))
      .sort((a, b) => CHANNEL_ORDER[a.channel] - CHANNEL_ORDER[b.channel]);
    const successes = list.map((c) => c.last_success_at).filter((v): v is string => !!v).sort();
    return {
      key, kind: systemKind(list[0].provider_code), customName: list.map(customName).find(Boolean) ?? null, ordinal: 0,
      channels, status: systemStatus(list), state: systemState(list), lastSuccess: successes.at(-1) ?? null,
      openErrors: list.reduce((s, c) => s + (c.open_errors || 0), 0),
    };
  });
  // Active systems first, then by kind; number unnamed systems of the same kind.
  const rank: Record<SystemStatus, number> = { attention: 0, connected: 1, disconnected: 2 };
  systems.sort((a, b) => rank[a.status] - rank[b.status] || a.kind.localeCompare(b.kind) || a.key.localeCompare(b.key));
  const seen: Record<string, number> = {};
  for (const s of systems) { if (!s.customName) s.ordinal = (seen[s.kind] = (seen[s.kind] || 0) + 1); }
  return systems;
}

/** Friendly Arabic/English error text for API failures; never echoes internals. */
export function friendlyError(status: number | undefined, ar: boolean): string {
  const t = (en: string, a: string) => (ar ? a : en);
  if (status === 401) return t("Your session ended. Sign in again.", "انتهت الجلسة. سجّل الدخول مجددًا.");
  if (status === 403) return t("You don't have permission to manage connections in this business.", "ليست لديك صلاحية إدارة الاتصالات في هذه المؤسسة.");
  if (status === 404) return t("This connection no longer exists. Refresh the page.", "لم يعد هذا الاتصال موجودًا. حدّث الصفحة.");
  if (status === 409) return t("This connection is disconnected. Reconnect it first.", "هذا الاتصال غير متصل. أعد ربطه أولًا.");
  if (status === 400 || status === 502) return t("The sales system couldn't be reached or refused the request. Try again in a moment.", "تعذّر الوصول إلى نظام المبيعات أو رفض الطلب. حاول مجددًا بعد قليل.");
  if (status === 503) return t("Connections aren't available right now. Try again later.", "الاتصالات غير متاحة الآن. حاول لاحقًا.");
  return t("Something went wrong. Check your internet connection and try again.", "حدث خطأ. تحقق من اتصالك بالإنترنت وحاول مجددًا.");
}

/** Automatic sync is shown only when the server says an active channel really syncs on its own (Demo POS is manual). */
export function systemAutoSync(system: ConnectedSystem, schedulerActive: boolean): boolean {
  return system.channels.some((c) => c.conn.status !== "disconnected"
    && (c.conn.auto_sync_effective ?? (schedulerActive && c.conn.config?.auto_sync === true)));
}

/** Wizard steps map onto the same four phases for every system, so the step count never changes mid-way. */
export type WizardStep = "type" | "provider" | "connect" | "authorize" | "name" | "test" | "done";
export const PHASES = 4;
export function phaseOf(step: WizardStep): number {
  return step === "type" ? 0 : step === "provider" ? 1 : step === "connect" || step === "authorize" ? 2 : 3;
}

/** Months of history the Loyverse wizard offers (T2.4); the server clamps to its own ceiling. */
export const HISTORY_CHOICES = [1, 3, 6, 12, 24, 36] as const;
