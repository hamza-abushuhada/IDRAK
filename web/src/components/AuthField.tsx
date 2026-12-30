"use client";
import { useId } from "react";

/** A sign-in box whose label belongs to it, so a screen reader names it and a tap on the label opens it. */
export function AuthField({ label, hint, children }: { label: string; hint?: string; children: (id: string) => React.ReactNode }) {
  const id = useId();
  return (
    <div>
      <label htmlFor={id} className="mb-1.5 block text-[14px] font-medium text-ink-2">{label}</label>
      {children(id)}
      {hint && <p className="mt-1 text-[13px] text-ink-3">{hint}</p>}
    </div>
  );
}
