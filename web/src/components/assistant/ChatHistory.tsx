"use client";
import { useEffect, useState } from "react";
import clsx from "clsx";
import { History, MessageSquarePlus, Trash2 } from "lucide-react";
import { useLocale, useTx } from "@/i18n";
import { api } from "@/lib/api";
import { timeAgo } from "@/lib/format";
import { Pager } from "@/components/app/kit";
import { Modal } from "@/components/ui/Modal";
import { useAssistant, type SessionRow } from "./store";

const CHATS = 15;
const PILL = "flex h-10 min-w-10 items-center justify-center gap-1.5 whitespace-nowrap rounded-full border border-line bg-[#FFFCF7] px-2.5 text-[13px] text-ink-2 transition hover:border-sand-2 hover:text-ink disabled:opacity-50 sm:px-3.5";

export default function ChatHistory() {
  const tx = useTx();
  const [open, setOpen] = useState(false);
  const started = useAssistant((s) => s.msgs.length > 0);
  const busy = useAssistant((s) => s.busy);
  const reset = useAssistant((s) => s.reset);
  return (
    <>
      {started && (
        <button type="button" onClick={reset} disabled={busy} className={PILL} aria-label={tx("New chat", "محادثة جديدة")} title={tx("New chat", "محادثة جديدة")}>
          <MessageSquarePlus size={16} /><span className="hidden sm:inline">{tx("New chat", "محادثة جديدة")}</span>
        </button>
      )}
      <button type="button" onClick={() => setOpen(true)} className={PILL} data-basira="chat-history" aria-label={tx("Chat history", "سجل المحادثات")} title={tx("Chat history", "سجل المحادثات")}>
        <History size={16} /><span className="hidden sm:inline">{tx("History", "السجل")}</span>
      </button>
      <HistoryDialog open={open} onOpenChange={setOpen} />
    </>
  );
}

function HistoryDialog({ open, onOpenChange }: { open: boolean; onOpenChange: (o: boolean) => void }) {
  const tx = useTx();
  return (
    <Modal open={open} onOpenChange={onOpenChange} title={tx("Chat history", "سجل المحادثات")} bodyClass="px-3" className="sm:h-[600px]">
      <Chats onDone={() => onOpenChange(false)} />
    </Modal>
  );
}

function Chats({ onDone }: { onDone: () => void }) {
  const tx = useTx();
  const locale = useLocale();
  const version = useAssistant((s) => s.historyVersion);
  const current = useAssistant((s) => s.sessionId);
  const busy = useAssistant((s) => s.busy);
  const load = useAssistant((s) => s.load);
  const reset = useAssistant((s) => s.reset);
  const [rows, setRows] = useState<SessionRow[] | null>(null);
  const [total, setTotal] = useState(0);
  const [offset, setOffset] = useState(0);
  const [failed, setFailed] = useState(false);
  const [gone, setGone] = useState<string[]>([]);

  useEffect(() => {
    let live = true;
    api<{ total: number; items: SessionRow[] }>(`/assistant/sessions?limit=${CHATS}&offset=${offset}`).then((r) => { if (live) { setRows(r.items); setTotal(r.total); setFailed(false); } }).catch(() => { if (live) { setRows([]); setFailed(true); } });
    return () => { live = false; };
  }, [version, offset]);

  const remove = async (id: string) => {
    setGone((g) => [...g, id]);
    if (id === current) reset();
    await api(`/assistant/sessions/${id}`, { method: "DELETE" }).catch(() => setGone((g) => g.filter((x) => x !== id)));
  };
  const list = (rows || []).filter((r) => !gone.includes(r.id));

  return (
    <>
      <button type="button" onClick={() => { reset(); onDone(); }} disabled={busy}
        className="sticky top-0 z-10 mb-2 flex h-11 w-full items-center justify-center gap-2 rounded-xl bg-ink text-[14px] text-paper transition hover:bg-terra disabled:opacity-50">
        <MessageSquarePlus size={17} />{tx("New chat", "محادثة جديدة")}
      </button>
      {!rows && [0, 1, 2, 3, 4].map((i) => <div key={i} className="mx-1 my-2 h-11 animate-pulse rounded-xl bg-sand/70" />)}
      {rows && !list.length && (
        <p className="px-3 py-10 text-center text-[13.5px] text-ink-3">
          {failed ? tx("Couldn't load your chats. Close this and try again.", "ما قدرنا نحمّل محادثاتك. سكّرها وجرّب مرة ثانية.") : tx("Your chats will show up here.", "محادثاتك رح تظهر هون.")}
        </p>
      )}
      {list.map((r) => (
        <div key={r.id} className={clsx("group flex items-center rounded-xl transition", r.id === current ? "bg-sand" : "hover:bg-sand/60")}>
          <button type="button" onClick={() => { void load(r.id); onDone(); }} disabled={busy} className="min-w-0 flex-1 px-3 py-2.5 text-start disabled:opacity-60">
            <span className="block truncate text-[14px] text-ink"><bdi>{r.title}</bdi></span>
            <span className="block text-[11.5px] text-ink-3">{timeAgo(r.updated_at, locale === "ar" ? "ar" : "en")}</span>
          </button>
          <button type="button" onClick={() => void remove(r.id)} aria-label={tx("Delete this chat", "احذف هالمحادثة")} title={tx("Delete", "احذف")}
            className="me-1.5 grid size-9 shrink-0 place-items-center rounded-full text-ink-3 transition hover:bg-paper hover:text-danger">
            <Trash2 size={15} />
          </button>
        </div>
      ))}
      <Pager total={total} offset={offset} size={CHATS} onChange={setOffset} className="mt-2 px-2" />
    </>
  );
}
