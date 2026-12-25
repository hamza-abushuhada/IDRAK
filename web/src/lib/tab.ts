// Tabs of one browser share its storage, and people work in several tabs at once. So a tab is held to what it shows: one account, and one business of its
// own. Without this, a tab showing one business saved into the one chosen in another
// tab, and a tab showing one account asked the server as another.
type Store = Pick<Storage, "getItem" | "setItem" | "removeItem">;

const ORG_KEY = "basira_org";

/** The business this tab works in. A new tab starts from the last one used in the browser and keeps it. */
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

// The first account signed in is the browser's: every tab uses it, and it is still there
// tomorrow. Someone else signing in meanwhile, however they got here, gets a sign-in under a
// name of its own. Only their tab knows the name, so nobody else's tabs change or are told.
export const SIGN_IN = "basira-auth";
export const ME_KEY = "basira_me";
const OWN_KEY = "basira_own";
const keyOf = (own: string | null) => (own ? `${SIGN_IN}:${own}` : SIGN_IN);

/** The name of this tab's own sign-in, or null when it uses the browser's. */
export const ownSignIn = (tab: Pick<Storage, "getItem">) => tab.getItem(OWN_KEY);
/** Where the sign-in this tab uses is kept. */
export const signInKey = (tab: Pick<Storage, "getItem">) => keyOf(ownSignIn(tab));

type Who = { id?: string; email?: string };
const plain = (email?: string) => email?.trim().toLowerCase();

/** Which sign-in belongs to this person here: the browser's (null), or one of the tab's own, by name. */
export function placeFor(who: Who, tab: Pick<Storage, "getItem">, browser: Pick<Storage, "getItem">): string | null {
  const signedIn = (own: string | null): Who | null => {
    try { return JSON.parse(browser.getItem(keyOf(own)) || "null")?.user ?? null; } catch { return null; }
  };
  const same = (o: Who) => (who.id ? who.id === o.id : plain(who.email) === plain(o.email));
  const first = signedIn(null);
  if (!first || same(first)) return null;
  const own = ownSignIn(tab), mine = own ? signedIn(own) : null;
  // A name in use by a third person may be shared with a duplicate of this tab, so it is left alone.
  return own && (!mine || same(mine)) ? own : crypto.randomUUID();
}

/** Let this tab use another sign-in. Nothing the last one's account left in the tab comes along. */
export function moveTab(own: string | null, tab: Store) {
  if (own === ownSignIn(tab)) return;
  for (const k of [ORG_KEY, ME_KEY]) tab.removeItem(k);
  if (own) tab.setItem(OWN_KEY, own); else tab.removeItem(OWN_KEY);
}

/** Whose sign-in a link from an email or from Google brings. Only to keep people apart:
 *  whether it is a good one is for the sign-in service and the server to say. */
export function arriving(hash: string): Who | null {
  try {
    const token = new URLSearchParams(hash.slice(1)).get("access_token");
    const id = token && JSON.parse(atob(token.split(".")[1].replace(/-/g, "+").replace(/_/g, "/"))).sub;
    return typeof id === "string" && id ? { id } : null;
  } catch { return null; }
}

/** Closing a tab leaves its own sign-in behind with nobody to use it. A tab in use renews
 *  hourly, so one that has been out of date for a week is thrown away. */
export function dropAbandoned(browser: Store & Pick<Storage, "length" | "key">, now = Date.now()) {
  const keys = Array.from({ length: browser.length }, (_, i) => browser.key(i));
  for (const k of keys) {
    if (!k?.startsWith(`${SIGN_IN}:`)) continue;
    let until = 0;
    try { until = JSON.parse(browser.getItem(k) || "null")?.expires_at * 1000 || 0; } catch { /* unreadable: of no use to anyone */ }
    if (until < now - 7 * 86_400_000) browser.removeItem(k);
  }
}

/** A page opened in a new tab knows only the browser's sign-in. Opened by the page itself it
 *  gets a copy of the tab's store, and so stays with the account it was opened from. */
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

/** Hold this tab to an account. True when the page has been another account's before, and may still remember it. */
export function holdTab(account: string, leave: Hold["leave"], denied: Hold["denied"]): boolean {
  const other = last !== null && last !== account;
  last = account;
  hold = { account, leave, denied, left: false };
  return other;
}

export function releaseTab() { hold = null; }

/** Is this still the sign-in of the account this tab shows? If not the tab is told to leave, once. */
export function stillOurs(now: string | null): boolean {
  if (!hold || hold.account === now) return true;
  if (!hold.left) { hold.left = true; hold.leave(); }
  return false;
}

/** The server refused: the role shown here may be an old one. */
export function wasDenied() { if (hold && !hold.left) hold.denied(); }
