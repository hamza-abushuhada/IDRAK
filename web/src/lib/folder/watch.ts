import { api, ApiError } from "@/lib/api";
import { content, look, MOST_BYTES, type Found } from "./files";
import { saveFolder, type SavedFolder } from "./saved";

export type Progress = { state: "looking" | "reading" | "waiting" | "missing" | "offline"; left: number; tooLarge: string[] };
type Outcome = { name: string; status: "read" | "problem" | "later" | "more"; new?: number; updated?: number };
type Report = (p: Progress) => void;

const EVERY = 60_000;
const SETTLED = 20_000;
const TRY_LATER = 15 * 60_000;
const ASK_AT_ONCE = 1000;
const FILES_AT_ONCE = 4;

const mark = (f: Found) => `${f.size}:${f.modified}`;
const settling = (f: Found) => Math.abs(Date.now() - f.modified) <= SETTLED;
const described = (f: Found) => ({ name: f.name, size: f.size, modified: new Date(f.modified).toISOString() });

const pause = (ms: number, signal: AbortSignal) => new Promise<void>((ok) => {
  const end = () => { clearTimeout(timer); signal.removeEventListener("abort", end); ok(); };
  const timer = setTimeout(end, ms);
  signal.addEventListener("abort", end, { once: true });
});

async function unread(saved: SavedFolder, files: Found[], later: Map<string, number>, signal: AbortSignal): Promise<Found[]> {
  const now = Date.now();
  const unknown = files.filter((f) => saved.read[f.name] !== mark(f) && !settling(f) && (later.get(f.name) ?? 0) < now);
  const out: Found[] = [];
  for (let i = 0; i < unknown.length; i += ASK_AT_ONCE) {
    const part = unknown.slice(i, i + ASK_AT_ONCE);
    const { send } = await api<{ send: string[] }>(`/integrations/folder/${saved.id}/check`, { method: "POST", json: { files: part.map(described) }, signal });
    const wanted = new Set(send);
    out.push(...part.filter((f) => wanted.has(f.name)));
  }
  return out;
}

async function send(saved: SavedFolder, files: Found[], signal: AbortSignal, settled: (o: Outcome, f: Found) => void): Promise<void> {
  const waiting = [...files];
  while (waiting.length && !signal.aborted) {
    const batch: { found: Found; data: string }[] = [];
    let room = MOST_BYTES;
    while (waiting.length && batch.length < FILES_AT_ONCE) {
      const { data, bytes } = await content(waiting[0]).catch(() => ({ data: "", bytes: 0 }));
      if (batch.length && bytes > room) break;
      const found = waiting.shift()!;
      if (!data) continue;
      batch.push({ found, data });
      room -= bytes;
    }
    if (!batch.length) continue;
    const { files: done } = await api<{ files: Outcome[] }>(`/integrations/folder/${saved.id}/files`, {
      method: "POST", json: { files: batch.map(({ found, data }) => ({ ...described(found), data })) }, signal,
    });
    for (const o of done) {
      const found = batch.find((b) => b.found.name === o.name)!.found;
      if (o.status === "more") waiting.unshift(found);
      settled(o, found);
    }
  }
}

export async function watchFolder(saved: SavedFolder, signal: AbortSignal, report: Report, arrived: () => void): Promise<void> {
  const later = new Map<string, number>();
  let tooLarge: string[] = [];
  while (!signal.aborted) {
    const began = Date.now();
    let rest = EVERY;
    try {
      const seen = await look(saved.handle, signal);
      tooLarge = seen.tooLarge;
      if (seen.invoices.some(settling)) rest = SETTLED;
      const files = await unread(saved, seen.invoices, later, signal);
      let left = files.length;
      if (left) report({ state: "reading", left, tooLarge });
      await send(saved, files, signal, (o, found) => {
        if (o.status === "later") later.set(o.name, Date.now() + TRY_LATER);
        if (o.status === "read") saved.read[o.name] = mark(found);
        if (o.status !== "more") left -= 1;
        if (o.new || o.updated) arrived();
        report({ state: "reading", left, tooLarge });
      });
      if (files.length) await saveFolder(saved);
      report({ state: "waiting", left: later.size, tooLarge });
    } catch (e) {
      if (signal.aborted) return;
      if (e instanceof ApiError && (e.status === 404 || e.status === 409)) return;
      report({ state: e instanceof DOMException ? "missing" : "offline", left: 0, tooLarge });
    }
    await pause(Math.max(rest, 20 * (Date.now() - began)), signal);
  }
}
