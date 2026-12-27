import { openDB } from "idb";

// Metadata only. Neither the library nor audio files are sent to the simulator.
export const tracks = [
  { id: 1, title: "First Light", durationMs: 185000 },
  { id: 2, title: "Tidal Lines", durationMs: 242000 },
  { id: 3, title: "Slow Drift", durationMs: 331000 },
  { id: 4, title: "Blue Hour", durationMs: 209000 },
];

export type Track = (typeof tracks)[number];
export type Catalog = { mode: "demo" | "standalone" | "host-only"; tracks: Track[] };

export function normalize(text: string) {
  return text.trim().normalize("NFKC").toLowerCase();
}

// The active playlist is bounded at 256 entries. Search the in-memory copy, even offline.
export function search(text: string, library: Track[]) {
  const prefix = normalize(text);
  return library.filter((t) => normalize(t.title).startsWith(prefix));
}

async function connect() {
  return openDB("audioos-controller", 1, {
    upgrade(db) {
      db.createObjectStore("catalog");
    },
  });
}

let connection: ReturnType<typeof connect> | undefined;
export async function cachedCatalog(): Promise<Catalog | undefined> {
  const db = await (connection ??= connect());
  return db.get("catalog", "current") as Promise<Catalog | undefined>;
}

export async function remember(catalog: Catalog) {
  const db = await (connection ??= connect());
  await db.put("catalog", catalog, "current");
}

export function queueFrom(id: number, library = tracks) {
  const index = library.findIndex((t) => t.id === id);
  if (index < 0) throw new RangeError("Unknown track");
  return { index, tracks: library.map(({ id, durationMs }) => ({ id, durationMs })) };
}

export function time(ms: number) {
  const seconds = Math.floor(ms / 1000);
  return Math.floor(seconds / 60) + ":" + String(seconds % 60).padStart(2, "0");
}
