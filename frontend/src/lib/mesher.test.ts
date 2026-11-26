import { describe, expect, it } from "vitest";
import type { AtlasIndex, PaletteEntry, RenderDescriptors } from "@/api/types";
import { toWorld } from "./blueprint";
import { buildLooks, pickDescriptor, sourceView, uvOf } from "./looks";
import { type BlockLook, meshSection, transferables, VOLUME } from "./mesher";

const STONE: BlockLook = { draw: "cube", opaque: true, color: [0.5, 0.5, 0.5] };
const GLASS: BlockLook = { draw: "cube", opaque: false, color: [0.8, 0.9, 1] };
const FLOWER: BlockLook = { draw: "cube", opaque: false, color: [1, 0, 0] };
const AIR: BlockLook = { draw: "none", opaque: false, color: [0, 0, 0] };
const idx = (x: number, y: number, z: number) => (y * 16 + z) * 16 + x;

function input(cells: [number, number, number, number][], looks: BlockLook[] = [AIR, STONE, GLASS, { ...FLOWER, draw: "cross" }]) {
  const blocks = new Uint16Array(VOLUME);
  const sources = new Uint8Array(VOLUME);
  for (const [x, y, z, b] of cells) {
    blocks[idx(x, y, z)] = b;
    sources[idx(x, y, z)] = 5;
  }
  return { blocks, sources, looks, origin: [0, 0, 0] as [number, number, number] };
}

describe("meshSection", () => {
  it("draws all six faces of a lone block", () => {
    const out = meshSection(input([[3, 3, 3, 1]]));
    expect(out.faces).toBe(6);
    expect(out.vertices).toBe(24);
    const g = out.groups[0];
    expect(g?.page).toBe(-1);
    expect(g?.positions.length).toBe(24 * 3);
    expect(g?.indices.length).toBe(36);
  });

  it("culls faces between opaque neighbours", () => {
    expect(meshSection(input([[3, 3, 3, 1], [4, 3, 3, 1]])).vertices).toBe(40);
    // A see-through neighbour does not hide the stone face behind it.
    expect(meshSection(input([[3, 3, 3, 1], [4, 3, 3, 2]])).faces).toBe(11); // the glass face against the stone is hidden
  });

  it("draws only the outer shell of a full section", () => {
    const cells: [number, number, number, number][] = [];
    for (let y = 0; y < 16; y++) for (let z = 0; z < 16; z++) for (let x = 0; x < 16; x++) cells.push([x, y, z, 1]);
    const out = meshSection(input(cells));
    expect(out.faces).toBe(6 * 256);
    expect(out.vertices).toBe(6144);
  });

  it("skips air and unknown cells and draws crosses as four quads", () => {
    const i = input([[0, 0, 0, 3], [1, 0, 0, 0]]);
    i.blocks[idx(5, 5, 5)] = 1; // stone, but nobody has seen it
    const out = meshSection(i);
    expect(out.faces).toBe(4);
    expect(out.vertices).toBe(16);
  });

  it("offsets by the section origin and groups by atlas page", () => {
    const looks: BlockLook[] = [AIR, { ...STONE, uvs: Array(6).fill([0, 0, 0.5, 0.5, 1]) }, STONE];
    const i = { ...input([[0, 0, 0, 1], [5, 0, 0, 2]], looks), origin: [16, 32, -16] as [number, number, number] };
    const out = meshSection(i);
    expect(out.groups.map((g) => g.page)).toEqual([-1, 1]);
    const textured = out.groups[1];
    expect(Math.min(...Array.from(textured?.positions ?? []).filter((_, k) => k % 3 === 0))).toBe(16);
    expect(Math.min(...Array.from(textured?.positions ?? []).filter((_, k) => k % 3 === 1))).toBe(32);
    expect(transferables(out)).toHaveLength(10);
  });

  it("meshes a terrain section within the 10 ms budget", () => {
    const cells: [number, number, number, number][] = [];
    for (let y = 0; y < 16; y++)
      for (let z = 0; z < 16; z++)
        for (let x = 0; x < 16; x++) if (y < 8 + ((x * 7 + z * 13) % 5)) cells.push([x, y, z, (x + y + z) % 7 === 0 ? 2 : 1]);
    const inp = input(cells);
    meshSection(inp);
    const times: number[] = [];
    for (let k = 0; k < 7; k++) {
      const t0 = performance.now();
      meshSection(inp);
      times.push(performance.now() - t0);
    }
    times.sort((a, b) => a - b);
    expect(times[3]).toBeLessThan(10);
  });
});

