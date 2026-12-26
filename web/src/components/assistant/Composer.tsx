"use client";
import { useRef, useState } from "react";
import clsx from "clsx";
import { ArrowUp, Mic, MicOff, Plus, Square } from "lucide-react";
import { useLocale, useTx } from "@/i18n";
import { useSession } from "@/components/app/session";
import { ACCEPT, type Attached } from "@/components/attachments/attach";
import { FileTray } from "@/components/attachments/FileTray";
import { useAssistant } from "./store";

type Offer = { en: string; ar: string; min?: "accountant" };
const COMMANDS: (Offer & { cmd: string })[] = [
  { cmd: "/report", en: "This week's summary", ar: "ملخص الأسبوع", min: "accountant" },
  { cmd: "/leaks", en: "Where am I losing money?", ar: "وين عم أخسر مصاري؟", min: "accountant" },
  { cmd: "/forecast ", en: "Forecast a product", ar: "توقّع طلب صنف", min: "accountant" },
  { cmd: "/reorder", en: "What should I order now?", ar: "شو لازم أطلب هلأ؟", min: "accountant" },
  { cmd: "/clean", en: "Upload & clean a file", ar: "ارفع ملف ونظّفه", min: "accountant" },
  { cmd: "/goto ", en: "Open a screen", ar: "افتح شاشة" },
  { cmd: "/help", en: "Show commands", ar: "اعرض الأوامر" },
];

export function Composer({ value, onChange, onSend, inputRef, files, reading, onFiles, onDrop }: {
  value: string; onChange: (v: string) => void; onSend: () => void; inputRef: React.RefObject<HTMLTextAreaElement | null>;
  files: Attached[]; reading: boolean; onFiles: (list: File[]) => void; onDrop: (id: string) => void;
}) {
  const tx = useTx();
  const locale = useLocale();
  const busy = useAssistant((s) => s.busy);
  const stop = useAssistant((s) => s.stop);
  const { can } = useSession();
  const [listening, setListening] = useState(false);
  const recRef = useRef<any>(null);
  const pickRef = useRef<HTMLInputElement>(null);
  const showCmds = value.startsWith("/") && !value.includes(" ");
  const cmds = COMMANDS.filter((c) => (!c.min || can(c.min)) && c.cmd.startsWith(value.trim() || "/"));

  function toggleVoice() {
    const SR = (window as any).SpeechRecognition || (window as any).webkitSpeechRecognition;
    if (!SR) { alert(tx("Voice input isn't supported in this browser (try Chrome or Edge).", "الإدخال الصوتي مش مدعوم بهالمتصفح (جرّب كروم أو إيدج).")); return; }
    if (listening) { recRef.current?.stop(); return; }
    const rec = new SR();
    rec.lang = locale === "ar" ? "ar-JO" : "en-US";
    rec.interimResults = true;
    rec.onresult = (ev: any) => onChange(Array.from(ev.results).map((r: any) => r[0].transcript).join(""));
    rec.onend = () => setListening(false);
    rec.start();
    recRef.current = rec;
    setListening(true);
  }

  return (
    <div className="shrink-0 px-4 pb-4 sm:px-6">
      <div className="relative mx-auto w-full max-w-3xl">
        {showCmds && cmds.length > 0 && (
          <div className="idrak-rise absolute bottom-full start-0 end-0 mb-2 overflow-hidden rounded-2xl border border-line bg-paper p-1.5 shadow-[var(--shadow-lift)]">
            {cmds.map((c) => (
              <button key={c.cmd} onClick={() => { onChange(c.cmd); inputRef.current?.focus(); }}
                className="flex w-full items-center gap-3 rounded-xl px-3 py-2 text-start text-[13px] hover:bg-sand">
                <span className="num w-24 text-terra" dir="ltr">{c.cmd.trim()}</span><span className="text-ink-2">{tx(c.en, c.ar)}</span>
              </button>
            ))}
          </div>
        )}
        <div className={clsx("rounded-[28px] border border-line bg-[#FFFCF7] p-2 shadow-[var(--shadow-lift)] transition",
          !busy && "focus-within:border-sand-2 focus-within:ring-4 focus-within:ring-ink/[0.04]")}>
          <FileTray files={files} reading={reading} onDrop={onDrop} className="mb-2 px-1 pt-1" />
          <div className="flex items-end gap-1.5 sm:gap-2">
          <button type="button" onClick={() => pickRef.current?.click()} data-basira="chat-attach"
            aria-label={tx("Add files or photos", "أضف ملفات أو صور")} title={tx("Add files or photos", "أضف ملفات أو صور")}
            className="grid size-10 shrink-0 place-items-center rounded-full border border-line text-ink-2 transition hover:border-terra/40 hover:bg-sand hover:text-ink">
            <Plus size={20} />
          </button>
          <input ref={pickRef} type="file" multiple accept={ACCEPT} className="hidden" data-testid="chat-files"
            onChange={(e) => { onFiles([...(e.target.files || [])]); e.target.value = ""; }} />
          <textarea ref={inputRef} value={value} rows={1}
            onChange={(e) => onChange(e.target.value)}
            onKeyDown={(e) => {
              if (e.key === "Enter" && !e.shiftKey) {
                e.preventDefault();
                if (showCmds && cmds[0] && value.trim() !== cmds[0].cmd.trim()) { onChange(cmds[0].cmd); return; }
                onSend();
              }
              if (e.key === "Tab" && showCmds && cmds[0]) { e.preventDefault(); onChange(cmds[0].cmd); }
            }}
            onPaste={(e) => { if (e.clipboardData.files.length) { e.preventDefault(); onFiles([...e.clipboardData.files]); } }}
            placeholder={listening ? tx("Listening…", "عم يسمعك…") : tx("Ask about your shop…", "اسأل عن شغلك…")}
            className="max-h-40 min-h-[26px] flex-1 resize-none self-center bg-transparent py-1.5 text-[15px] text-ink outline-none placeholder:text-ink-3"
            style={{ fieldSizing: "content" } as React.CSSProperties} />
          <button onClick={toggleVoice} title={tx("Speak", "تحدّث")}
            className={clsx("grid size-10 shrink-0 place-items-center rounded-full transition", listening ? "bg-terra-soft text-terra" : "text-ink-3 hover:bg-sand hover:text-ink")}>
            {listening ? <MicOff size={18} /> : <Mic size={18} />}
          </button>
          {busy ? (
            <button onClick={() => stop(tx("Stopped", "تم الإيقاف"))} title={tx("Stop (Esc)", "إيقاف (Esc)")}
              className="grid size-10 shrink-0 place-items-center rounded-full bg-ink text-paper transition hover:bg-terra">
              <Square size={13} fill="currentColor" />
            </button>
          ) : (
            <button onClick={onSend} disabled={reading || (!value.trim() && !files.length)} title="Enter" aria-label={tx("Send", "ابعث")}
              className="grid size-10 shrink-0 place-items-center rounded-full bg-terra text-paper transition hover:bg-terra-2 disabled:bg-[#EAE5DD] disabled:text-ink-3">
              <ArrowUp size={18} />
            </button>
          )}
          </div>
        </div>
      </div>
    </div>
  );
}
