import { beforeEach, describe, expect, it } from "vitest";
import type { GraphView, LogEntry, SectionData, Task, TurtleRecord } from "@/api/types";
import { useFleet } from "./fleetStore";
import { filterLogs, MAX_LOG, useLogs } from "./logStore";
import { useTasks } from "./taskStore";
import { cellAt, decodeSection, localIndex, SECTION_VOLUME, sectionId, useWorld } from "./worldStore";

const turtle = (id: number, extra: Partial<TurtleRecord> = {}): TurtleRecord => ({ id, online: true, status: "idle", ...extra }) as TurtleRecord;

const task = (id: string, extra: Partial<Task> = {}): Task =>
  ({ id, graph_id: "g1", swarm_id: "s1", title: id, skill: "move_to", status: "pending", depends_on: [], ...extra }) as Task;

const graph = (tasks: Task[], version = 1): GraphView => ({ id: "g1", goal_id: "goal1", swarm_id: "s1", version, tasks: Object.fromEntries(tasks.map((t) => [t.id, t])) });

function b64(bytes: Uint8Array): string {
  let s = "";
  for (const b of bytes) s += String.fromCharCode(b);
  return btoa(s);
}

function section(key: [number, number, number], fill: (i: number) => [number, number]): SectionData {
  const blocks = new Uint8Array(SECTION_VOLUME * 2);
  const sources = new Uint8Array(SECTION_VOLUME);
  for (let i = 0; i < SECTION_VOLUME; i++) {
    const [b, s] = fill(i);
    blocks[i * 2] = b & 0xff;
    blocks[i * 2 + 1] = b >> 8;
    sources[i] = s;
  }
  return {
    key,
    palette: [
      ["minecraft:air", {}],
      ["minecraft:stone", {}],
    ],
    blocks: b64(blocks),
    sources: b64(sources),
    known: SECTION_VOLUME,
  };
}

beforeEach(() => {
  useFleet.setState({ turtles: {}, swarms: {}, loaded: false });
  useTasks.setState({ goals: {}, graphs: {}, stale: {}, progress: {} });
  useWorld.setState({ sections: {}, dim: "minecraft:overworld" });
  useLogs.setState({ entries: [], commands: {}, paused: false });
});

describe("fleetStore", () => {
  it("keeps turtles by id and applies pose, health and offline events", () => {
    const f = useFleet.getState();
    f.setTurtles([turtle(1), turtle(2)]);
    f.setPose(1, { x: 1, y: 2, z: 3, heading: 1, source: "gps", fix_source: "gps" } as TurtleRecord["pose"] & object);
    f.setHealth(2, [{ kind: "low_fuel", message: "low", since: 0 }]);
    f.setOnline(2, false);
    f.setPose(99, null); // unknown turtle: ignored
    const s = useFleet.getState();
    expect(s.loaded).toBe(true);
    expect(s.turtles[1]?.pose?.x).toBe(1);
    expect(s.turtles[2]?.health?.[0]?.kind).toBe("low_fuel");
    expect(s.turtles[2]?.status).toBe("offline");
    expect(s.turtles[99]).toBeUndefined();
    f.removeTurtle(1);
    expect(Object.keys(useFleet.getState().turtles)).toEqual(["2"]);
  });
});

describe("taskStore", () => {
  it("replaces tasks from task.updated and marks graphs stale on structural changes", () => {
    const t = useTasks.getState();
    t.setGraph(graph([task("a"), task("b", { depends_on: ["a"] })]));
    t.setProgress({ task_id: "a", graph_id: "g1", turtle_id: 1, progress: 0.5, note: null });
    t.applyTask({ task: task("a", { status: "done" }), goal_id: "goal1", previous_status: "running" });
    expect(useTasks.getState().graphs.g1?.tasks.a?.status).toBe("done");
    expect(useTasks.getState().progress.a).toBeUndefined();
    t.applyTask({ task: { ...task("x"), graph_id: "other" }, goal_id: "goal2", previous_status: null }); // graph not loaded: ignored
    t.applyGraph({ graph_id: "g1", goal_id: "goal1", swarm_id: "s1", version: 2, added: ["c"], removed: [], updated: [], author: "operator" });
    expect(useTasks.getState().stale.g1).toBe(2);
    t.setGraph(graph([task("a"), task("b"), task("c")], 2));
    expect(useTasks.getState().stale.g1).toBeUndefined();
  });

  it("drops removed tasks and their edges without a refetch", () => {
    const t = useTasks.getState();
    t.setGraph(graph([task("a"), task("b", { depends_on: ["a"] })]));
    t.applyGraph({ graph_id: "g1", goal_id: "goal1", swarm_id: "s1", version: 2, added: [], removed: ["a"], updated: [], author: "operator" });
    const g = useTasks.getState().graphs.g1;
    expect(Object.keys(g?.tasks ?? {})).toEqual(["b"]);
    expect(g?.tasks.b?.depends_on).toEqual([]);
    expect(g?.version).toBe(2);
  });

  it("edits optimistically and rolls back", () => {
    const t = useTasks.getState();
    t.setGraph(graph([task("a")]));
    const prev = t.editTask("g1", "a", { title: "renamed" });
    expect(useTasks.getState().graphs.g1?.tasks.a?.title).toBe("renamed");
    if (prev) t.editTask("g1", "a", prev);
    expect(useTasks.getState().graphs.g1?.tasks.a?.title).toBe("a");
    expect(t.editTask("g1", "missing", {})).toBeUndefined();
  });

  it("removes a goal with its graph", () => {
    const t = useTasks.getState();
    t.upsertGoal({ id: "goal1", swarm_id: "s1", kind: "custom", title: "x", graph_id: "g1" } as never);
    t.setGraph(graph([task("a")]));
    t.removeGoal("goal1");
    expect(useTasks.getState().goals).toEqual({});
    expect(useTasks.getState().graphs).toEqual({});
  });
});

