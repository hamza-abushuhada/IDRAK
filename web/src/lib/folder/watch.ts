import { api, ApiError } from "@/lib/api";
import { sendFile } from "@/lib/upload";
import { content, look, MOST_BYTES, type Found } from "./files";
import { saveFolder, type SavedFolder } from "./saved";

export type Progress = { state: "looking" | "reading" | "waiting" | "missing" | "offline"; left: number; tooLarge: string[]; older: number; needManager: string[]; refused: { name: string; why: string }[]; importing?: { name: string; percent: number | null } };
type Outcome = { name: string; status: "read" | "problem" | "later" | "more" | "import"; new?: number; updated?: number };
type Report = (p: Progress) => void;
type Import = { name: string; upload_id: string; entity: string };
type Checked = { files: Found[]; older: number; unfinished: Import[] };

const EVERY = 60_000;
const SETTLED = 20_000;
const TRY_LATER = 15 * 60_000;
const ASK_AT_ONCE = 1000;
const FILES_AT_ONCE = 4;
const ORDER = ["products", "supplier_prices", "purchases", "customers", "sales"];

const place = (entity: string) => (ORDER.indexOf(entity) + ORDER.length + 1) % (ORDER.length + 1);

const mark = (f: Found) => `${f.size}:${f.modified}`;
const settling = (f: Found) => Math.abs(Date.now() - f.modified) <= SETTLED;
const described = (f: Found) => ({ name: f.name, size: f.size, modified: new Date(f.modified).toISOString() });

const pause = (ms: number, signal: AbortSignal) => new Promise<void>((ok) => {
  const end = () => { clearTimeout(timer); signal.removeEventListener("abort", end); ok(); };
  const timer = setTimeout(end, ms);
  signal.addEventListener("abort", end, { once: true });
});

async function unread(saved: SavedFolder, files: Found[], later: Map<string, number>, signal: AbortSignal): Promise<Checked> {
  const now = Date.now();
  const unknown = files.filter((f) => saved.read[f.name] !== mark(f) && !settling(f) && (later.get(f.name) ?? 0) < now);
  const out: Checked = { files: [], older: 0, unfinished: [] };
  for (let i = 0; i < unknown.length; i += ASK_AT_ONCE) {
    const part = unknown.slice(i, i + ASK_AT_ONCE);
    const { send, older = 0, unfinished = [] } = await api<{ send: string[]; older?: number; unfinished?: Import[] }>(`/integrations/folder/${saved.id}/check`, { method: "POST", json: { files: part.map(described) }, signal });
    const wanted = new Set(send);
    out.files.push(...part.filter((f) => wanted.has(f.name)));
    out.older += older;
    out.unfinished = unfinished;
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

async function importAll(saved: SavedFolder, files: Found[], unfinished: Import[], signal: AbortSignal,
  telling: (now: { name: string; percent: number | null }) => void, settled: (name: string, status: string, why?: string) => void): Promise<void> {
  const waiting = [...unfinished];
  for (const found of files) {
    signal.throwIfAborted();
    telling({ name: found.name, percent: 0 });
    try {
      const { id, entity } = await sendFile<{ id: string; entity: string }>(found.file, { onProgress: (percent) => telling({ name: found.name, percent }) });
      await api(`/integrations/folder/${saved.id}/imports`, { method: "POST", json: { ...described(found), upload_id: id }, signal });
      waiting.push({ name: found.name, upload_id: id, entity });
    } catch (e) {
      if (!(e instanceof ApiError) || e.status === 0 || e.status >= 500 || e.status === 401) throw e;
      settled(found.name, "later", e.message);
    }
  }
  waiting.sort((a, b) => place(a.entity) - place(b.entity) || a.name.localeCompare(b.name, "en", { numeric: true }));
  for (const one of waiting) {
    let status = "more";
    while (status === "more") {
      signal.throwIfAborted();
      telling({ name: one.name, percent: null });
      ({ status } = await api<{ status: string }>(`/integrations/folder/${saved.id}/imports/${one.upload_id}`, { method: "POST", signal }));
    }
    settled(one.name, status);
  }
}

export async function watchFolder(saved: SavedFolder, manager: boolean, signal: AbortSignal, report: Report, arrived: () => void): Promise<void> {
  const later = new Map<string, number>();
  const refused = new Map<string, string>();
  let known = { tooLarge: [] as string[], older: 0, needManager: [] as string[], refused: [] as Progress["refused"] };
  while (!signal.aborted) {
    const began = Date.now();
    let looked = 0;
    let rest = EVERY;
    try {
      const seen = await look(saved.handle, signal);
      looked = Date.now() - began;
      if (seen.invoices.some(settling)) rest = SETTLED;
      const { files, older, unfinished } = await unread(saved, seen.invoices, later, signal);
      known = { tooLarge: seen.tooLarge, older, needManager: manager ? [] : files.filter((f) => f.large).map((f) => f.name),
        refused: [...refused].filter(([name]) => seen.invoices.some((f) => f.name === name)).map(([name, why]) => ({ name, why })) };
      const small = files.filter((f) => !f.large);
      const imports = manager ? files.filter((f) => f.large) : [];
      const resume = manager ? unfinished : [];
      let left = small.length + imports.length + resume.length;
      if (left) report({ state: "reading", left, ...known });
      await send(saved, small, signal, (o, found) => {
        if (o.status === "later") later.set(o.name, Date.now() + TRY_LATER);
        if (o.status === "read") saved.read[o.name] = mark(found);
        if (o.status === "import") imports.push(found);
        else if (o.status !== "more") left -= 1;
        if (o.new || o.updated) arrived();
        report({ state: "reading", left, ...known });
      });
      await importAll(saved, imports, resume, signal, (importing) => report({ state: "reading", left, ...known, importing }), (name, status, why) => {
        left -= 1;
        if (why) refused.set(name, why);
        else refused.delete(name);
        known = { ...known, refused: [...refused].map(([n, w]) => ({ name: n, why: w })) };
        if (status === "later") later.set(name, Date.now() + TRY_LATER);
        else arrived();
        const found = seen.invoices.find((f) => f.name === name);
        if (status === "read" && found) saved.read[name] = mark(found);
      });
      if (small.length || imports.length || resume.length) await saveFolder(saved);
      report({ state: "waiting", left: later.size, ...known });
    } catch (e) {
      if (signal.aborted) return;
      if (e instanceof ApiError && (e.status === 404 || e.status === 409)) return;
      report({ state: e instanceof DOMException ? "missing" : "offline", left: 0, ...known });
    }
    await pause(Math.max(rest, 20 * looked), signal);
  }
}
