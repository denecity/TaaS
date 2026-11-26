/**
 * Layered graph layout with elkjs. `layout()` runs it in `workers/layout.worker.ts`; where workers don't exist (tests)
 * it loads `layoutCore.ts` and runs it in-thread.
 */

export interface LayoutNode {
  id: string;
  width: number;
  height: number;
}

export interface LayoutEdge {
  id: string;
  source: string;
  target: string;
}

export interface LayoutRequest {
  nodes: LayoutNode[];
  edges: LayoutEdge[];
  direction?: "RIGHT" | "DOWN";
}

export type Positions = Record<string, { x: number; y: number }>;

let worker: Worker | null = null;
let seq = 0;
const pending = new Map<
  number,
  { resolve: (p: Positions) => void; reject: (e: Error) => void }
>();

function getWorker(): Worker | null {
  if (typeof Worker === "undefined") return null;
  if (!worker) {
    worker = new Worker(
      new URL("../workers/layout.worker.ts", import.meta.url),
      { type: "module" },
    );
    worker.onmessage = (
      ev: MessageEvent<{ seq: number; positions?: Positions; error?: string }>,
    ) => {
      const p = pending.get(ev.data.seq);
      if (!p) return;
      pending.delete(ev.data.seq);
      if (ev.data.positions) p.resolve(ev.data.positions);
      else p.reject(new Error(ev.data.error ?? "layout failed"));
    };
  }
  return worker;
}

export function layout(req: LayoutRequest): Promise<Positions> {
  const w = getWorker();
  if (!w) return import("./layoutCore").then((m) => m.runLayout(req));
  const id = ++seq;
  return new Promise((resolve, reject) => {
    pending.set(id, { resolve, reject });
    w.postMessage({ ...req, seq: id });
  });
}
