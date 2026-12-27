"use client";
import { useEffect, useReducer } from "react";
import clsx from "clsx";
import { Hourglass } from "lucide-react";
import { useLocale, useTx } from "@/i18n";
import { timeLeft } from "@/lib/format";
import type { OrderRow } from "./orders";

const SOON = 3 * 3600_000;

/** How long WhatsApp still lets the shop write to this customer. Red when they are waiting and little is left. */
export function TimeToAnswer({ o, className }: { o: Pick<OrderRow, "answer_until" | "waiting">; className?: string }) {
  const tx = useTx();
  const locale = useLocale();
  const [, tick] = useReducer((n: number) => n + 1, 0);
  useEffect(() => { const t = setInterval(tick, 30_000); return () => clearInterval(t); }, []);
  const left = timeLeft(o.answer_until, locale);
  if (!left) return null;
  const soon = o.waiting && timeLeft(new Date(new Date(o.answer_until!).getTime() - SOON).toISOString()) === null;
  return (
    <span className={clsx("inline-flex items-center gap-1 whitespace-nowrap text-[12px]", soon ? "font-medium text-danger" : "text-ink-3", className)}>
      <Hourglass size={12} />{tx(`${left} left to answer`, `ضايل ${left} للرد`)}
    </span>
  );
}
