/**
 * Section mesher (runs in `workers/mesher.worker.ts`; pure, so it is unit tested directly).
 *
 * One quad per visible block face: a face is skipped when the neighbouring cell in the same section is a known opaque
 * block. Faces on the section border are always drawn. Unknown cells count as empty, so the edge of what turtles have
 * seen stays visible. Geometry is grouped by atlas page (`page = -1`: vertex colours only).
 */

export const SIZE = 16;
export const VOLUME = SIZE * SIZE * SIZE;

/** Face order: +x, -x, +y, -y, +z, -z (named as in block models). */
export const FACE_NAMES = ["east", "west", "up", "down", "south", "north"] as const;
export type FaceName = (typeof FACE_NAMES)[number];

/** `[u0, v0, u1, v1, page]` in 0..1 texture space (v grows downwards: textures are uploaded with `flipY = false`). */
export type UvRect = [number, number, number, number, number];
export type Rgb = [number, number, number];

export interface BlockLook {
  draw: "none" | "cube" | "cross";
  opaque: boolean;
  color: Rgb;
  /** Texture per face (cube) or `[rect]` (cross); absent → vertex colour only. */
  uvs?: (UvRect | null)[];
  /** Per face: multiply by `color` (grass, leaves). */
  tinted?: boolean[];
}

export interface MeshInput {
  blocks: Uint16Array;
  sources: Uint8Array;
  looks: BlockLook[];
  /** Section origin in world coordinates. */
  origin: [number, number, number];
}

export interface MeshGroup {
  page: number;
  positions: Float32Array;
  normals: Float32Array;
  uvs: Float32Array;
  colors: Float32Array;
  indices: Uint32Array;
}

export interface MeshOutput {
  groups: MeshGroup[];
  vertices: number;
  faces: number;
}

const NORMALS: Rgb[] = [
  [1, 0, 0],
  [-1, 0, 0],
  [0, 1, 0],
  [0, -1, 0],
  [0, 0, 1],
  [0, 0, -1],
];

/** Corners of each face, counter-clockwise seen from outside; corners 0-1 are the bottom edge for side faces. */
const CORNERS: number[][][] = [
  [
    [1, 0, 1],
    [1, 0, 0],
    [1, 1, 0],
    [1, 1, 1],
  ],
  [
    [0, 0, 0],
    [0, 0, 1],
    [0, 1, 1],
    [0, 1, 0],
  ],
  [
    [0, 1, 1],
    [1, 1, 1],
    [1, 1, 0],
    [0, 1, 0],
  ],
  [
    [0, 0, 0],
    [1, 0, 0],
    [1, 0, 1],
    [0, 0, 1],
  ],
  [
    [0, 0, 1],
    [1, 0, 1],
    [1, 1, 1],
    [0, 1, 1],
  ],
  [
    [1, 0, 0],
    [0, 0, 0],
    [0, 1, 0],
    [1, 1, 0],
  ],
];

/** Simple shading per face so shapes read without lighting. */
const SHADE = [0.8, 0.8, 1.0, 0.55, 0.9, 0.9];

/** Two crossed planes, each drawn from both sides. */
const CROSS: number[][][] = [
  [
    [0, 0, 0],
    [1, 0, 1],
    [1, 1, 1],
    [0, 1, 0],
  ],
  [
    [1, 0, 1],
    [0, 0, 0],
    [0, 1, 0],
    [1, 1, 1],
  ],
  [
    [1, 0, 0],
    [0, 0, 1],
    [0, 1, 1],
    [1, 1, 0],
  ],
  [
    [0, 0, 1],
    [1, 0, 0],
    [1, 1, 0],
    [0, 1, 1],
  ],
];

/** Growable typed-array buffers for one atlas page (plain-array pushes are too slow for the 10 ms budget). */
class Builder {
  private cap = 256;
  private n = 0;
  private positions = new Float32Array(this.cap * 3);
  private normals = new Float32Array(this.cap * 3);
  private uvs = new Float32Array(this.cap * 2);
  private colors = new Float32Array(this.cap * 3);

  private grow(): void {
    this.cap *= 2;
    const g = (a: Float32Array, w: number): Float32Array<ArrayBuffer> => {
      const b = new Float32Array(this.cap * w);
      b.set(a);
      return b;
    };
    this.positions = g(this.positions, 3);
    this.normals = g(this.normals, 3);
    this.uvs = g(this.uvs, 2);
    this.colors = g(this.colors, 3);
  }

