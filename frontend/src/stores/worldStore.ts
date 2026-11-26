/**
 * The world sections the World screen shows, decoded (`Uint16Array` palette indexes, `Uint8Array` sources), keyed by
 * `dim:sx,sy,sz`. Deltas from the hub edit them in place and bump the section's version so its mesh is rebuilt.
 */
import { create } from "zustand";
import type { DeltaCell, PaletteEntry, SectionData } from "@/api/types";

export const SECTION = 16;
export const SECTION_VOLUME = SECTION * SECTION * SECTION;

/** Source codes as stored per cell (`taas/world/observations.py`). */
export const SOURCES = ["unknown", "blueprint_plan", "inferred", "geo_scan", "placed", "inspect"] as const;
export type SourceName = (typeof SOURCES)[number];

export interface DecodedSection {
  dim: string;
  key: [number, number, number];
  palette: PaletteEntry[];
  blocks: Uint16Array;
  sources: Uint8Array;
  version: number;
}

export function sectionId(dim: string, key: readonly number[]): string {
  return `${dim}:${key[0]},${key[1]},${key[2]}`;
}

export function sectionKeyOf(x: number, y: number, z: number): [number, number, number] {
  return [Math.floor(x / SECTION), Math.floor(y / SECTION), Math.floor(z / SECTION)];
}

export function localIndex(x: number, y: number, z: number): number {
  const m = (v: number) => ((v % SECTION) + SECTION) % SECTION;
  return (m(y) * SECTION + m(z)) * SECTION + m(x);
}

function b64bytes(s: string): Uint8Array {
  const bin = atob(s);
  const out = new Uint8Array(bin.length);
  for (let i = 0; i < bin.length; i++) out[i] = bin.charCodeAt(i);
  return out;
}

export function decodeSection(dim: string, s: SectionData): DecodedSection {
  const raw = b64bytes(s.blocks);
  const blocks = new Uint16Array(SECTION_VOLUME);
  const view = new DataView(raw.buffer, raw.byteOffset, raw.byteLength);
  for (let i = 0; i < Math.min(SECTION_VOLUME, raw.length / 2); i++) blocks[i] = view.getUint16(i * 2, true);
  const src = b64bytes(s.sources);
  const sources = new Uint8Array(SECTION_VOLUME);
  sources.set(src.subarray(0, SECTION_VOLUME));
  const key = s.key as [number, number, number];
  return { dim, key: [key[0], key[1], key[2]], palette: s.palette as PaletteEntry[], blocks, sources, version: 0 };
}

function stateKey(state: Record<string, string> | null | undefined): string {
  if (!state) return "";
  return Object.keys(state)
    .sort()
    .map((k) => `${k}=${state[k]}`)
    .join(",");
}

function paletteIndex(sec: DecodedSection, name: string, state: Record<string, string> | null | undefined): number {
  const want = stateKey(state);
  const i = sec.palette.findIndex(([n, st]) => n === name && stateKey(st) === want);
  if (i >= 0) return i;
  sec.palette = [...sec.palette, [name, state ?? {}]];
  return sec.palette.length - 1;
}

export interface CellInfo {
  block: string | null;
  state: Record<string, string>;
  source: SourceName;
}

interface WorldState {
  sections: Record<string, DecodedSection>;
  dim: string;
  setDim: (dim: string) => void;
  /** Replaces every section of `dim` (the hub's answer to a region subscription). */
  setSections: (dim: string, data: SectionData[]) => void;
  applyDelta: (dim: string, cells: DeltaCell[]) => void;
  clear: () => void;
}

export const useWorld = create<WorldState>((set) => ({
  sections: {},
  dim: "minecraft:overworld",
  setDim: (dim) => set({ dim }),
  setSections: (dim, data) =>
    set((s) => {
      const sections: Record<string, DecodedSection> = {};
      for (const [id, sec] of Object.entries(s.sections)) if (sec.dim !== dim) sections[id] = sec;
      for (const d of data) {
        const sec = decodeSection(dim, d);
        sections[sectionId(dim, sec.key)] = sec;
      }
      return { sections };
    }),
  applyDelta: (dim, cells) =>
    set((s) => {
      const sections = { ...s.sections };
      const touched = new Set<string>();
      for (const c of cells) {
        const key = sectionKeyOf(c.x, c.y, c.z);
        const id = sectionId(dim, key);
        let sec = sections[id];
        if (!sec) {
          sec = {
            dim,
            key,
            palette: [["minecraft:air", {}]],
            blocks: new Uint16Array(SECTION_VOLUME),
            sources: new Uint8Array(SECTION_VOLUME),
            version: 0,
          };
        } else if (!touched.has(id)) {
          sec = { ...sec, blocks: sec.blocks.slice(), sources: sec.sources.slice() };
        }
        sections[id] = sec;
        touched.add(id);
        const i = localIndex(c.x, c.y, c.z);
        const src = SOURCES.indexOf(c.source as SourceName);
        if (c.block === null || src <= 0) {
          sec.blocks[i] = 0;
          sec.sources[i] = 0;
        } else {
          sec.blocks[i] = paletteIndex(sec, c.block, c.state);
          sec.sources[i] = src;
        }
      }
      for (const id of touched) {
        const sec = sections[id];
        if (sec) sections[id] = { ...sec, version: sec.version + 1 };
      }
      return { sections };
    }),
  clear: () => set({ sections: {} }),
}));

export function cellAt(sections: Record<string, DecodedSection>, dim: string, x: number, y: number, z: number): CellInfo {
  const sec = sections[sectionId(dim, sectionKeyOf(x, y, z))];
  if (!sec) return { block: null, state: {}, source: "unknown" };
  const i = localIndex(x, y, z);
  const src = sec.sources[i] ?? 0;
  if (src === 0) return { block: null, state: {}, source: "unknown" };
  const [name, state] = sec.palette[sec.blocks[i] ?? 0] ?? ["minecraft:air", {}];
  return { block: name, state, source: SOURCES[src] ?? "unknown" };
}
