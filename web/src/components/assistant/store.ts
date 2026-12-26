"use client";
import { create } from "zustand";
import { streamApi, api, ApiError } from "@/lib/api";
import { stillWith, type Attached, type FileKind } from "@/components/attachments/attach";

type ToolLine = { id: string; name: string; label: string; args?: Record<string, unknown>; sql?: string | null; summary?: string; ok?: boolean; done?: boolean };
export type ChartSpec = { type: "bar" | "line" | "pie"; title: string; labels: string[]; series: { name: string; values: number[] }[] };
export type Spot = { target: string; message: string };
type Draft = { supplier_id: string | null; supplier: string; items: { product_id: string; product: string; product_ar?: string; quantity: number }[]; note?: string };
export type Block =
  | { kind: "text"; text: string }
  | { kind: "tool"; tool: ToolLine }
  | { kind: "chart"; spec: ChartSpec }
  | { kind: "nav"; path: string; spot?: Spot }
  | { kind: "highlight"; target: string; message: string }
  | { kind: "draft"; draft: Draft }
  | { kind: "refused" }
  | { kind: "error"; text: string };
export type SentFile = { name: string; kind: FileKind; preview?: string };
export type Msg = { id: string; role: "user" | "assistant"; text?: string; files?: SentFile[]; blocks: Block[]; streaming?: boolean };
export type SessionRow = { id: string; title: string; created_at: string; updated_at: string };

type Ev = Record<string, any>;
type SendOpts = { locale: string; thinking: string; network: string; files?: Attached[] };

type S = {
  msgs: Msg[];
  sessionId: string | null;
  shared: Attached[];
  busy: boolean;
  status: string | null;
  startedAt: number | null;
  historyVersion: number;
  reset: () => void;
  forget: () => void;
  send: (q: string, opts: SendOpts) => Promise<void>;
  stop: (label: string) => void;
  load: (id: string) => Promise<void>;
};

const uid = () => Math.random().toString(36).slice(2);
let abort: AbortController | null = null;

function addEvent(blocks: Block[], e: Ev): Block[] {
  const out = [...blocks];
  const last = out[out.length - 1];
  switch (e.type) {
    case "text":
      if (last && last.kind === "text") out[out.length - 1] = { kind: "text", text: last.text + e.delta };
      else out.push({ kind: "text", text: e.delta });
      return out;
    case "tool_start":
      out.push({ kind: "tool", tool: { id: e.id, name: e.name, label: e.label, args: e.args, sql: e.sql } });
      return out;
    case "tool_end":
      return out.map((b) => (b.kind === "tool" && b.tool.id === e.id ? { kind: "tool", tool: { ...b.tool, summary: e.summary, ok: e.ok, done: true } } : b));
    case "navigate":
      out.push({ kind: "nav", path: e.path });
      return out;
    case "highlight": {
      for (let i = out.length - 1; i >= 0; i--) {
        const b = out[i];
        if (b.kind === "nav" && !b.spot) { out[i] = { ...b, spot: { target: e.target, message: e.message } }; return out; }
      }
      out.push({ kind: "highlight", target: e.target, message: e.message });
      return out;
    }
    case "chart":
      out.push({ kind: "chart", spec: e.spec });
      return out;
    case "email_draft":
      out.push({ kind: "draft", draft: e.draft });
      return out;
    case "refused":
      out.push({ kind: "refused" });
      return out;
    case "error":
      out.push({ kind: "error", text: e.text });
      return out;
  }
  return out;
}

export const useAssistant = create<S>((set, get) => {
  const updateLast = (fn: (m: Msg) => Msg) => set((s) => ({ msgs: s.msgs.map((m, i) => (i === s.msgs.length - 1 ? fn(m) : m)) }));
  return {
    msgs: [],
    sessionId: null,
    shared: [],
    busy: false,
    status: null,
    startedAt: null,
    historyVersion: 0,
    reset: () => { if (!get().busy) set({ msgs: [], sessionId: null, shared: [] }); },
    forget: () => { abort?.abort(); set({ msgs: [], sessionId: null, shared: [] }); },
    async send(text, { locale, thinking, network, files = [] }) {
      const q = text.trim();
      if (!q || get().busy) return;
      const earlier = stillWith(get().shared, files);
      set((s) => ({
        busy: true, status: thinking, startedAt: Date.now(), shared: [...earlier, ...files],
        msgs: [...s.msgs, { id: uid(), role: "user", text: q, blocks: [], files: files.map(({ name, kind, preview }) => ({ name, kind, preview })) }, { id: uid(), role: "assistant", blocks: [], streaming: true }],
      }));
      const ctrl = new AbortController();
      abort = ctrl;
      try {
        await streamApi("/assistant/chat", { message: q, session_id: get().sessionId, locale, page: { path: "/app/assistant", elements: [] },
          files: [...earlier.map((f) => ({ name: f.name, data: f.data, earlier: true })), ...files.map((f) => ({ name: f.name, data: f.data }))] }, (e: Ev) => {
          if (e.type === "session") { set((s) => ({ sessionId: e.id, historyVersion: s.historyVersion + 1 })); return; }
          if (e.type === "status") { set({ status: e.text }); return; }
          if (e.type === "done") return;
          if (e.type === "text") set({ status: null });
          if (e.type === "tool_start") set({ status: e.label });
          if (e.type === "tool_end") set({ status: thinking });
          updateLast((m) => ({ ...m, blocks: addEvent(m.blocks, e) }));
        }, ctrl.signal);
      } catch (err) {
        if ((err as Error).name !== "AbortError") {
          const msg = err instanceof ApiError && err.message === "network" ? network : String((err as Error).message);
          updateLast((m) => ({ ...m, blocks: addEvent(m.blocks, { type: "error", text: msg }) }));
        }
      } finally {
        updateLast((m) => ({ ...m, streaming: false }));
        set((s) => ({ busy: false, status: null, startedAt: null, historyVersion: s.historyVersion + 1 }));
        abort = null;
      }
    },
    stop(label) {
      if (!abort) return;
      abort.abort();
      updateLast((m) => ({ ...m, blocks: addEvent(m.blocks, { type: "error", text: label }) }));
    },
    async load(id) {
      if (get().busy) return;
      const rows = await api<{ role: "user" | "assistant"; content: string; events: Ev[] | null }[]>(`/assistant/sessions/${id}`);
      const msgs: Msg[] = rows.map((r) => {
        if (r.role === "user") return { id: uid(), role: "user", text: r.content, blocks: [], files: (r.events || []).flatMap((e) => (e.type === "files" ? (e.files as SentFile[]) : [])) };
        let blocks: Block[] = [];
        for (const e of r.events || []) if (e.type !== "text") blocks = addEvent(blocks, e);
        if (r.content) blocks.push({ kind: "text", text: r.content });
        return { id: uid(), role: "assistant", blocks };
      });
      set({ msgs, sessionId: id, shared: [] });
    },
  };
});
