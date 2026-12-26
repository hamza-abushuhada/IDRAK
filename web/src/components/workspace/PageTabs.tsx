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
  min?: "cashier" | "accountant" | "manager" | "owner";
};

export function useTabParam<T extends string>(tabs: readonly TabDef<T>[]): [T, (v: T) => void] {
  const sp = useSearchParams();
  const router = useRouter();
  const pathname = usePathname();
  const raw = sp.get("tab") ?? "";
  const value = (tabs.some((t) => t.value === raw) ? raw : tabs[0].value) as T;

  const set = useCallback(
    (v: T) => {
      if (v === value) return;
      const qs = v === tabs[0].value ? "" : `?tab=${v}`;
      router.replace(`${pathname}${qs}`, { scroll: false });
    },
    [value, tabs, router, pathname],
  );

  return [value, set];
}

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

export function TabPanel<T extends string>({ value, children }: { value: T; children: React.ReactNode }) {
  return (
    <div role="tabpanel" id={`tabpanel-${value}`} aria-labelledby={`tab-${value}`} tabIndex={-1} className="outline-none">
      {children}
    </div>
  );
}
