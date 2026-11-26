/** Blueprint cells for the World screen's ghost, transformed as the server does (`Placement.to_world`). */
import type { BlueprintBlocks, Mirror, Rotation } from "@/api/types";

export const DONT_CARE = 65535;

export interface Cell {
  x: number;
  y: number;
  z: number;
  index: number;
}

/** Non-air cells in blueprint coordinates. Blocks are uint16 LE, ordered `[y][z][x]`. */
export function decodeBlueprint(bp: BlueprintBlocks, limit = 50_000): Cell[] {
  const bin = atob(bp.blocks);
  const { x: sx, y: sy, z: sz } = bp.size;
  const out: Cell[] = [];
  for (let y = 0; y < sy; y++) {
    for (let z = 0; z < sz; z++) {
      for (let x = 0; x < sx; x++) {
        const i = (y * sz + z) * sx + x;
        const v = bin.charCodeAt(i * 2) | (bin.charCodeAt(i * 2 + 1) << 8);
        if (v === 0 || v === DONT_CARE) continue;
        out.push({ x, y, z, index: v });
        if (out.length >= limit) return out;
      }
    }
  }
  return out;
}

/** Mirror first (left_right flips z, front_back flips x), then rotate clockwise around +Y, then offset. */
export function toWorld(
  c: { x: number; y: number; z: number },
  p: { x: number; y: number; z: number; rotation?: Rotation; mirror?: Mirror },
): [number, number, number] {
  let x = c.x;
  let z = c.z;
  if (p.mirror === "left_right") z = -z;
  if (p.mirror === "front_back") x = -x;
  for (let i = 0; i < (p.rotation ?? 0) / 90; i++) [x, z] = [-z, x];
  return [p.x + x, p.y + c.y, p.z + z];
}
