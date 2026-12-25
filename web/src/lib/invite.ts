// An invitation has to survive a registration: the person leaves its page, fills in a form,
// opens an email, perhaps on another device, and must come back to it and not to the form
// that makes a new business. Whether it may be accepted is the server's decision alone.
export type Invitation = { email: string; role: string; status: string; expires_at: string; name: string; name_ar: string | null };

/** The way back a link asked for, if it stays inside this site. */
export function localPath(next: string | null | undefined): string | null {
  if (!next?.startsWith("/")) return null;
  try {
    const u = new URL(next, "http://here.invalid");
    const path = u.pathname + u.search + u.hash;
    return u.origin === "http://here.invalid" && !path.startsWith("//") ? path : null;
  } catch { return null; }
}

const TOKEN = /^[\w-]{16,128}$/;

/** The invitation a way back leads to, if it leads to one. */
export function inviteIn(path: string | null): string | null {
  const token = path?.match(/^\/(?:ar|en)\/invite\/([^/?#]+)$/)?.[1];
  return token && TOKEN.test(token) ? token : null;
}

/** The invitation an account was registered from. It is kept with the account, so read it as anybody's text. */
export function registeredFrom(meta: Record<string, unknown> | undefined): string | null {
  const token = meta?.invite;
  return typeof token === "string" && TOKEN.test(token) ? token : null;
}

export const sameEmail = (a: string, b: string) => a.trim().toLowerCase() === b.trim().toLowerCase();

export function inviteState(i: Pick<Invitation, "status" | "expires_at">, now = Date.now()): "open" | "accepted" | "revoked" | "expired" {
  if (i.status === "accepted" || i.status === "revoked") return i.status;
  return Date.parse(i.expires_at) > now ? "open" : "expired";
}
