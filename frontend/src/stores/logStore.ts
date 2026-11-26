import { create } from "zustand";
import type { LogEntry, TurtleCommand } from "@/api/types";

export const MAX_LOG = 2000;
export const MAX_COMMANDS = 200;

export interface LogFilter {
  level: "DEBUG" | "INFO" | "WARNING" | "ERROR";
  text: string;
  turtleId: number | null;
  taskId: string | null;
}

const LEVELS = ["DEBUG", "INFO", "WARNING", "ERROR", "CRITICAL"];

interface LogState {
  entries: LogEntry[];
  /** Firmware requests per turtle (`turtle.command`), newest last. */
  commands: Record<number, TurtleCommand[]>;
  filter: LogFilter;
  paused: boolean;
  push: (e: LogEntry) => void;
  pushCommand: (c: TurtleCommand) => void;
  setFilter: (f: Partial<LogFilter>) => void;
  setPaused: (p: boolean) => void;
  clear: () => void;
}

export const useLogs = create<LogState>((set) => ({
  entries: [],
  commands: {},
  filter: { level: "INFO", text: "", turtleId: null, taskId: null },
  paused: false,
  push: (e) =>
    set((s) => {
      if (s.paused) return {};
      const entries = s.entries.length >= MAX_LOG ? s.entries.slice(s.entries.length - MAX_LOG + 1) : s.entries.slice();
      entries.push(e);
      return { entries };
    }),
  pushCommand: (c) =>
    set((s) => {
      const list = (s.commands[c.turtle_id] ?? []).slice(-(MAX_COMMANDS - 1));
      list.push(c);
      return { commands: { ...s.commands, [c.turtle_id]: list } };
    }),
  setFilter: (f) => set((s) => ({ filter: { ...s.filter, ...f } })),
  setPaused: (paused) => set({ paused }),
  clear: () => set({ entries: [] }),
}));

export function levelRank(level: string): number {
  const i = LEVELS.indexOf(level.toUpperCase());
  return i < 0 ? 1 : i;
}

export function filterLogs(entries: LogEntry[], f: LogFilter): LogEntry[] {
  const min = levelRank(f.level);
  const text = f.text.trim().toLowerCase();
  return entries.filter(
    (e) =>
      levelRank(e.level) >= min &&
      (f.turtleId == null || e.turtle_id === f.turtleId) &&
      (f.taskId == null || e.task_id === f.taskId) &&
      (!text || e.message.toLowerCase().includes(text) || e.logger.toLowerCase().includes(text)),
  );
}
