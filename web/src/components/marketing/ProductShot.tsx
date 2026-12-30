import clsx from "clsx";
import type { Locale } from "@/i18n/config";

export type Shot = "dashboard" | "products" | "insights" | "report" | "connect";

/** A real screen of Idrak running on synthetic data. Phones get a phone-width capture, so the text stays readable. */
export function ProductShot({ shot, locale, alt, note, eager, phone, className }: {
  shot: Shot; locale: Locale; alt: string; note: string; eager?: boolean; phone?: boolean; className?: string;
}) {
  const small = `/product/${shot}-${locale}-m.webp`;
  return (
    <figure className={clsx("overflow-hidden rounded-[18px] border border-line bg-[#FFFCF7] shadow-[var(--shadow-lift)]", className)}>
      <picture>
        {!phone && <source media="(min-width: 640px)" srcSet={`/product/${shot}-${locale}.webp`} width={1600} height={1003} />}
        <img src={small} width={780} height={1400} alt={alt} loading={eager ? "eager" : "lazy"} fetchPriority={eager ? "high" : undefined} decoding="async" className="block h-auto w-full" />
      </picture>
      <figcaption className="flex items-center justify-center gap-2 border-t border-line px-4 py-2.5 text-center text-[13px] text-ink-3">
        <span aria-hidden className="size-1.5 shrink-0 rounded-full bg-olive" /> {note}
      </figcaption>
    </figure>
  );
}
