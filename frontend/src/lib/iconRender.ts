/**
 * Browser-side item icon for items without a pre-rendered one: an isometric cube (or a flat cross texture) drawn on a
 * canvas from the atlas and the block's render descriptor. Returns null when there is nothing to draw.
 */
import { api, enc } from "@/api/client";
import type { AtlasIndex, ItemDetail } from "@/api/types";
import { fetchDescriptors } from "@/hooks/queries";
import { pickDescriptor } from "./looks";

let atlasPromise: Promise<AtlasIndex | null> | null = null;
const pages = new Map<number, Promise<HTMLImageElement | null>>();
const rendered = new Map<string, Promise<string | null>>();

function atlas(): Promise<AtlasIndex | null> {
  atlasPromise ??= api.get<AtlasIndex>("content/atlas").catch(() => null);
  return atlasPromise;
}

function page(n: number): Promise<HTMLImageElement | null> {
  let p = pages.get(n);
  if (!p) {
    p = new Promise((resolve) => {
      const img = new Image();
      img.onload = () => resolve(img);
      img.onerror = () => resolve(null);
      img.src = `/api/content/atlas/page_${n}.png`;
    });
    pages.set(n, p);
  }
  return p;
}

/** Forget cached atlas pages and icons (after the content snapshot changes). */
export function resetIconCache(): void {
  atlasPromise = null;
  pages.clear();
  rendered.clear();
}

type Face = { tex: string | null | undefined; tint: boolean };
const FOLIAGE = "rgb(120,184,77)";
const S = 64;

async function drawFace(
  ctx: CanvasRenderingContext2D,
  idx: AtlasIndex,
  face: Face,
  poly: [number, number][],
  m: [number, number, number, number, number, number],
  shade: number,
): Promise<void> {
  const e = face.tex ? idx.textures[face.tex] : undefined;
  if (!e) return;
  const img = await page(e.page);
  if (!img) return;
  const fh = e.frames && e.frames > 1 ? e.h / e.frames : e.h;
  ctx.save();
  ctx.beginPath();
  poly.forEach(([x, y], i) => (i ? ctx.lineTo(x, y) : ctx.moveTo(x, y)));
  ctx.closePath();
  ctx.clip();
  ctx.setTransform(m[0] / e.w, m[1] / e.w, m[2] / fh, m[3] / fh, m[4], m[5]);
  ctx.imageSmoothingEnabled = false;
  ctx.drawImage(img, e.x, e.y, e.w, fh, 0, 0, e.w, fh);
  ctx.setTransform(1, 0, 0, 1, 0, 0);
  if (face.tint) {
    ctx.globalCompositeOperation = "multiply";
    ctx.fillStyle = FOLIAGE;
    ctx.fillRect(0, 0, S, S);
  }
  if (shade > 0) {
    ctx.globalCompositeOperation = "source-atop";
    ctx.fillStyle = `rgba(0,0,0,${shade})`;
    ctx.fillRect(0, 0, S, S);
  }
  ctx.restore();
}

async function render(item: string): Promise<string | null> {
  const canvas = typeof document !== "undefined" ? document.createElement("canvas") : null;
  const ctx = canvas?.getContext?.("2d") ?? null;
  if (!canvas || !ctx) return null;
  const detail = await api.get<ItemDetail>(`content/items/${enc(item)}`).catch(() => null);
  const block = detail?.item.block ?? item;
  const [idx, descs] = await Promise.all([atlas(), fetchDescriptors([block])]);
  const d = pickDescriptor(descs[block], {});
  if (!idx || !d) return null;
  canvas.width = S;
  canvas.height = S;
  if (d.kind === "cross") {
    await drawFace(ctx, idx, { tex: d.texture, tint: !!d.tint }, [[0, 0], [S, 0], [S, S], [0, S]], [S, 0, 0, S, 0, 0], 0);
  } else if (d.kind === "cube") {
    const f = (n: string): Face => ({ tex: d.faces[n]?.texture, tint: (d.faces[n]?.tint ?? -1) >= 0 });
    await drawFace(ctx, idx, f("up"), [[32, 4], [60, 18], [32, 32], [4, 18]], [28, -14, 28, 14, 4, 18], 0);
    await drawFace(ctx, idx, f("south"), [[4, 18], [32, 32], [32, 60], [4, 46]], [28, 14, 0, 28, 4, 18], 0.2);
    await drawFace(ctx, idx, f("east"), [[32, 32], [60, 18], [60, 46], [32, 60]], [28, -14, 0, 28, 32, 32], 0.35);
  } else {
    const tex =
      d.kind === "other" ? d.particle : d.kind === "multipart" ? null : Object.values(d.textures ?? {})[0];
    if (!tex) return null;
    await drawFace(ctx, idx, { tex, tint: false }, [[8, 8], [56, 8], [56, 56], [8, 56]], [48, 0, 0, 48, 8, 8], 0);
  }
  return canvas.toDataURL("image/png");
}

export function renderItemIcon(item: string): Promise<string | null> {
  let p = rendered.get(item);
  if (!p) {
    p = render(item).catch(() => null);
    rendered.set(item, p);
  }
  return p;
}
