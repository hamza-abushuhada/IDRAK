"use client";
import { useEffect, useMemo, useState } from "react";
import { useQueryClient, type UseQueryOptions } from "@tanstack/react-query";
import { api, getOrgId } from "./api";
import { useApiQuery } from "./useApi";

const PAGE_SIZE = 25;

export type Paging = { total: number; offset: number; size: number; onChange: (offset: number) => void; busy?: boolean };

function useOffset(key: string) {
  const [at, setAt] = useState({ key, offset: 0 });
  return [at.key === key ? at.offset : 0, (offset: number) => setAt({ key, offset })] as const;
}

const lastPage = (total: number, size: number) => Math.max(0, Math.ceil(total / size) - 1) * size;

function address(path: string, params: Record<string, string | number | null | undefined>, offset: number, size: number) {
  const n = new URLSearchParams();
  for (const [k, v] of Object.entries(params)) if (v !== null && v !== undefined && v !== "") n.set(k, String(v));
  if (offset) n.set("offset", String(offset));
  n.set("limit", String(size));
  return `${path}?${n}`;
}

export function usePagedQuery<T extends { total: number }>(
  path: string | null, params: Record<string, string | number | null | undefined> = {}, opts: Partial<UseQueryOptions<T>> & { size?: number } = {},
) {
  const { size = PAGE_SIZE, ...rest } = opts;
  const qc = useQueryClient();
  const [offset, setOffset] = useOffset(`${path}|${JSON.stringify(params)}`);
  const query = useApiQuery<T>(path && address(path, params, offset, size), { placeholderData: ((p: T | undefined) => p) as never, ...rest });
  const total = query.data?.total ?? 0;
  const settled = !!query.data && !query.isPlaceholderData;
  const next = path && settled && offset + size < total ? address(path, params, offset + size, size) : null;

  useEffect(() => {
    if (next) void qc.prefetchQuery({ queryKey: [getOrgId(), next], queryFn: () => api<T>(next), staleTime: 30000 });
  }, [qc, next]);
  useEffect(() => {
    if (settled && offset > 0 && offset >= total) setOffset(lastPage(total, size));
  });

  const paging: Paging = { total, offset, size, onChange: setOffset, busy: query.isPlaceholderData };
  return { ...query, paging };
}

export function usePagedRows<T>(rows: T[] | undefined, { size = PAGE_SIZE, key = "", focus }: { size?: number; key?: string; focus?: (r: T) => boolean } = {}) {
  const found = focus && rows ? rows.findIndex(focus) : -1;
  const [chosen, setChosen] = useState<{ key: string; offset: number } | null>(null);
  const total = rows?.length ?? 0;
  const start = chosen?.key === key ? chosen.offset : found > 0 ? Math.floor(found / size) * size : 0;
  const offset = Math.min(start, lastPage(total, size));
  const page = useMemo(() => rows?.slice(offset, offset + size), [rows, offset, size]);
  const paging: Paging = { total, offset, size, onChange: (o) => setChosen({ key, offset: o }) };
  return { page, paging };
}
