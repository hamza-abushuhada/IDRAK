"use client";
import { useState } from "react";
import clsx from "clsx";
import { Check, ChevronDown, Plus, Sparkles, UserRound } from "lucide-react";
import { useTx } from "@/i18n";
import { useApiQuery } from "@/lib/useApi";
import { waNumber } from "@/lib/whatsapp";
import { useName } from "@/components/app/kit";
import { Button, Field, Input, Skeleton } from "@/components/ui";
import { Modal } from "@/components/ui/Modal";
import { SearchBox, useDebounced } from "@/components/workspace/common";

export type PickedCustomer = { id: string | null; name: string; phone: string };
type Row = { id: string; full_name: string; full_name_ar: string | null; phone: string | null };

const initial = (name: string) => name.trim().charAt(0).toUpperCase();

export function CustomerPicker({ value, onChange, disabled, fromMessage }: {
  value: PickedCustomer | null; onChange: (c: PickedCustomer | null) => void; disabled?: boolean; fromMessage?: boolean;
}) {
  const tx = useTx();
  const [open, setOpen] = useState(false);
  const pick = (c: PickedCustomer | null) => { onChange(c); setOpen(false); };
  return (
    <>
      <button type="button" disabled={disabled} onClick={() => setOpen(true)} aria-haspopup="dialog" aria-expanded={open} data-basira="choose-customer"
        className="flex min-h-[56px] w-full items-center gap-3 rounded-2xl border border-line bg-[#FFFCF7] px-3 py-2 text-start outline-none transition enabled:hover:border-sand-2 focus-visible:border-terra/50 focus-visible:ring-4 focus-visible:ring-terra/10">
        <span className={clsx("grid size-9 shrink-0 place-items-center rounded-full text-[15px] font-medium", value ? "bg-terra-soft text-terra-2" : "bg-sand/70 text-ink-3")}>
          {value ? initial(value.name || value.phone) : fromMessage ? <Sparkles size={16} /> : <UserRound size={17} />}
        </span>
        <span className="min-w-0 flex-1">
          <span className={clsx("block truncate text-[14.5px]", value ? "font-medium text-ink" : "text-ink-2")}>
            {value ? <bdi>{value.name || value.phone}</bdi> : fromMessage ? tx("Find the customer from the message", "لاقي الزبون من الرسالة") : tx("Choose the customer", "اختار الزبون")}
          </span>
          {value?.phone && value.name && <span className="num block text-[12.5px] text-ink-3" dir="ltr"><span className="block text-start rtl:text-end">{value.phone}</span></span>}
        </span>
        {value && !value.id && <span className="shrink-0 rounded-full bg-olive-soft px-2.5 py-0.5 text-[11.5px] font-medium text-olive">{tx("New", "جديد")}</span>}
        {!disabled && <ChevronDown size={16} className="shrink-0 text-ink-3" />}
      </button>
      <Modal open={open} onOpenChange={setOpen} title={tx("Customer", "الزبون")} className="sm:max-w-[480px]">
        <Choices value={value} pick={pick} fromMessage={fromMessage} />
      </Modal>
    </>
  );
}

