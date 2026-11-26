/** Palette entries → `BlockLook`s for the mesher, in one of three colour modes. */
import type { AtlasIndex, PaletteEntry, RenderDescriptor, RenderDescriptors } from "@/api/types";
import { type BlockLook, FACE_NAMES, type FaceName, type Rgb, type UvRect } from "./mesher";

export type ColorMode = "texture" | "category" | "source";

export const AIR = new Set(["minecraft:air", "minecraft:cave_air", "minecraft:void_air"]);
const SEE_THROUGH = /glass|leaves|ice|water|lava|slime|honey_block|scaffolding|cobweb|barrier/;

export const SOURCE_COLORS: Record<string, Rgb> = {
  unknown: [0.4, 0.4, 0.4],
  blueprint_plan: [0.55, 0.45, 0.95],
  inferred: [0.95, 0.75, 0.3],
  geo_scan: [0.3, 0.75, 0.95],
  placed: [0.35, 0.9, 0.45],
  inspect: [0.85, 0.85, 0.85],
};

export const CATEGORY_COLORS: Record<string, Rgb> = {
  protected: [0.9, 0.25, 0.25],
  dangerous: [1.0, 0.45, 0.1],
  container: [0.85, 0.6, 0.25],
  ore: [0.95, 0.85, 0.2],
  junk: [0.55, 0.5, 0.45],
  fluid: [0.25, 0.45, 0.95],
  machine: [0.7, 0.4, 0.9],
  valuable: [0.2, 0.9, 0.8],
  unknown: [0.6, 0.6, 0.6],
};

const FOLIAGE: Rgb = [0.47, 0.72, 0.3];

/** A stable colour for a name (for categories without a fixed colour and blocks without textures). */
export function hashColor(name: string): Rgb {
  let h = 2166136261;
  for (let i = 0; i < name.length; i++) h = Math.imul(h ^ name.charCodeAt(i), 16777619);
  const hue = ((h >>> 0) % 360) / 360;
  const [r, g, b] = hsl(hue, 0.45, 0.55);
  return [r, g, b];
}

function hsl(h: number, s: number, l: number): Rgb {
  const f = (n: number) => {
    const k = (n + h * 12) % 12;
    const a = s * Math.min(l, 1 - l);
    return l - a * Math.max(-1, Math.min(k - 3, Math.min(9 - k, 1)));
  };
  return [f(0), f(8), f(4)];
}

function matches(variantKey: string, state: Record<string, string>): boolean {
  if (!variantKey || variantKey === "normal") return true;
  return variantKey.split(",").every((pair) => {
    const [k, v] = pair.split("=");
    return k === undefined || state[k] === undefined || state[k] === v;
  });
}

function whenMatches(when: unknown, state: Record<string, string>): boolean {
  if (!when || typeof when !== "object") return true;
  const w = when as Record<string, unknown>;
  if (Array.isArray(w.OR)) return w.OR.some((x) => whenMatches(x, state));
  if (Array.isArray(w.AND)) return w.AND.every((x) => whenMatches(x, state));
  return Object.entries(w).every(([k, v]) => String(v).split("|").includes(state[k] ?? ""));
}

/** The descriptor of a block in a given state (first matching variant; first applicable multipart part). */
export function pickDescriptor(
  byKey: Record<string, RenderDescriptor> | undefined,
  state: Record<string, string>,
): RenderDescriptor | undefined {
  if (!byKey) return undefined;
  const keys = Object.keys(byKey);
  const key = keys.find((k) => matches(k, state)) ?? keys[0];
  const d = key === undefined ? undefined : byKey[key];
  if (d?.kind === "multipart") {
    const part = d.parts.find((p) => p.when == null) ?? d.parts.find((p) => whenMatches(p.when, state)) ?? d.parts[0];
    return part?.descriptor;
  }
  return d;
}

const Y_RING: FaceName[] = ["north", "east", "south", "west"];
const X_RING: FaceName[] = ["up", "north", "down", "south"];

function unrotate(face: FaceName, ring: FaceName[], deg: number | undefined): FaceName {
  const steps = (((deg ?? 0) / 90) % 4 + 4) % 4;
  const i = ring.indexOf(face);
  if (i < 0 || steps === 0) return face;
  return ring[(i - steps + 4) % 4] as FaceName;
}

