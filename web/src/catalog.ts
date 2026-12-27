import { openDB, type DBSchema } from "idb";

// Metadata only. Neither the library nor audio files are sent to the simulator.
export const tracks = [
  { id: 1, title: "First Light", durationMs: 185000 },
  { id: 2, title: "Tidal Lines", durationMs: 242000 },
  { id: 3, title: "Slow Drift", durationMs: 331000 },
  { id: 4, title: "Blue Hour", durationMs: 209000 },
];

type Track = (typeof tracks)[number];
interface Catalog extends DBSchema {
  tracks: { key: number; value: Track & { search: string }; indexes: { title: string } };
}

export function normalize(text: string) {
  return text.trim().normalize("NFKC").toLowerCase();
}

async function connect() {
  return openDB<Catalog>("audioos-demo", 1, {
    upgrade(db) {
      const table = db.createObjectStore("tracks", { keyPath: "id" });
      table.createIndex("title", "search");
      for (const track of tracks) {
        void table.put({ ...track, search: normalize(track.title) });
      }
    },
  });
}

let connection: ReturnType<typeof connect> | undefined;
export async function search(text: string): Promise<Track[]> {
  const prefix = normalize(text);
  try {
    const db = await (connection ??= connect());
    if (!prefix) return await db.getAll("tracks", undefined, 50);
    const range = IDBKeyRange.bound(prefix, prefix + "\uffff");
    return await db.getAllFromIndex("tracks", "title", range, 50);
  } catch {
    // Private browsing or a storage quota must not prevent control.
    return tracks.filter((t) => normalize(t.title).startsWith(prefix));
  }
}

export function queueFrom(id: number) {
  const index = tracks.findIndex((t) => t.id === id);
  if (index < 0) throw new RangeError("Unknown track");
  return { index, tracks: tracks.map(({ id, durationMs }) => ({ id, durationMs })) };
}

export function time(ms: number) {
  const seconds = Math.floor(ms / 1000);
  return Math.floor(seconds / 60) + ":" + String(seconds % 60).padStart(2, "0");
}
