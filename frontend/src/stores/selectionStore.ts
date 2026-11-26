/** Cross-screen selection: a turtle, task, goal or block picked in one screen is highlighted in the others. */
import { create } from "zustand";

export interface BlockRef {
  dim: string;
  x: number;
  y: number;
  z: number;
}

interface SelectionState {
  turtleId: number | null;
  taskId: string | null;
  goalId: string | null;
  swarmId: string | null;
  block: BlockRef | null;
  selectTurtle: (id: number | null) => void;
  selectTask: (id: string | null) => void;
  selectGoal: (id: string | null) => void;
  selectSwarm: (id: string | null) => void;
  selectBlock: (b: BlockRef | null) => void;
}

export const useSelection = create<SelectionState>((set) => ({
  turtleId: null,
  taskId: null,
  goalId: null,
  swarmId: null,
  block: null,
  selectTurtle: (turtleId) => set({ turtleId }),
  selectTask: (taskId) => set({ taskId }),
  selectGoal: (goalId) => set({ goalId }),
  selectSwarm: (swarmId) => set({ swarmId }),
  selectBlock: (block) => set({ block }),
}));
