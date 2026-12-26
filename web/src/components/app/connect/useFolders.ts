"use client";
import { create } from "zustand";
import type { Progress } from "@/lib/folder/watch";

type FolderState = Progress | { state: "allow" };

export const useFolders = create<{ round: number; states: Record<string, FolderState>; tell: (id: string, s: FolderState | null) => void; again: () => void }>((set) => ({
  round: 0,
  states: {},
  tell: (id, s) => set(({ states }) => {
    const next = { ...states };
    if (s) next[id] = s;
    else delete next[id];
    return { states: next };
  }),
  again: () => set(({ round }) => ({ round: round + 1 })),
}));
