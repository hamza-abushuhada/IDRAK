"use client";
import { useState } from "react";
import clsx from "clsx";

type VendorKind = "pos" | "store";
type Vendor = { code: string; name: string; kind: VendorKind; logo: boolean };
const VENDORS: Vendor[] = [
  { code: "loyverse", name: "Loyverse POS", kind: "pos", logo: true },
  { code: "woocommerce", name: "WooCommerce", kind: "store", logo: false },
];
const HAS_LOGO = new Set(VENDORS.filter((v) => v.logo).map((v) => v.code));

export function VendorLogo({ code, name, size = "md", className }: { code: string; name: string; size?: "sm" | "md"; className?: string }) {
  const [failed, setFailed] = useState(false);
  const frame = size === "sm" ? "h-9 w-[84px]" : "h-11 w-[96px]";
  if (failed || !HAS_LOGO.has(code)) {
    return (
      <span aria-hidden className={clsx("grid shrink-0 place-items-center rounded-xl border border-line bg-paper font-serif text-[15px] text-ink-2", frame, className)}>
        {name.trim().charAt(0).toUpperCase()}
      </span>
    );
  }
  return (
    <span className={clsx("grid shrink-0 place-items-center rounded-xl border border-line bg-white px-2.5 py-2", frame, className)}>
      <img src={`/logos/${code}.svg`} alt={name} className="max-h-full max-w-full object-contain" onError={() => setFailed(true)} />
    </span>
  );
}