  quad(corners: number[][], ox: number, oy: number, oz: number, n: Rgb, uv: UvRect | null, r: number, gr: number, bl: number): void {
    if (this.n + 4 > this.cap) this.grow();
    const u0 = uv ? uv[0] : 0;
    const v0 = uv ? uv[1] : 0;
    const u1 = uv ? uv[2] : 1;
    const v1 = uv ? uv[3] : 1;
    for (let k = 0; k < 4; k++) {
      const p = corners[k] as number[];
      const i3 = (this.n + k) * 3;
      const i2 = (this.n + k) * 2;
      this.positions[i3] = ox + (p[0] as number);
      this.positions[i3 + 1] = oy + (p[1] as number);
      this.positions[i3 + 2] = oz + (p[2] as number);
      this.normals[i3] = n[0];
      this.normals[i3 + 1] = n[1];
      this.normals[i3 + 2] = n[2];
      this.uvs[i2] = k === 0 || k === 3 ? u0 : u1;
      this.uvs[i2 + 1] = k < 2 ? v1 : v0;
      this.colors[i3] = r;
      this.colors[i3 + 1] = gr;
      this.colors[i3 + 2] = bl;
    }
    this.n += 4;
  }

  build(page: number): MeshGroup {
    const quads = this.n / 4;
    const indices = new Uint32Array(quads * 6);
    for (let q = 0; q < quads; q++) {
      const b = q * 4;
      indices.set([b, b + 1, b + 2, b, b + 2, b + 3], q * 6);
    }
    return {
      page,
      positions: this.positions.slice(0, this.n * 3),
      normals: this.normals.slice(0, this.n * 3),
      uvs: this.uvs.slice(0, this.n * 2),
      colors: this.colors.slice(0, this.n * 3),
      indices,
    };
  }
}

const WHITE: Rgb = [1, 1, 1];
const UP: Rgb = [0, 1, 0];

export function meshSection(input: MeshInput): MeshOutput {
  const { blocks, sources, looks, origin } = input;
  const builders = new Map<number, Builder>();
  const builder = (page: number): Builder => {
    let b = builders.get(page);
    if (!b) {
      b = new Builder();
      builders.set(page, b);
    }
    return b;
  };
  const lookAt = (i: number): BlockLook | undefined => (sources[i] ? looks[blocks[i] as number] : undefined);
  const solid = looks.map((l) => l.draw === "cube" && l.opaque);
  const opaqueAt = (x: number, y: number, z: number): boolean => {
    if (x < 0 || y < 0 || z < 0 || x >= SIZE || y >= SIZE || z >= SIZE) return false;
    const i = (y * SIZE + z) * SIZE + x;
    return sources[i] !== 0 && solid[blocks[i] as number] === true;
  };
  let faces = 0;
  for (let y = 0; y < SIZE; y++) {
    for (let z = 0; z < SIZE; z++) {
      for (let x = 0; x < SIZE; x++) {
        const look = lookAt((y * SIZE + z) * SIZE + x);
        if (!look || look.draw === "none") continue;
        const ox = origin[0] + x;
        const oy = origin[1] + y;
        const oz = origin[2] + z;
        if (look.draw === "cross") {
          const uv = look.uvs?.[0] ?? null;
          const b = builder(uv ? uv[4] : -1);
          const c = uv && !look.tinted?.[0] ? WHITE : look.color;
          for (const q of CROSS) b.quad(q, ox, oy, oz, UP, uv, c[0], c[1], c[2]);
          faces += CROSS.length;
          continue;
        }
        for (let f = 0; f < 6; f++) {
          const n = NORMALS[f] as Rgb;
          if (opaqueAt(x + n[0], y + n[1], z + n[2])) continue;
          const uv = look.uvs?.[f] ?? null;
          const base = uv && !look.tinted?.[f] ? WHITE : look.color;
          const s = SHADE[f] as number;
          builder(uv ? uv[4] : -1).quad(CORNERS[f] as number[][], ox, oy, oz, n, uv, base[0] * s, base[1] * s, base[2] * s);
          faces++;
        }
      }
    }
  }
  const groups = [...builders.entries()].sort((a, b) => a[0] - b[0]).map(([page, b]) => b.build(page));
  return { groups, vertices: faces * 4, faces };
}

/** Transferable buffers of a mesh (for `postMessage`). */
export function transferables(out: MeshOutput): ArrayBuffer[] {
  return out.groups.flatMap((g) => [g.positions, g.normals, g.uvs, g.colors, g.indices].map((a) => a.buffer as ArrayBuffer));
}
