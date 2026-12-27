type Store = Pick<Storage, "getItem" | "setItem" | "removeItem">;

const ORG_KEY = "basira_org";

export function orgOfTab(tab: Store, browser: Store): string | null {
  const own = tab.getItem(ORG_KEY);
  if (own) return own;
  const last = browser.getItem(ORG_KEY);
  if (last) tab.setItem(ORG_KEY, last);
  return last;
}

export function keepOrg(id: string | null, tab: Store, browser: Store) {
  for (const s of [tab, browser]) {
    if (id) s.setItem(ORG_KEY, id);
    else s.removeItem(ORG_KEY);
  }
}

export const SIGN_IN = "basira-auth";
export const ME_KEY = "basira_me";
const OWN_KEY = "basira_own";
const keyOf = (own: string | null) => (own ? `${SIGN_IN}:${own}` : SIGN_IN);

export const ownSignIn = (tab: Pick<Storage, "getItem">) => tab.getItem(OWN_KEY);
export const signInKey = (tab: Pick<Storage, "getItem">) => keyOf(ownSignIn(tab));

type Who = { id?: string; email?: string };
const plain = (email?: string) => email?.trim().toLowerCase();

export function placeFor(who: Who, tab: Pick<Storage, "getItem">, browser: Pick<Storage, "getItem">): string | null {
  const signedIn = (own: string | null): Who | null => {
    try { return JSON.parse(browser.getItem(keyOf(own)) || "null")?.user ?? null; } catch { return null; }
  };
  const same = (o: Who) => (who.id ? who.id === o.id : plain(who.email) === plain(o.email));
  const first = signedIn(null);
  if (!first || same(first)) return null;
  const own = ownSignIn(tab), mine = own ? signedIn(own) : null;
  return own && (!mine || same(mine)) ? own : crypto.randomUUID();
}

export function moveTab(own: string | null, tab: Store) {
  if (own === ownSignIn(tab)) return;
  for (const k of [ORG_KEY, ME_KEY]) tab.removeItem(k);
  if (own) tab.setItem(OWN_KEY, own); else tab.removeItem(OWN_KEY);
}

export function arriving(hash: string): Who | null {
  try {
    const token = new URLSearchParams(hash.slice(1)).get("access_token");
    const id = token && JSON.parse(atob(token.split(".")[1].replace(/-/g, "+").replace(/_/g, "/"))).sub;
    return typeof id === "string" && id ? { id } : null;
  } catch { return null; }
}

/** The session token a "forgot password" link brings. An expired link brings an error instead, and any other link is not one. */
export function resetToken(hash: string): string | null {
  const link = new URLSearchParams(hash.slice(1));
  return link.get("type") === "recovery" ? link.get("access_token") : null;
}

export function dropAbandoned(browser: Store & Pick<Storage, "length" | "key">, now = Date.now()) {
  const keys = Array.from({ length: browser.length }, (_, i) => browser.key(i));
  for (const k of keys) {
    if (!k?.startsWith(`${SIGN_IN}:`)) continue;
    let until = 0;
    try { until = JSON.parse(browser.getItem(k) || "null")?.expires_at * 1000 || 0; } catch { }
    if (until < now - 7 * 86_400_000) browser.removeItem(k);
  }
}

export function openBeside(e: MouseEvent, tab: Pick<Storage, "getItem">) {
  const opens = e.type === "auxclick" ? e.button === 1 : e.ctrlKey || e.metaKey || e.shiftKey;
  const a = opens && ownSignIn(tab) ? (e.target as Element | null)?.closest?.<HTMLAnchorElement>("a[href]") : null;
  if (!a || a.origin !== window.location.origin || !/^\/(ar|en)\/app(\/|$)/.test(a.pathname)) return;
  e.preventDefault();
  window.open(a.href);
}

type Hold = { account: string; leave: () => void; denied: () => void; left: boolean };
let hold: Hold | null = null;
let last: string | null = null;

export function holdTab(account: string, leave: Hold["leave"], denied: Hold["denied"]): boolean {
  const other = last !== null && last !== account;
  last = account;
  hold = { account, leave, denied, left: false };
  return other;
}

export function releaseTab() { hold = null; }

export function stillOurs(now: string | null): boolean {
  if (!hold || hold.account === now) return true;
  if (!hold.left) { hold.left = true; hold.leave(); }
  return false;
}

export function wasDenied() { if (hold && !hold.left) hold.denied(); }
