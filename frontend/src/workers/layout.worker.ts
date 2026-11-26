/// <reference lib="webworker" />
import type { LayoutRequest } from "@/lib/layout";
import { runLayout } from "@/lib/layoutCore";

const ctx = self as unknown as DedicatedWorkerGlobalScope;

ctx.onmessage = async (ev: MessageEvent<LayoutRequest & { seq: number }>) => {
  const { seq, ...req } = ev.data;
  try {
    ctx.postMessage({ seq, positions: await runLayout(req) });
  } catch (e) {
    ctx.postMessage({ seq, error: String(e) });
  }
};
