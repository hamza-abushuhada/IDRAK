"use client";
import { useState } from "react";
import { useTx } from "@/i18n";
import { useApiQuery } from "@/lib/useApi";
import { Field, Select } from "@/components/ui";

type Branch = { id: string; name: string; name_ar: string | null };

export function useBranchChoice() {
  const branches = useApiQuery<{ branches: Branch[] }>("/org").data?.branches ?? [];
  const [picked, setPicked] = useState("");
  return { branches, branch: picked || branches[0]?.id || "", pick: setPicked };
}

export function BranchField({ choice, label }: { choice: ReturnType<typeof useBranchChoice>; label: string }) {
  const tx = useTx();
  if (choice.branches.length < 2) return null;
  return (
    <Field label={label}>
      <Select className="w-full" aria-label={label} value={choice.branch} onChange={(e) => choice.pick(e.target.value)}>
        {choice.branches.map((b) => <option key={b.id} value={b.id}>{tx(b.name, b.name_ar || b.name)}</option>)}
      </Select>
    </Field>
  );
}
