"use client";
import { supabase } from "./supabase";
import { keepOrg, orgOfTab, ownSignIn, stillOurs, wasDenied } from "./tab";

export const API_URL = process.env.NEXT_PUBLIC_API_URL || "http://localhost:8000";

/** What is remembered beside a sign-in is kept where the sign-in is: in the browser, or in this tab alone. */
export const besideSignIn = () => (ownSignIn(sessionStorage) ? sessionStorage : localStorage);

export const getOrgId = () => (typeof window === "undefined" ? null : orgOfTab(sessionStorage, besideSignIn()));
export const setOrgId = (id: string | null) => {
  if (typeof window !== "undefined") keepOrg(id, sessionStorage, besideSignIn());
};

export class ApiError extends Error {
  constructor(public status: number, message: string) { super(message); }
}

// رسالة بلغتين من الـ API ({en, ar}): بنعرض لغة الصفحة.
export function inPageLanguage(m: { en: string; ar: string }): string {
  const ar = typeof document !== "undefined" && document.documentElement.lang.startsWith("ar");
  return ar ? m.ar : m.en;
}

// استخراج موحّد لرسالة الخطأ من استجابة فاشلة (كان مكرّراً في 4 دوال).
async function errorFromResponse(res: Response): Promise<ApiError> {
  if (res.status === 403) wasDenied();
  let msg: unknown = res.statusText;
  try { const j = await res.json(); msg = j.detail || msg; } catch {}
  if (msg && typeof msg === "object" && "en" in msg && "ar" in msg) msg = inPageLanguage(msg as { en: string; ar: string });
  return new ApiError(res.status, typeof msg === "string" ? msg : JSON.stringify(msg));
}

async function headers(extra?: HeadersInit, json = true): Promise<Headers> {
  const h = new Headers(extra);
  const org = getOrgId(); // before any wait: the business on screen when this was asked
  const { data, error } = await supabase().auth.getSession();
  // A sign-in that could not be renewed for want of a connection is not a sign-out.
  if (!data.session && error) throw new ApiError(0, "network");
  if (!stillOurs(data.session?.user.id ?? null)) throw new ApiError(401, inPageLanguage({
    en: "This browser is signed in to another account now.", ar: "هاد المتصفح صار داخل بحساب تاني." }));
  if (data.session) h.set("Authorization", `Bearer ${data.session.access_token}`);
  if (org) h.set("X-Org-Id", org);
  if (json && !h.has("Content-Type")) h.set("Content-Type", "application/json");
  return h;
}

export async function api<T = unknown>(path: string, init: RequestInit & { json?: unknown } = {}): Promise<T> {
  const isForm = init.body instanceof FormData;
  const res = await fetch(`${API_URL}${path}`, {
    ...init,
    body: init.json !== undefined ? JSON.stringify(init.json) : init.body,
    headers: await headers(init.headers, !isForm),
  }).catch(() => { throw new ApiError(0, "network"); });
  if (!res.ok) throw await errorFromResponse(res);
  if (res.status === 204) return undefined as T;
  const ct = res.headers.get("content-type") || "";
  return (ct.includes("json") ? res.json() : res.text()) as Promise<T>;
}

export async function streamApi(path: string, body: unknown, onEvent: (e: Record<string, unknown>) => void, signal?: AbortSignal) {
  const res = await fetch(`${API_URL}${path}`, { method: "POST", body: JSON.stringify(body), headers: await headers(), signal });
  if (!res.ok || !res.body) throw await errorFromResponse(res);
  const reader = res.body.getReader();
  const dec = new TextDecoder();
  let buf = "";
  for (;;) {
    const { value, done } = await reader.read();
    if (done) break;
    buf += dec.decode(value, { stream: true });
    let i;
    while ((i = buf.indexOf("\n\n")) >= 0) {
      const chunk = buf.slice(0, i);
      buf = buf.slice(i + 2);
      for (const line of chunk.split("\n")) {
        if (line.startsWith("data:")) {
          try { onEvent(JSON.parse(line.slice(5).trim())); } catch {}
        }
      }
    }
  }
}

export async function downloadFile(path: string, fallbackName = "download"): Promise<void> {
  // نزّل عبر fetch مع التوكن، لأن <a href> لا يرسل Authorization.
  const res = await fetch(`${API_URL}${path}`, { headers: await headers(undefined, true) })
    .catch(() => { throw new ApiError(0, "network"); });
  if (!res.ok) throw await errorFromResponse(res);
  const cd = res.headers.get("content-disposition") || "";
  const m = /filename\*?=(?:UTF-8'')?"?([^";]+)"?/i.exec(cd);
  const name = m ? decodeURIComponent(m[1].trim()) : fallbackName;
  const blob = await res.blob();
  const url = URL.createObjectURL(blob);
  const a = document.createElement("a");
  a.href = url;
  a.download = name;
  document.body.appendChild(a);
  a.click();
  a.remove();
  setTimeout(() => URL.revokeObjectURL(url), 4000);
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
