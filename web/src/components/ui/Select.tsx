"use client";
import { Children, Fragment, isValidElement, useCallback, useState } from "react";
import * as Menu from "@radix-ui/react-dropdown-menu";
import clsx from "clsx";
import { Check, ChevronDown } from "lucide-react";
import { useLocale } from "@/i18n";

type Option = { value: string; label: React.ReactNode; disabled?: boolean };
type OptionProps = { value?: string | number; children?: React.ReactNode; disabled?: boolean };

const wordsOf = (n: React.ReactNode): string => Children.toArray(n).filter((c) => typeof c === "string" || typeof c === "number").join("");

function optionsOf(children: React.ReactNode): Option[] {
  return Children.toArray(children).flatMap((c) => {
    if (!isValidElement<OptionProps>(c)) return [];
    if (c.type === Fragment) return optionsOf(c.props.children);
    return [{ value: String(c.props.value ?? wordsOf(c.props.children)), label: c.props.children, disabled: c.props.disabled }];
  });
}

export function Select({ className, children, value, defaultValue, onChange, disabled, "aria-label": name, ...rest }:
  Omit<React.SelectHTMLAttributes<HTMLSelectElement>, "multiple" | "size">) {
  const locale = useLocale();
  const [own, setOwn] = useState(String(defaultValue ?? ""));
  const current = value === undefined ? own : String(value);
  const options = optionsOf(children);
  const picked = options.find((o) => o.value === current) ?? (value === undefined ? options[0] : undefined);
  const pick = (v: string) => {
    if (v === current) return;
    setOwn(v);
    onChange?.({ target: { value: v }, currentTarget: { value: v } } as React.ChangeEvent<HTMLSelectElement>);
  };
  const focusPicked = useCallback((el: HTMLDivElement | null) => {
    if (el) requestAnimationFrame(() => el.querySelector<HTMLElement>("[data-state=checked]")?.focus());
  }, []);

  return (
    <Menu.Root dir={locale === "ar" ? "rtl" : "ltr"}>
      <Menu.Trigger disabled={disabled} aria-label={name ? `${name}: ${wordsOf(picked?.label)}` : undefined}
        className={clsx("group inline-flex h-10 items-center justify-between gap-2 rounded-xl border border-line bg-paper pe-2.5 ps-3.5 text-start text-sm text-ink outline-none transition",
          "hover:border-sand-2 hover:bg-[#FFFCF7] focus-visible:border-terra/60 focus-visible:ring-2 focus-visible:ring-terra/15 data-[state=open]:border-terra/60 data-[state=open]:ring-2 data-[state=open]:ring-terra/15 disabled:cursor-not-allowed disabled:opacity-60", className)}
        {...(rest as React.ButtonHTMLAttributes<HTMLButtonElement>)}>
        <span className="grid min-w-0 flex-1">
          <span className={clsx("truncate", !current && "text-ink-2")}>{picked?.label ?? "—"}</span>
          {options.map((o) => <span key={o.value} aria-hidden className="invisible h-0 overflow-hidden whitespace-nowrap">{o.label}</span>)}
        </span>
        <ChevronDown size={16} className="shrink-0 text-ink-3 transition-transform duration-200 group-data-[state=open]:rotate-180" />
      </Menu.Trigger>
      <Menu.Portal>
        <Menu.Content ref={focusPicked} align="start" sideOffset={6} collisionPadding={12} onClick={(e) => e.stopPropagation()}
          className="idrak-menu z-[60] max-h-[min(320px,var(--radix-dropdown-menu-content-available-height))] min-w-[max(var(--radix-dropdown-menu-trigger-width),160px)] max-w-[min(340px,calc(100vw-24px))] overflow-y-auto overscroll-contain rounded-2xl border border-line bg-[#FFFCF7] p-1.5 shadow-[var(--shadow-lift)]">
          <Menu.RadioGroup value={current} onValueChange={pick}>
            {options.map((o) => (
              <Menu.RadioItem key={o.value} value={o.value} disabled={o.disabled} textValue={wordsOf(o.label)}
                className="flex min-h-10 cursor-pointer select-none items-center justify-between gap-4 rounded-xl px-3 py-2 text-[14px] text-ink-2 outline-none transition-colors data-[disabled]:cursor-default data-[highlighted]:bg-sand data-[highlighted]:text-ink data-[state=checked]:font-medium data-[state=checked]:text-ink data-[disabled]:opacity-50">
                <span className="min-w-0">{o.label}</span>
                <Menu.ItemIndicator><Check size={16} strokeWidth={2.5} className="shrink-0 text-terra" /></Menu.ItemIndicator>
              </Menu.RadioItem>
            ))}
          </Menu.RadioGroup>
        </Menu.Content>
      </Menu.Portal>
    </Menu.Root>
  );
}
