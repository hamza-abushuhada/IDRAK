"use client";
import { Check, ShoppingBag } from "lucide-react";
import { useTx } from "@/i18n";
import { WhatsAppIcon } from "@/components/app/WhatsApp";

export type Kind = "pos" | "store" | "whatsapp";

const bar = (w: number, tone = "bg-sand-2") => <span className={`block h-1.5 rounded-full ${tone}`} style={{ width: `${w}%` }} />;

function Till() {
  return (
    <div className="relative h-[116px] w-[132px]">
      <div className="absolute inset-x-6 top-0 h-[74px] overflow-hidden">
        <div className="idrak-receipt space-y-2 rounded-t-md border border-line bg-white px-3 pb-3 pt-3">{bar(80)}{bar(55)}{bar(68)}{bar(40, "bg-terra")}</div>
      </div>
      <div className="absolute inset-x-0 bottom-0 h-[46px] rounded-xl bg-terra shadow-[var(--shadow-paper)]">
        <span className="absolute inset-x-5 top-0 h-1.5 rounded-b bg-ink/50" />
        <span className="absolute bottom-3 start-4 grid grid-cols-3 gap-1">{[0, 1, 2, 3, 4, 5].map((i) => <i key={i} className="size-2 rounded-[3px] bg-paper/70" />)}</span>
        <span className="absolute bottom-3 end-4 h-5 w-9 rounded bg-saffron-soft" />
      </div>
    </div>
  );
}

function Shop() {
  return (
    <div className="relative h-[116px] w-[150px] overflow-hidden rounded-xl border border-line bg-white shadow-[var(--shadow-paper)]">
      <div className="flex h-6 items-center gap-1 bg-sky px-2.5">{[0, 1, 2].map((i) => <i key={i} className="size-1.5 rounded-full bg-paper/70" />)}</div>
      <div className="grid grid-cols-3 gap-2 p-2.5">
        {["bg-saffron-soft", "bg-terra-soft", "bg-olive-soft", "bg-olive-soft", "bg-saffron-soft", "bg-terra-soft"].map((t, i) => (
          <span key={i} className={`h-8 rounded-md ${t} ${i === 1 ? "idrak-pick" : ""}`} />
        ))}
      </div>
      <span className="absolute bottom-2 end-2 grid size-9 place-items-center rounded-full bg-sky text-paper shadow-[var(--shadow-paper)]"><ShoppingBag size={16} />
        <i className="idrak-badge absolute -end-1 -top-1 size-3.5 rounded-full border-2 border-white bg-terra" />
      </span>
    </div>
  );
}

function Chat() {
  const tx = useTx();
  const lines = [tx("2 kg tomatoes", "بندورة 2 كيلو"), tx("1 bread", "خبز 1")];
  return (
    <div className="flex h-[122px] w-[178px] flex-col justify-end gap-2">
      <p className="idrak-say self-start rounded-2xl rounded-es-sm bg-olive px-3 py-2 text-start text-[11.5px] leading-snug text-paper">{tx("Hi, 2 kilos of tomatoes and a bread please", "مرحبا، بدي 2 كيلو بندورة وربطة خبز")}</p>
      <div className="idrak-say self-end rounded-xl border border-line bg-white px-3 py-2 shadow-[var(--shadow-paper)]" style={{ animationDelay: "1.1s" }}>
        {lines.map((l, i) => (
          <p key={l} className="idrak-say flex items-center gap-1.5 text-[11.5px] leading-5 text-ink" style={{ animationDelay: `${1.5 + i * 0.35}s` }}>
            <Check size={11} strokeWidth={3} className="text-olive" />{l}
          </p>
        ))}
      </div>
    </div>
  );
}

export default function ConnectChoices({ onPick, linked }: { onPick: (k: Kind) => void; linked?: Partial<Record<Kind, string>> }) {
  const tx = useTx();
  const cards = [
    { k: "pos" as const, title: tx("Cashier (POS)", "الكاشير (POS)"), text: tx("Reads your cashier's invoice folder", "بيقرأ مجلد فواتير الكاشير"), scene: <Till />, back: "bg-terra-soft/60", edge: "hover:border-terra/60" },
    { k: "store" as const, title: tx("Online store", "المتجر الإلكتروني"), text: tx("Orders from your website", "طلبات موقعك"), scene: <Shop />, back: "bg-[#DCE7EA]", edge: "hover:border-sky/60" },
    { k: "whatsapp" as const, title: tx("WhatsApp", "واتساب"), text: tx("Idrak turns messages into orders", "إدراك بيحوّل الرسائل لطلبات"), scene: <Chat />, back: "bg-olive-soft", edge: "hover:border-olive/60" },
  ];
  return (
    <div data-basira="connect-new" className="grid gap-4 md:grid-cols-3">
      {cards.map((c, i) => (
        <button key={c.k} type="button" onClick={() => onPick(c.k)} data-basira={`connect-${c.k}`} style={{ animationDelay: `${i * 70}ms` }}
          className={`idrak-rise group overflow-hidden rounded-3xl border border-line bg-[#FFFCF7] text-start outline-none transition-[border-color,box-shadow] duration-300 hover:shadow-[var(--shadow-lift)] focus-visible:ring-2 focus-visible:ring-terra/30 ${c.edge}`}>
          <span aria-hidden className={`flex h-[176px] items-center justify-center ${c.back}`}><span className="transition-transform duration-500 group-hover:scale-[1.05]">{c.scene}</span></span>
          <span className="block px-5 py-4">
            <span className="flex items-center gap-2 font-serif text-[18px] text-ink">{c.k === "whatsapp" && <WhatsAppIcon size={17} className="text-olive" />}{c.title}</span>
            <span className="mt-0.5 block text-[13px] text-ink-3">{c.text}</span>
            {linked?.[c.k] && <span className="mt-2 inline-flex items-center gap-1 text-[12.5px] font-medium text-olive"><Check size={13} strokeWidth={3} />{linked[c.k]}</span>}
          </span>
        </button>
      ))}
    </div>
  );
}
