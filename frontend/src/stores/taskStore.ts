import { create } from "zustand";
import type { Goal, GraphUpdated, GraphView, Task, TaskProgressed, TaskUpdated } from "@/api/types";

interface TaskState {
  goals: Record<string, Goal>;
  graphs: Record<string, GraphView>;
  /** Graphs whose server version moved past the one held here (structural change: refetch). */
  stale: Record<string, number>;
  progress: Record<string, TaskProgressed>;
  setGoals: (gs: Goal[]) => void;
  upsertGoal: (g: Goal) => void;
  removeGoal: (id: string) => void;
  setGraph: (g: GraphView) => void;
  /** Applies `task.updated`: the task replaces the held copy (if its graph is loaded). */
  applyTask: (e: TaskUpdated) => void;
  applyGraph: (e: GraphUpdated) => void;
  setProgress: (p: TaskProgressed) => void;
  /** Local edit ahead of the server (graph edits are optimistic); returns the previous task for rollback. */
  editTask: (graphId: string, taskId: string, p: Partial<Task>) => Task | undefined;
}

export const useTasks = create<TaskState>((set, get) => ({
  goals: {},
  graphs: {},
  stale: {},
  progress: {},
  setGoals: (gs) =>
    set((s) => {
      const goals = { ...s.goals };
      for (const g of gs) goals[g.id] = g;
      return { goals };
    }),
  upsertGoal: (g) => set((s) => ({ goals: { ...s.goals, [g.id]: g } })),
  removeGoal: (id) =>
    set((s) => {
      const goals = { ...s.goals };
      const gone = goals[id];
      delete goals[id];
      const graphs = { ...s.graphs };
      if (gone) delete graphs[gone.graph_id];
      return { goals, graphs };
    }),
  setGraph: (g) =>
    set((s) => {
      const stale = { ...s.stale };
      if ((stale[g.id] ?? -1) <= g.version) delete stale[g.id];
      return { graphs: { ...s.graphs, [g.id]: g }, stale };
    }),
  applyTask: (e) =>
    set((s) => {
      const g = s.graphs[e.task.graph_id];
      if (!g) return {};
      const progress = { ...s.progress };
      if (e.task.status !== "running") delete progress[e.task.id];
      return { graphs: { ...s.graphs, [g.id]: { ...g, tasks: { ...g.tasks, [e.task.id]: e.task } } }, progress };
    }),
  applyGraph: (e) =>
    set((s) => {
      const g = s.graphs[e.graph_id];
      if (!g || g.version >= e.version) return {};
      const removed = e.removed ?? [];
      if (removed.length && !(e.added ?? []).length && !(e.updated ?? []).length) {
        const tasks = { ...g.tasks };
        for (const id of removed) delete tasks[id];
        for (const t of Object.values(tasks)) {
          if (t.depends_on?.some((d) => removed.includes(d))) {
            tasks[t.id] = { ...t, depends_on: t.depends_on.filter((d) => !removed.includes(d)) };
          }
        }
        return { graphs: { ...s.graphs, [g.id]: { ...g, tasks, version: e.version } }, stale: { ...s.stale, [g.id]: e.version } };
      }
      return { stale: { ...s.stale, [g.id]: e.version } };
    }),
  setProgress: (p) => set((s) => ({ progress: { ...s.progress, [p.task_id]: p } })),
  editTask: (graphId, taskId, p) => {
    const g = get().graphs[graphId];
    const prev = g?.tasks[taskId];
    if (!g || !prev) return undefined;
    set((s) => ({ graphs: { ...s.graphs, [graphId]: { ...g, tasks: { ...g.tasks, [taskId]: { ...prev, ...p } } } } }));
    return prev;
  },
}));

export function findTask(taskId: string | null | undefined): Task | undefined {
  if (!taskId) return undefined;
  for (const g of Object.values(useTasks.getState().graphs)) {
    const t = g.tasks[taskId];
    if (t) return t;
  }
  return undefined;
}
