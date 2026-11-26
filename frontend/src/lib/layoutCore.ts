/** elkjs layered layout, kept apart from `layout.ts` so elk (1.4 MB) only loads in the worker or on demand. */
import ELK from "elkjs/lib/elk.bundled.js";
import type { LayoutRequest, Positions } from "./layout";

let elk: InstanceType<typeof ELK> | null = null;

export async function runLayout(req: LayoutRequest): Promise<Positions> {
  elk ??= new ELK();
  const ids = new Set(req.nodes.map((n) => n.id));
  const res = await elk.layout({
    id: "root",
    layoutOptions: {
      "elk.algorithm": "layered",
      "elk.direction": req.direction ?? "RIGHT",
      "elk.layered.spacing.nodeNodeBetweenLayers": "60",
      "elk.spacing.nodeNode": "24",
      "elk.layered.nodePlacement.strategy": "BRANDES_KOEPF",
    },
    children: req.nodes.map((n) => ({
      id: n.id,
      width: n.width,
      height: n.height,
    })),
    edges: req.edges
      .filter((e) => ids.has(e.source) && ids.has(e.target))
      .map((e) => ({ id: e.id, sources: [e.source], targets: [e.target] })),
  });
  const out: Positions = {};
  for (const c of res.children ?? []) out[c.id] = { x: c.x ?? 0, y: c.y ?? 0 };
  return out;
}
