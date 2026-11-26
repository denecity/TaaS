/// <reference lib="webworker" />
import { type MeshInput, type MeshOutput, meshSection, transferables } from "@/lib/mesher";

export interface MeshRequest {
  id: string;
  version: number;
  input: MeshInput;
}

export interface MeshResponse {
  id: string;
  version: number;
  out: MeshOutput;
  ms: number;
}

const ctx = self as unknown as DedicatedWorkerGlobalScope;

ctx.onmessage = (ev: MessageEvent<MeshRequest>) => {
  const { id, version, input } = ev.data;
  const t0 = performance.now();
  const out = meshSection(input);
  const msg: MeshResponse = { id, version, out, ms: performance.now() - t0 };
  ctx.postMessage(msg, transferables(out));
};
