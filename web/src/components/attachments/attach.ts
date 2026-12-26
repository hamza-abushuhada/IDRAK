"use client";

export type FileKind = "image" | "pdf" | "table" | "audio";
export type Attached = { id: string; name: string; kind: FileKind; data: string; size: number; preview?: string };

export const ACCEPT = "image/*,audio/*,.pdf,.xlsx,.xls,.xlsm,.csv,.txt";
export const MAX_FILES = 4;
export const MAX_TOTAL = 3 * 1024 * 1024;
const PHOTO_SIDE = 1568;

export class AttachError extends Error {
  constructor(public why: "image" | "type" | "empty") { super(why); }
}

export function kindOf(file: { name: string; type: string }): FileKind | null {
  if (file.type.startsWith("image/") || /\.(jpe?g|png|webp|gif|heic|heif)$/i.test(file.name)) return "image";
  if (file.type.startsWith("audio/") || /\.(ogg|opus|mp3|m4a|aac|wav)$/i.test(file.name)) return "audio";
  if (file.type === "application/pdf" || /\.pdf$/i.test(file.name)) return "pdf";
  return /\.(xlsx|xlsm|xls|csv|txt)$/i.test(file.name) || file.type === "text/csv" || file.type === "text/plain" ? "table" : null;
}

export const base64 = (blob: Blob) => new Promise<string>((ok, no) => {
  const r = new FileReader();
  r.onload = () => ok(String(r.result).split(",")[1] || "");
  r.onerror = () => no(r.error);
  r.readAsDataURL(blob);
});

export async function shrink(file: File): Promise<Blob> {
  const url = URL.createObjectURL(file);
  try {
    const img = await new Promise<HTMLImageElement>((ok, no) => {
      const i = new Image();
      i.onload = () => ok(i);
      i.onerror = () => no(new AttachError("image"));
      i.src = url;
    });
    const scale = Math.min(1, PHOTO_SIDE / Math.max(img.naturalWidth, img.naturalHeight, 1));
    const c = document.createElement("canvas");
    c.width = Math.max(1, Math.round(img.naturalWidth * scale));
    c.height = Math.max(1, Math.round(img.naturalHeight * scale));
    const g = c.getContext("2d")!;
    g.fillStyle = "#FFFFFF";
    g.fillRect(0, 0, c.width, c.height);
    g.drawImage(img, 0, 0, c.width, c.height);
    return await new Promise<Blob>((ok, no) => c.toBlob((b) => (b ? ok(b) : no(new AttachError("image"))), "image/jpeg", 0.85));
  } finally {
    URL.revokeObjectURL(url);
  }
}

export async function attach(file: File): Promise<Attached> {
  const kind = kindOf(file);
  if (!kind) throw new AttachError("type");
  if (!file.size) throw new AttachError("empty");
  const id = Math.random().toString(36).slice(2);
  if (kind !== "image" && file.size > MAX_TOTAL) return { id, name: file.name, kind, data: "", size: file.size };
  const blob = kind === "image" ? await shrink(file) : file;
  const data = await base64(blob);
  return { id, name: file.name, kind, data, size: blob.size, preview: kind === "image" ? `data:image/jpeg;base64,${data}` : undefined };
}

export function stillWith(earlier: Attached[], now: Attached[]): Attached[] {
  let room = MAX_TOTAL - now.reduce((s, f) => s + f.size, 0);
  let left = MAX_FILES - now.length;
  const keep: Attached[] = [];
  for (const f of [...earlier].reverse()) {
    if (left < 1 || f.size > room) break;
    keep.unshift(f);
    room -= f.size;
    left -= 1;
  }
  return keep;
}
