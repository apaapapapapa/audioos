import { expect, test } from "vite-plus/test";
import { normalize, search, queueFrom, time } from "./catalog";

test("normalizes Japanese input method width and case", () => {
  expect(normalize("  ＦｉｒＳＴ  ")).toBe("first");
});

test("keeps album order when playing a search result, without sending metadata", () => {
  const queue = queueFrom(3);
  expect(queue.index).toBe(2);
  expect(queue.tracks[0]).toEqual({ id: 1, durationMs: 185000 });
  expect(() => queueFrom(404)).toThrow(RangeError);
});

test("displays elapsed time without wrapping after one hour", () => {
  expect(time(59_999)).toBe("0:59");
  expect(time(3_601_000)).toBe("60:01");
});

test("filters the selected Host playlist locally and sends only IDs and durations", () => {
  const library = [
    { id: 1, title: "録音", durationMs: 1224 },
    { id: 2, title: "PCM test", durationMs: 2456 },
  ];
  expect(search("ＰＣ", library)).toEqual([library[1]]);
  expect(queueFrom(2, library)).toEqual({
    index: 1,
    tracks: [
      { id: 1, durationMs: 1224 },
      { id: 2, durationMs: 2456 },
    ],
  });
  expect(() => queueFrom(3, library)).toThrow(RangeError);
});
