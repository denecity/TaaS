import { create } from "zustand";
import type { HealthFlag, Pose, Swarm, TurtleRecord } from "@/api/types";

interface FleetState {
  turtles: Record<number, TurtleRecord>;
  swarms: Record<string, Swarm>;
  loaded: boolean;
  setTurtles: (ts: TurtleRecord[]) => void;
  upsertTurtle: (t: TurtleRecord) => void;
  removeTurtle: (id: number) => void;
  setPose: (id: number, pose: Pose | null) => void;
  setHealth: (id: number, health: HealthFlag[]) => void;
  setOnline: (id: number, online: boolean) => void;
  setSwarms: (ss: Swarm[]) => void;
  upsertSwarm: (s: Swarm) => void;
  removeSwarm: (id: string) => void;
}

function patch(state: FleetState, id: number, p: Partial<TurtleRecord>): Partial<FleetState> {
  const t = state.turtles[id];
  if (!t) return {};
  return { turtles: { ...state.turtles, [id]: { ...t, ...p } } };
}

export const useFleet = create<FleetState>((set) => ({
  turtles: {},
  swarms: {},
  loaded: false,
  setTurtles: (ts) => set({ turtles: Object.fromEntries(ts.map((t) => [t.id, t])), loaded: true }),
  upsertTurtle: (t) => set((s) => ({ turtles: { ...s.turtles, [t.id]: t } })),
  removeTurtle: (id) =>
    set((s) => {
      const turtles = { ...s.turtles };
      delete turtles[id];
      return { turtles };
    }),
  setPose: (id, pose) => set((s) => patch(s, id, { pose })),
  setHealth: (id, health) => set((s) => patch(s, id, { health })),
  setOnline: (id, online) => set((s) => patch(s, id, { online, status: online ? s.turtles[id]?.status : "offline" })),
  setSwarms: (ss) => set({ swarms: Object.fromEntries(ss.map((x) => [x.id, x])) }),
  upsertSwarm: (x) => set((s) => ({ swarms: { ...s.swarms, [x.id]: x } })),
  removeSwarm: (id) =>
    set((s) => {
      const swarms = { ...s.swarms };
      delete swarms[id];
      return { swarms };
    }),
}));

export function turtleName(t: Pick<TurtleRecord, "id" | "label"> | undefined, id?: number): string {
  if (!t) return id == null ? "-" : `#${id}`;
  return t.label ? `${t.label} (#${t.id})` : `#${t.id}`;
}
