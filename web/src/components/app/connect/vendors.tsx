"use client";
import { useState } from "react";
import clsx from "clsx";

/** The platforms a merchant can connect. Exactly two, and both are real: a client
 *  is never shown a system IDRAK cannot connect today.
 *
 *  T5.1 removed the "coming soon" list outright rather than hiding it. A card for
 *  a platform with no connector behind it invites a merchant to wait for
 *  something nobody has promised, and six of them made the two that work look
 *  like a corner of a bigger grid. If a third platform is ever built, it is added
 *  here when its connector is ready and tested, not before.
 *
 *  `logo` = an official logo file exists in /public/logos (sources: docs/brand-logos.md). */
export type VendorKind = "pos" | "store";
export type Vendor = { code: string; name: string; kind: VendorKind; logo: boolean };
export const VENDORS: Vendor[] = [
  { code: "loyverse", name: "Loyverse POS", kind: "pos", logo: true },
  // No approved WooCommerce asset is in /public/logos yet, so the neutral initial
  // is used rather than a hotlinked or guessed one. Drop the file in and flip this.
  { code: "woocommerce", name: "WooCommerce", kind: "store", logo: false },
];
/** Kept as the old name so existing imports keep meaning "the POS platforms". */
export const POS_VENDORS: Vendor[] = VENDORS.filter((v) => v.kind === "pos");
const HAS_LOGO = new Set(VENDORS.filter((v) => v.logo).map((v) => v.code));

/** Official vendor logo (wordmark) in one consistent wide frame, original colors on white.
 *  Without an approved file it shows a neutral initial; a load error never shows a broken image. */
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
      {/* eslint-disable-next-line @next/next/no-img-element -- small static brand asset */}
      <img src={`/logos/${code}.svg`} alt={name} className="max-h-full max-w-full object-contain" onError={() => setFailed(true)} />
    </span>
  );
}