describe("looks", () => {
  const palette: PaletteEntry[] = [
    ["minecraft:air", {}],
    ["minecraft:oak_log", { axis: "x" }],
    ["minecraft:poppy", {}],
    ["minecraft:glass", {}],
    ["mod:unknown_block", {}],
  ];
  const descriptors: RenderDescriptors = {
    "minecraft:oak_log": {
      "axis=y": { kind: "cube", faces: Object.fromEntries(["up", "down", "north", "south", "east", "west"].map((f) => [f, { texture: f === "up" || f === "down" ? "log_top" : "log" }])) },
      "axis=x": {
        kind: "cube",
        x: 90,
        y: 90,
        faces: Object.fromEntries(["up", "down", "north", "south", "east", "west"].map((f) => [f, { texture: f === "up" || f === "down" ? "log_top" : "log" }])),
      },
    },
    "minecraft:poppy": { "": { kind: "cross", texture: "poppy" } },
    "minecraft:glass": { "": { kind: "cube", faces: Object.fromEntries(["up", "down", "north", "south", "east", "west"].map((f) => [f, { texture: "glass" }])) } },
  };
  const atlas: AtlasIndex = {
    pages: 1,
    size: 64,
    textures: { log: { page: 0, x: 0, y: 0, w: 16, h: 16 }, log_top: { page: 0, x: 16, y: 0, w: 16, h: 16 }, poppy: { page: 0, x: 32, y: 0, w: 16, h: 32, frames: 2 }, glass: { page: 0, x: 48, y: 0, w: 16, h: 16 } },
  };
  const space = { atlas, pageHeights: [32] };

  it("picks the variant matching the block state", () => {
    const d = pickDescriptor(descriptors["minecraft:oak_log"], { axis: "x" });
    expect(d && "x" in d ? d.x : undefined).toBe(90);
    expect(pickDescriptor(descriptors["minecraft:poppy"], {})?.kind).toBe("cross");
    expect(pickDescriptor(undefined, {})).toBeUndefined();
  });

  it("maps textures to atlas rectangles, first animation frame only", () => {
    expect(uvOf("log_top", space)).toEqual([0.25, 0, 0.5, 0.5, 0]);
    expect(uvOf("poppy", space)).toEqual([0.5, 0, 0.75, 0.5, 0]);
    expect(uvOf("missing", space)).toBeNull();
  });

  it("builds textured looks with rotated faces", () => {
    const looks = buildLooks(palette, { mode: "texture", descriptors, space });
    expect(looks[0]?.draw).toBe("none");
    const log = looks[1];
    // axis=x: the log's end (up) texture faces east and west.
    expect(log?.uvs?.[0]).toEqual(uvOf("log_top", space));
    expect(log?.uvs?.[2]).toEqual(uvOf("log", space));
    expect(looks[2]?.draw).toBe("cross");
    expect(looks[3]?.opaque).toBe(false);
    expect(looks[4]?.uvs).toBeUndefined(); // no descriptor: a coloured cube
  });

  it("colours by category and by source", () => {
    const looks = buildLooks(palette, { mode: "category", categories: { "minecraft:oak_log": "protected" } });
    expect(looks[1]?.color).toEqual([0.9, 0.25, 0.25]);
    const blocks = new Uint16Array([0, 1, 2]);
    const sources = new Uint8Array([5, 3, 4]);
    const view = sourceView(blocks, sources, palette);
    expect(Array.from(view.blocks)).toEqual([0, 3, 4]);
    expect(view.looks[3]?.draw).toBe("cube");
  });
});

describe("blueprint placement", () => {
  const at = (...a: Parameters<typeof toWorld>) => toWorld(...a).map((v) => v + 0); // -0 → 0
  it("mirrors, then rotates clockwise around +Y, like the server", () => {
    expect(at({ x: 1, y: 2, z: 0 }, { x: 10, y: 64, z: 10 })).toEqual([11, 66, 10]);
    expect(at({ x: 1, y: 0, z: 0 }, { x: 0, y: 0, z: 0, rotation: 90 })).toEqual([0, 0, 1]);
    expect(at({ x: 1, y: 0, z: 0 }, { x: 0, y: 0, z: 0, rotation: 180 })).toEqual([-1, 0, 0]);
    expect(at({ x: 0, y: 0, z: 1 }, { x: 0, y: 0, z: 0, mirror: "left_right" })).toEqual([0, 0, -1]);
    expect(at({ x: 1, y: 0, z: 0 }, { x: 0, y: 0, z: 0, mirror: "front_back", rotation: 270 })).toEqual([0, 0, 1]);
  });
});
