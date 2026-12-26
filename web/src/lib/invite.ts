export type Invitation = { email: string; role: string; status: string; expires_at: string; name: string; name_ar: string | null };

export function localPath(next: string | null | undefined): string | null {
  if (!next?.startsWith("/")) return null;
  try {
    const u = new URL(next, "http://here.invalid");
    const path = u.pathname + u.search + u.hash;
    return u.origin === "http://here.invalid" && !path.startsWith("//") ? path : null;
  } catch { return null; }
}

const TOKEN = /^[\w-]{16,128}$/;

export function inviteIn(path: string | null): string | null {
  const token = path?.match(/^\/(?:ar|en)\/invite\/([^/?#]+)$/)?.[1];
  return token && TOKEN.test(token) ? token : null;
}

export function registeredFrom(meta: Record<string, unknown> | undefined): string | null {
  const token = meta?.invite;
  return typeof token === "string" && TOKEN.test(token) ? token : null;
}

export const sameEmail = (a: string, b: string) => a.trim().toLowerCase() === b.trim().toLowerCase();

export function inviteState(i: Pick<Invitation, "status" | "expires_at">, now = Date.now()): "open" | "accepted" | "revoked" | "expired" {
  if (i.status === "accepted" || i.status === "revoked") return i.status;
  return Date.parse(i.expires_at) > now ? "open" : "expired";
}
