import { expect, test } from "vite-plus/test";
import { normalize, queueFrom, time } from "./catalog";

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
