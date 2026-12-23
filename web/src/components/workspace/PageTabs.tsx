"use client";
import { useCallback, useMemo, useRef } from "react";
import { usePathname, useSearchParams } from "next/navigation";
import { useRouter } from "@/lib/router";
import clsx from "clsx";
import { useTx } from "@/i18n";

export type TabDef<T extends string> = {
  value: T;
  en: string;
  ar: string;
  icon?: React.ComponentType<{ size?: number; className?: string }>;
  /** Minimum role needed to see the tab. Checked by the caller via `can`. */
  min?: "cashier" | "accountant" | "manager" | "owner";
};

/**
 * Which tab a merged workspace page is showing, kept in `?tab=`.
 *
 * The tab lives in the URL so a deep link, a redirect from an old route and the
 * browser's back button all land on the same tab. An unknown or missing value
 * falls back to the first tab, so an old bookmark never shows an empty page.
 */
export function useTabParam<T extends string>(tabs: readonly TabDef<T>[]): [T, (v: T) => void] {
  const sp = useSearchParams();
  const router = useRouter();
  const pathname = usePathname();
  const raw = sp.get("tab") ?? "";
  const value = (tabs.some((t) => t.value === raw) ? raw : tabs[0].value) as T;

  const set = useCallback(
    (v: T) => {
      if (v === value) return;
      // Only the tab is kept across a switch. A filter from the tab we are
      // leaving (a product filter, a highlighted row) means nothing on the next
      // one, and carrying it over would silently filter a list the user thinks
      // is complete.
      const qs = v === tabs[0].value ? "" : `?tab=${v}`;
      router.replace(`${pathname}${qs}`, { scroll: false });
    },
    [value, tabs, router, pathname],
  );

  return [value, set];
}

/**
 * The tab bar for a merged workspace page. Same underline styling as the
 * settings sub-navigation, so the two read as one pattern.
 */
export function PageTabs<T extends string>({ tabs, value, onChange, label, id }: {
  tabs: readonly TabDef<T>[];
  value: T;
  onChange: (v: T) => void;
  label: string;
  id?: string;
}) {
  const tx = useTx();
  const refs = useRef<Record<string, HTMLButtonElement | null>>({});
  const values = useMemo(() => tabs.map((t) => t.value), [tabs]);

  // Arrow keys move between tabs the way a tablist is expected to behave; in
  // Arabic the visual order is mirrored, so Left and Right swap with it.
  const onKeyDown = (e: React.KeyboardEvent) => {
    const flip = tx.isAr ? -1 : 1;
    const step = e.key === "ArrowRight" ? flip : e.key === "ArrowLeft" ? -flip : 0;
    let next = -1;
    if (step) next = (values.indexOf(value) + step + values.length) % values.length;
    else if (e.key === "Home") next = 0;
    else if (e.key === "End") next = values.length - 1;
    if (next < 0) return;
    e.preventDefault();
    onChange(values[next]);
    refs.current[values[next]]?.focus();
  };

  return (
    <div
      role="tablist"
      aria-label={label}
      data-basira={id}
      onKeyDown={onKeyDown}
      className="no-print -mx-1 mb-6 overflow-x-auto overflow-y-hidden border-b border-line"
    >
      <div className="flex min-w-max gap-1 px-1">
        {tabs.map((t) => {
          const active = t.value === value;
          return (
            <button
              key={t.value}
              ref={(el) => { refs.current[t.value] = el; }}
              role="tab"
              type="button"
              id={`tab-${t.value}`}
              aria-selected={active}
              aria-controls={`tabpanel-${t.value}`}
              tabIndex={active ? 0 : -1}
              data-basira={`tab-${t.value}`}
              onClick={() => onChange(t.value)}
              className={clsx(
                "-mb-px inline-flex items-center gap-1.5 whitespace-nowrap border-b-2 px-3.5 py-2.5 text-[13.5px] transition",
                active ? "border-terra font-medium text-ink" : "border-transparent text-ink-3 hover:text-ink",
              )}
            >
              {t.icon && <t.icon size={15} className={active ? "text-terra" : ""} />}
              {tx(t.en, t.ar)}
            </button>
          );
        })}
      </div>
    </div>
  );
}

/** The panel the active tab renders into. Only the active tab is mounted, so a
 * tab's queries do not run until someone opens it. */
export function TabPanel<T extends string>({ value, children }: { value: T; children: React.ReactNode }) {
  return (
    <div role="tabpanel" id={`tabpanel-${value}`} aria-labelledby={`tab-${value}`} tabIndex={-1} className="outline-none">
      {children}
    </div>
  );
}
