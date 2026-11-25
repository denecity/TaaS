import { ago, cn, duration } from "./utils";

describe("utils", () => {
  it("merges tailwind classes, later wins", () => {
    expect(cn("px-2 py-1", "px-4")).toBe("py-1 px-4");
  });
  it("formats relative time", () => {
    expect(ago(null)).toBe("never");
    expect(ago(1000, 6000)).toBe("5 s ago");
    expect(ago(0, 3 * 60_000)).toBe("3 min ago");
  });
  it("formats durations", () => {
    expect(duration(250)).toBe("250 ms");
    expect(duration(1500)).toBe("1.5 s");
    expect(duration(125_000)).toBe("2 min 5 s");
  });
});
