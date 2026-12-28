import { base64, kindOf, shrink } from "@/components/attachments/attach";
import { MAX_FILE_MB } from "@/lib/upload";

type Permission = { mode: "read" };
export type Folder = FileSystemDirectoryHandle & {
  values(): AsyncIterable<FileSystemHandle>;
  queryPermission(p: Permission): Promise<PermissionState>;
  requestPermission(p: Permission): Promise<PermissionState>;
};
type Picker = { showDirectoryPicker?: (o: { id: string; mode: "read" }) => Promise<Folder> };

export type Found = { name: string; size: number; modified: number; file: File; large: boolean };
export type Contents = { invoices: Found[]; databases: string[]; tooLarge: string[] };

export const READ: Permission = { mode: "read" };
export const MOST_BYTES = 2.9 * 1024 * 1024;
const DEEPEST = 5;
const READABLE = /\.(xlsx|xlsm|xls|csv|tsv|txt|xml|json|html?|pdf|jpe?g|png|webp)$/i;
const TABLE = /\.(xlsx|xlsm|xls|csv|tsv|txt)$/i;
const DATABASE = /\.(mdb|accdb|db|sqlite3?|mdf|bak|fdb|gdb|dbf)$/i;
const HIDDEN = /^(\.|~\$|desktop\.ini$|thumbs\.db$)/i;

export const canPickFolder = () => typeof window !== "undefined" && !!(window as Picker).showDirectoryPicker;

export async function pickFolder(): Promise<Folder | null> {
  try {
    return await (window as Picker).showDirectoryPicker!({ id: "idrak-invoices", mode: "read" });
  } catch (e) {
    if (e instanceof DOMException && e.name === "AbortError") return null;
    throw e;
  }
}

export async function look(folder: Folder, signal?: AbortSignal): Promise<Contents> {
  const out: Contents = { invoices: [], databases: [], tooLarge: [] };
  const walk = async (at: Folder, path: string, depth: number): Promise<void> => {
    for await (const entry of at.values()) {
      signal?.throwIfAborted();
      if (HIDDEN.test(entry.name)) continue;
      const name = path + entry.name;
      if (entry.kind === "directory") {
        if (depth < DEEPEST) await walk(entry as Folder, `${name}/`, depth + 1);
      } else if (DATABASE.test(name)) {
        out.databases.push(name);
      } else if (READABLE.test(name)) {
        const file = await (entry as FileSystemFileHandle).getFile().catch(() => null);
        if (!file?.size) continue;
        const large = file.size > MOST_BYTES && kindOf(file) !== "image";
        if (large && (!TABLE.test(name) || file.size > MAX_FILE_MB * 1024 * 1024)) out.tooLarge.push(name);
        else out.invoices.push({ name, size: file.size, modified: file.lastModified, file, large });
      }
    }
  };
  await walk(folder, "", 1);
  return out;
}

export async function content(found: Found): Promise<{ data: string; bytes: number }> {
  const small = kindOf(found.file) === "image" ? await shrink(found.file) : found.file;
  return { data: await base64(small), bytes: small.size };
}