export interface TextureSpace {
  atlas: AtlasIndex;
  /** Pixel height of each page (pages are trimmed to their used height). */
  pageHeights: number[];
}

export function uvOf(tex: string | null | undefined, space: TextureSpace | null): UvRect | null {
  if (!tex || !space) return null;
  const e = space.atlas.textures[tex];
  if (!e) return null;
  const W = space.atlas.size;
  const H = space.pageHeights[e.page] ?? space.atlas.size;
  const fh = e.frames && e.frames > 1 ? e.h / e.frames : e.h;
  return [e.x / W, e.y / H, (e.x + e.w) / W, (e.y + fh) / H, e.page];
}

function texturedLook(name: string, d: RenderDescriptor | undefined, space: TextureSpace | null): BlockLook {
  const fallback: BlockLook = { draw: "cube", opaque: !SEE_THROUGH.test(name), color: hashColor(name) };
  if (!d || !space) return fallback;
  if (d.kind === "cross") {
    const uv = uvOf(d.texture, space);
    return { draw: "cross", opaque: false, color: d.tint ? FOLIAGE : [1, 1, 1], uvs: [uv], tinted: [!!d.tint] };
  }
  if (d.kind === "cube") {
    const uvs: (UvRect | null)[] = [];
    const tinted: boolean[] = [];
    for (const f of FACE_NAMES) {
      const src = unrotate(unrotate(f, Y_RING, d.y), X_RING, d.x);
      const face = d.faces[src];
      uvs.push(uvOf(face?.texture, space));
      tinted.push((face?.tint ?? -1) >= 0);
    }
    return { draw: "cube", opaque: !SEE_THROUGH.test(name), color: tinted.some(Boolean) ? FOLIAGE : [1, 1, 1], uvs, tinted };
  }
  if (d.kind === "multipart") return fallback;
  const tex =
    d.kind === "other" ? d.particle : (d.textures?.side ?? d.textures?.texture ?? d.textures?.all ?? Object.values(d.textures ?? {})[0]);
  const uv = uvOf(tex, space);
  if (!uv) return { ...fallback, opaque: false };
  return { draw: "cube", opaque: false, color: [1, 1, 1], uvs: FACE_NAMES.map(() => uv) };
}

export interface LookContext {
  mode: ColorMode;
  descriptors?: RenderDescriptors;
  space?: TextureSpace | null;
  /** Block → registry category (mode `category`). Mode `source` uses `sourceView` instead. */
  categories?: Record<string, string>;
}

export function buildLooks(palette: PaletteEntry[], ctx: LookContext): BlockLook[] {
  return palette.map(([name, state]) => {
    if (AIR.has(name)) return { draw: "none", opaque: false, color: [0, 0, 0] };
    if (ctx.mode === "texture") return texturedLook(name, pickDescriptor(ctx.descriptors?.[name], state ?? {}), ctx.space ?? null);
    const cat = ctx.categories?.[name];
    const color = ctx.mode === "category" ? (cat ? (CATEGORY_COLORS[cat] ?? hashColor(cat)) : hashColor(name)) : [0.8, 0.8, 0.8];
    return { draw: "cube", opaque: true, color: color as Rgb };
  });
}

/**
 * Mode `source`: one look per source code, and the block array replaced by source codes (air stays empty), so the
 * mesher colours by where each cell's knowledge came from.
 */
export function sourceView(blocks: Uint16Array, sources: Uint8Array, palette: PaletteEntry[]): { blocks: Uint16Array; looks: BlockLook[] } {
  const air = palette.map(([n]) => AIR.has(n));
  const out = new Uint16Array(blocks.length);
  for (let i = 0; i < blocks.length; i++) out[i] = air[blocks[i] as number] ? 0 : (sources[i] as number);
  const names = ["unknown", "blueprint_plan", "inferred", "geo_scan", "placed", "inspect"];
  const looks: BlockLook[] = names.map((n, i) =>
    i === 0 ? { draw: "none", opaque: false, color: [0, 0, 0] } : { draw: "cube", opaque: true, color: SOURCE_COLORS[n] as Rgb },
  );
  return { blocks: out, looks };
}
