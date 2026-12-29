"use client";
/** What public pages need to call the API. Nothing here may import the sign-in library: it would load on every page. */
import { wasDenied } from "./tab";

export const API_URL = process.env.NEXT_PUBLIC_API_URL || "http://localhost:8000";

export class ApiError extends Error {
  /** `fields`: form box -> what is wrong with it, when the server can tell which box it is. */
  constructor(public status: number, message: string, public fields: Record<string, string> = {}) { super(message); }
}

export function inPageLanguage(m: { en: string; ar: string }): string {
  const ar = typeof document !== "undefined" && document.documentElement.lang.startsWith("ar");
  return ar ? m.ar : m.en;
}

export async function errorFromResponse(res: Response): Promise<ApiError> {
  if (res.status === 403) wasDenied();
  let msg: unknown = res.statusText;
  try { const j = await res.json(); msg = j.detail || msg; } catch {}
  let fields: Record<string, string> = {};
  if (msg && typeof msg === "object" && "en" in msg && "ar" in msg) {
    const m = msg as { en: string; ar: string; fields?: Record<string, { en: string; ar: string }> };
    fields = Object.fromEntries(Object.entries(m.fields ?? {}).map(([k, v]) => [k, inPageLanguage(v)]));
    msg = inPageLanguage(m);
  }
  return new ApiError(res.status, typeof msg === "string" ? msg : JSON.stringify(msg), fields);
}

export async function publicApi<T = unknown>(path: string, init: RequestInit & { json?: unknown } = {}): Promise<T> {
  const isForm = init.body instanceof FormData;
  const res = await fetch(`${API_URL}${path}`, {
    ...init,
    body: init.json !== undefined ? JSON.stringify(init.json) : init.body,
    headers: isForm ? init.headers : { "Content-Type": "application/json", ...(init.headers || {}) },
  }).catch(() => { throw new ApiError(0, "network"); });
  if (!res.ok) throw await errorFromResponse(res);
  return res.json();
}
