import type { Folder } from "./files";

export type SavedFolder = {
  key: string;
  org: string;
  id: string;
  name: string;
  handle: Folder;
  read: Record<string, string>;
};

const SHELF = "folders";

const opened = () => new Promise<IDBDatabase>((ok, no) => {
  const ask = indexedDB.open("idrak", 1);
  ask.onupgradeneeded = () => ask.result.createObjectStore(SHELF, { keyPath: "key" });
  ask.onsuccess = () => ok(ask.result);
  ask.onerror = () => no(ask.error);
});

async function shelf<T>(mode: IDBTransactionMode, work: (store: IDBObjectStore) => IDBRequest<T>): Promise<T> {
  const db = await opened();
  try {
    return await new Promise<T>((ok, no) => {
      const ask = work(db.transaction(SHELF, mode).objectStore(SHELF));
      ask.onsuccess = () => ok(ask.result);
      ask.onerror = () => no(ask.error);
    });
  } finally {
    db.close();
  }
}

const keyOf = (org: string, id: string) => `${org}:${id}`;

export const saveFolder = (folder: Omit<SavedFolder, "key">) => shelf("readwrite", (s) => s.put({ ...folder, key: keyOf(folder.org, folder.id) }));
export const forgetFolder = (org: string, id: string) => shelf("readwrite", (s) => s.delete(keyOf(org, id)));
export const savedFolders = async (org: string) => (await shelf<SavedFolder[]>("readonly", (s) => s.getAll())).filter((f) => f.org === org);