describe("worldStore", () => {
  it("decodes sections and reads cells", () => {
    const data = section([0, 3, 0], (i) => (i === localIndex(1, 63, 2) ? [1, 5] : [0, 0]));
    const dec = decodeSection("minecraft:overworld", data);
    expect(dec.blocks[localIndex(1, 63, 2)]).toBe(1);
    useWorld.getState().setSections("minecraft:overworld", [data]);
    const s = useWorld.getState().sections;
    expect(Object.keys(s)).toEqual([sectionId("minecraft:overworld", [0, 3, 0])]);
    expect(cellAt(s, "minecraft:overworld", 1, 63, 2)).toEqual({ block: "minecraft:stone", state: {}, source: "inspect" });
    expect(cellAt(s, "minecraft:overworld", 2, 63, 2).source).toBe("unknown");
    expect(cellAt(s, "taas:sim_1", 1, 63, 2).block).toBeNull();
  });

  it("applies deltas, growing the palette and creating sections", () => {
    const w = useWorld.getState();
    w.setSections("minecraft:overworld", [section([0, 3, 0], () => [1, 5])]);
    const before = useWorld.getState().sections[sectionId("minecraft:overworld", [0, 3, 0])];
    w.applyDelta("minecraft:overworld", [
      { x: 0, y: 48, z: 0, block: null, state: null, source: "inspect" },
      { x: 1, y: 48, z: 0, block: "minecraft:furnace", state: { facing: "north" }, source: "placed" },
      { x: -1, y: 48, z: -1, block: "minecraft:dirt", state: null, source: "geo_scan" },
    ]);
    const s = useWorld.getState().sections;
    const after = s[sectionId("minecraft:overworld", [0, 3, 0])];
    expect(after?.version).toBe((before?.version ?? 0) + 1);
    expect(before?.blocks[0]).toBe(1); // the old arrays are untouched
    expect(cellAt(s, "minecraft:overworld", 0, 48, 0).source).toBe("unknown");
    expect(cellAt(s, "minecraft:overworld", 1, 48, 0)).toEqual({ block: "minecraft:furnace", state: { facing: "north" }, source: "placed" });
    expect(cellAt(s, "minecraft:overworld", -1, 48, -1).block).toBe("minecraft:dirt");
    expect(s[sectionId("minecraft:overworld", [-1, 3, -1])]).toBeDefined();
  });

  it("replaces only the sections of the dimension it is given", () => {
    const w = useWorld.getState();
    w.setSections("minecraft:overworld", [section([0, 3, 0], () => [1, 5])]);
    w.setSections("taas:sim_1", [section([0, 3, 0], () => [1, 5])]);
    w.setSections("minecraft:overworld", []);
    expect(Object.keys(useWorld.getState().sections)).toEqual([sectionId("taas:sim_1", [0, 3, 0])]);
  });
});

describe("logStore", () => {
  const entry = (i: number, extra: Partial<LogEntry> = {}): LogEntry => ({ t: i, level: "INFO", logger: "taas.x", message: `m${i}`, request_id: null, swarm_id: null, task_id: null, turtle_id: null, ...extra });

  it("keeps the newest entries up to the cap", () => {
    const l = useLogs.getState();
    for (let i = 0; i < MAX_LOG + 10; i++) l.push(entry(i));
    const e = useLogs.getState().entries;
    expect(e).toHaveLength(MAX_LOG);
    expect(e[0]?.t).toBe(10);
    l.setPaused(true);
    l.push(entry(99999));
    expect(useLogs.getState().entries.at(-1)?.t).toBe(MAX_LOG + 9);
  });

  it("filters by level, text, turtle and task", () => {
    const entries = [entry(1, { level: "DEBUG" }), entry(2, { level: "WARNING", turtle_id: 3 }), entry(3, { level: "ERROR", task_id: "t1", message: "boom" })];
    const base = { level: "INFO" as const, text: "", turtleId: null, taskId: null };
    expect(filterLogs(entries, base).map((e) => e.t)).toEqual([2, 3]);
    expect(filterLogs(entries, { ...base, turtleId: 3 }).map((e) => e.t)).toEqual([2]);
    expect(filterLogs(entries, { ...base, taskId: "t1" }).map((e) => e.t)).toEqual([3]);
    expect(filterLogs(entries, { ...base, text: "BOOM" }).map((e) => e.t)).toEqual([3]);
    expect(filterLogs(entries, { ...base, level: "DEBUG" })).toHaveLength(3);
  });

  it("keeps command logs per turtle", () => {
    const l = useLogs.getState();
    l.pushCommand({ turtle_id: 1, request_id: "r1", kind: "exec", src: "x", ok: true, ms: 3, values: [], error: null, error_kind: null });
    expect(useLogs.getState().commands[1]).toHaveLength(1);
  });
});
