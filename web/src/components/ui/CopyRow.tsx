"use client";
import { useState } from "react";
import { Check, Copy } from "lucide-react";
import { useTx } from "@/i18n";
import { Button } from ".";
import { toast } from "./toast";

export function CopyButton({ value, children, className, variant = "secondary", size = "sm" }: {
  value: string; children?: React.ReactNode; className?: string; variant?: "primary" | "secondary" | "ghost" | "olive"; size?: "sm" | "md";
}) {
  const tx = useTx();
  const [done, setDone] = useState(false);
  async function copy() {
    try {
      await navigator.clipboard.writeText(value);
      setDone(true);
      setTimeout(() => setDone(false), 1500);
    } catch {
      toast(tx("Copy it by hand", "انسخه بإيدك"), value.slice(0, 200), "info");
    }
  }
  return (
    <Button type="button" size={size} variant={variant} className={className} onClick={copy}>
      {done ? <Check size={14} /> : <Copy size={14} />}{done ? tx("Copied", "انتسخ") : children ?? tx("Copy", "انسخ")}
    </Button>
  );
}

export function CopyRow({ label, value }: { label: string; value: string }) {
  return (
    <div>
      <p className="mb-1 text-[12.5px] text-ink-3">{label}</p>
      <div className="flex items-center gap-2 rounded-xl border border-line bg-[#FFFCF7] py-1.5 pe-1.5 ps-3">
        <code dir="ltr" className="min-w-0 flex-1 truncate text-start font-mono text-[12.5px] text-ink">{value}</code>
        <CopyButton value={value} />
      </div>
    </div>
  );
}
