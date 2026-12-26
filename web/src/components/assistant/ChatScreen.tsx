"use client";
import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { FileText } from "lucide-react";
import { useLocale, useTx } from "@/i18n";
import { useSession } from "@/components/app/session";
import { FILE_ICON } from "@/components/attachments/FileTray";
import { useAttachments } from "@/components/attachments/useAttachments";
import { useAssistant, type SentFile } from "./store";
import { AssistantTurn } from "@/components/assistant/AssistantTurn";
import { Composer } from "@/components/assistant/Composer";

export default function ChatScreen() {
  const tx = useTx();
  const locale = useLocale();
  const ar = locale === "ar";
  const { me } = useSession();
  const msgs = useAssistant((s) => s.msgs);
  const send = useAssistant((s) => s.send);
  const stop = useAssistant((s) => s.stop);
  const [input, setInput] = useState("");
  const [over, setOver] = useState(false);
  const scrollRef = useRef<HTMLDivElement>(null);
  const inputRef = useRef<HTMLTextAreaElement>(null);
  const stick = useRef(true);
  const focusInput = useCallback(() => inputRef.current?.focus(), []);
  const { files, reading, add, drop, take } = useAttachments(focusInput);

  const opts = useMemo(() => ({
    locale,
    thinking: tx("Thinking", "عم يفكّر"),
    network: tx("Can't reach the Idrak server.", "ما قدرنا نوصل لسيرفر إدراك."),
  }), [locale, tx]);

  const submit = useCallback((text: string) => {
    if ((!text.trim() && !files.length) || reading || useAssistant.getState().busy) return;
    setInput("");
    const sending = take();
    stick.current = true;
    send(text.trim() || tx("Read this and tell me what matters.", "اقرأ هاد واحكيلي أهم إشي فيه."), { ...opts, files: sending });
  }, [send, opts, files.length, reading, take, tx]);

  useEffect(() => { if (window.matchMedia("(pointer: fine)").matches) inputRef.current?.focus(); }, []);

  useEffect(() => {
    const el = scrollRef.current;
    if (!el) return;
    if (msgs.length === 0) el.scrollTo({ top: 0 });
    else if (stick.current) el.scrollTo({ top: el.scrollHeight, behavior: "smooth" });
  }, [msgs]);

  useEffect(() => {
    const onKey = (e: KeyboardEvent) => { if (e.key === "Escape" && useAssistant.getState().busy) stop(tx("Stopped", "تم الإيقاف")); };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [stop, tx]);

  const onScroll = () => {
    const el = scrollRef.current;
    if (el) stick.current = el.scrollHeight - el.scrollTop - el.clientHeight < 120;
  };

  const firstName = (me?.full_name || "").split(" ")[0];
  const empty = msgs.length === 0;

  return (
    <section className="relative flex min-h-0 flex-1 flex-col bg-paper" dir={ar ? "rtl" : "ltr"}
      onDragOver={(e) => { if (e.dataTransfer.types.includes("Files")) { e.preventDefault(); setOver(true); } }}
      onDragLeave={(e) => { if (!e.currentTarget.contains(e.relatedTarget as Node | null)) setOver(false); }}
      onDrop={(e) => { if (e.dataTransfer.files.length) { e.preventDefault(); void add([...e.dataTransfer.files]); } setOver(false); }}>
      {over && <div className="idrak-fade pointer-events-none absolute inset-3 z-20 grid place-items-center rounded-3xl border-2 border-dashed border-terra/50 bg-paper/90 font-serif text-[20px] text-ink">{tx("Drop your files here", "اترك ملفاتك هون")}</div>}
      <div ref={scrollRef} onScroll={onScroll} className="min-h-0 flex-1 overflow-y-auto">
        {empty ? (
          <Welcome name={firstName} />
        ) : (
          <div className="mx-auto w-full max-w-3xl px-4 pb-10 pt-4 sm:px-6">
            {msgs.map((m) => (m.role === "user" ? <UserBubble key={m.id} text={m.text || ""} files={m.files} /> : <AssistantTurn key={m.id} m={m} />))}
          </div>
        )}
      </div>

      <Composer value={input} onChange={setInput} onSend={() => submit(input)} inputRef={inputRef} files={files} reading={reading} onFiles={add} onDrop={drop} />
      <div aria-hidden className="min-h-0 shrink basis-0 transition-[flex-grow] duration-500 ease-out motion-reduce:transition-none" style={{ flexGrow: empty ? 1 : 0 }} />
    </section>
  );
}

function Welcome({ name }: { name: string }) {
  const tx = useTx();
  return (
    <div className="mx-auto flex min-h-full w-full max-w-3xl flex-col items-center justify-end px-5 pb-7 pt-6 text-center sm:pb-9">
      <h1 className="idrak-rise font-serif text-[28px] leading-tight text-ink sm:text-[40px]">
        {name ? tx(`Hi ${name}, what do you want to know?`, `أهلين ${name}، شو حابب تعرف؟`) : tx("What do you want to know?", "شو حابب تعرف؟")}
      </h1>
    </div>
  );
}

function UserBubble({ text, files = [] }: { text: string; files?: SentFile[] }) {
  return (
    <div className="idrak-rise mt-6 flex flex-col items-end gap-2 first:mt-2">
      {files.length > 0 && (
        <div className="flex max-w-[85%] flex-wrap items-end justify-end gap-2">
          {files.map((f, i) => {
            const Icon = FILE_ICON[f.kind] || FileText;
            return f.preview ? (
              <img key={i} src={f.preview} alt={f.name} className="max-h-52 max-w-full rounded-2xl border border-line object-cover" />
            ) : (
              <span key={i} className="flex min-w-0 max-w-full items-center gap-2 rounded-2xl border border-line bg-[#FFFCF7] px-3 py-2 text-[13px] text-ink-2">
                <Icon size={16} className="shrink-0 text-terra" /><bdi className="truncate">{f.name}</bdi>
              </span>
            );
          })}
        </div>
      )}
      <div dir="auto" className="max-w-[85%] whitespace-pre-wrap rounded-[20px] rounded-ee-md bg-ink px-4 py-2.5 text-[14.5px] leading-relaxed text-paper">{text}</div>
    </div>
  );
}
