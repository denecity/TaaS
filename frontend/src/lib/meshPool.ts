/** Sends meshing jobs to `workers/mesher.worker.ts` (meshes in-thread where workers don't exist). */
import type { MeshRequest, MeshResponse } from "@/workers/mesher.worker";
import { type MeshInput, meshSection } from "./mesher";

const POOL = Math.max(1, Math.min(4, (globalThis.navigator?.hardwareConcurrency ?? 2) - 1));
let workers: Worker[] | null = null;
let next = 0;
const waiting = new Map<string, (r: MeshResponse) => void>();

function pool(): Worker[] | null {
  if (typeof Worker === "undefined") return null;
  if (!workers) {
    workers = Array.from({ length: POOL }, () => {
      const w = new Worker(new URL("../workers/mesher.worker.ts", import.meta.url), { type: "module" });
      w.onmessage = (ev: MessageEvent<MeshResponse>) => {
        const key = `${ev.data.id}@${ev.data.version}`;
        const done = waiting.get(key);
        waiting.delete(key);
        done?.(ev.data);
      };
      return w;
    });
  }
  return workers;
}

export function meshAsync(id: string, version: number, input: MeshInput): Promise<MeshResponse> {
  const ws = pool();
  if (!ws) {
    const t0 = performance.now();
    return Promise.resolve({ id, version, out: meshSection(input), ms: performance.now() - t0 });
  }
  return new Promise((resolve) => {
    waiting.set(`${id}@${version}`, resolve);
    const req: MeshRequest = { id, version, input };
    const w = ws[next++ % ws.length] as Worker;
    w.postMessage(req, [input.blocks.buffer as ArrayBuffer, input.sources.buffer as ArrayBuffer]);
  });
}
