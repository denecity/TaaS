import { describe, expect, it } from "vitest";
import { layout } from "./layout";

describe("layout", () => {
  it("places a chain left to right (in-thread when there are no workers)", async () => {
    const p = await layout({
      nodes: ["a", "b", "c"].map((id) => ({ id, width: 100, height: 40 })),
      edges: [
        { id: "a-b", source: "a", target: "b" },
        { id: "b-c", source: "b", target: "c" },
        { id: "x", source: "a", target: "missing" },
      ],
    });
    expect(Object.keys(p).sort()).toEqual(["a", "b", "c"]);
    expect((p.a?.x ?? 0) < (p.b?.x ?? 0) && (p.b?.x ?? 0) < (p.c?.x ?? 0)).toBe(true);
  });

  it("lays out top to bottom when asked", async () => {
    const p = await layout({
      nodes: ["a", "b"].map((id) => ({ id, width: 100, height: 40 })),
      edges: [{ id: "a-b", source: "a", target: "b" }],
      direction: "DOWN",
    });
    expect((p.a?.y ?? 0) < (p.b?.y ?? 0)).toBe(true);
  });
});