function Choices({ value, pick, fromMessage }: { value: PickedCustomer | null; pick: (c: PickedCustomer | null) => void; fromMessage?: boolean }) {
  const tx = useTx();
  const nm = useName();
  const [text, setText] = useState("");
  const [adding, setAdding] = useState(false);
  const q = useDebounced(text.trim(), 250);
  const { data, isFetching, error, refetch } = useApiQuery<{ items: Row[] }>(`/ws/customers?limit=20${q ? `&q=${encodeURIComponent(q)}` : ""}`, { placeholderData: (p) => p });
  if (adding) return <NewCustomer start={text.trim()} onBack={() => setAdding(false)} onAdd={(name, phone) => pick({ id: null, name, phone })} />;
  const row = "flex min-h-[52px] w-full items-center gap-3 rounded-xl px-2.5 py-2 text-start outline-none transition hover:bg-sand focus-visible:bg-sand";
  return (
    <div className="space-y-3">
      <SearchBox autoFocus value={text} onChange={setText} placeholder={tx("Name or phone…", "اسم أو رقم…")} />
      <div className="grid gap-1">
        {fromMessage && (
          <button type="button" onClick={() => pick(null)} className={row}>
            <span className="grid size-9 shrink-0 place-items-center rounded-full bg-saffron-soft text-saffron"><Sparkles size={16} /></span>
            <span className="flex-1 text-[14.5px] text-ink">{tx("Find them from the message", "لاقيه من الرسالة")}</span>
            {!value && <Check size={17} className="text-terra" />}
          </button>
        )}
        <button type="button" onClick={() => setAdding(true)} className={row}>
          <span className="grid size-9 shrink-0 place-items-center rounded-full bg-olive-soft text-olive"><Plus size={17} /></span>
          <span className="flex-1 text-[14.5px] text-ink">{tx("New customer", "زبون جديد")}</span>
        </button>
      </div>
      <ul className={clsx("max-h-[320px] overflow-y-auto overscroll-contain border-t border-line pt-2 transition-opacity", isFetching && "opacity-60")}>
        {!data && error && (
          <li className="p-2 text-[13.5px] text-ink-3">
            {tx("Couldn't load your customers.", "ما قدرنا نحمّل زبائنك.")}{" "}
            <button type="button" onClick={() => refetch()} className="text-terra underline">{tx("Try again", "جرّب مرة ثانية")}</button>
          </li>
        )}
        {!data && !error && [0, 1, 2, 3].map((i) => <li key={i} className="p-1.5"><Skeleton className="h-10" /></li>)}
        {data?.items.map((c) => (
          <li key={c.id}>
            <button type="button" onClick={() => pick({ id: c.id, name: nm(c.full_name, c.full_name_ar), phone: c.phone || "" })} className={row}>
              <span className="grid size-9 shrink-0 place-items-center rounded-full bg-sand text-[15px] font-medium text-ink-2">{initial(nm(c.full_name, c.full_name_ar))}</span>
              <span className="min-w-0 flex-1">
                <span className="block truncate text-[14.5px] text-ink"><bdi>{nm(c.full_name, c.full_name_ar)}</bdi></span>
                {c.phone && <span className="num block text-[12.5px] text-ink-3"><bdi dir="ltr">{c.phone}</bdi></span>}
              </span>
              {value?.id === c.id && <Check size={17} className="shrink-0 text-terra" />}
            </button>
          </li>
        ))}
        {data && !data.items.length && <li className="py-8 text-center text-[13.5px] text-ink-3">{tx("No customer matches.", "ما في زبون بهالاسم.")}</li>}
      </ul>
    </div>
  );
}

function NewCustomer({ start, onBack, onAdd }: { start: string; onBack: () => void; onAdd: (name: string, phone: string) => void }) {
  const tx = useTx();
  const isPhone = /^[+\d\s-]{4,}$/.test(start);
  const [name, setName] = useState(isPhone ? "" : start);
  const [phone, setPhone] = useState(isPhone ? start : "");
  const phoneOk = !phone.trim() || !!waNumber(phone);
  const ok = (!!name.trim() || !!phone.trim()) && phoneOk;
  return (
    <div className="idrak-rise space-y-4">
      <Field label={tx("Name", "الاسم")}><Input autoFocus dir="auto" value={name} maxLength={120} onChange={(e) => setName(e.target.value)} /></Field>
      <Field label={tx("Phone", "التلفون")}><Input dir="ltr" type="tel" value={phone} maxLength={40} aria-invalid={!phoneOk} onChange={(e) => setPhone(e.target.value)} placeholder="07XXXXXXXX" /></Field>
      <div className="flex gap-2">
        <Button type="button" className="flex-1" disabled={!ok} onClick={() => onAdd(name.trim(), phone.trim())}>{tx("Use this customer", "اختار هالزبون")}</Button>
        <Button type="button" variant="ghost" onClick={onBack}>{tx("Back", "رجوع")}</Button>
      </div>
    </div>
  );
}
