// A browser has one sign-in, shared by all its tabs, and a person may work in several
// tabs at once. So a tab is held to what it shows: one account, and one business of its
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

type Hold = { account: string; leave: (now: string | null) => void; denied: () => void; left: boolean };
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

/** Is the browser still signed in as the account this tab shows? If not the tab is told to leave, once. */
export function stillOurs(now: string | null): boolean {
  if (!hold || hold.account === now) return true;
  if (!hold.left) { hold.left = true; hold.leave(now); }
  return false;
}

/** The server refused: the role shown here may be an old one. */
export function wasDenied() { if (hold && !hold.left) hold.denied(); }
