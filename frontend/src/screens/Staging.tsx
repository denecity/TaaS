import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { FlaskConicalIcon, HistoryIcon, PauseIcon, PlayIcon, PlusIcon, RotateCcwIcon, SendIcon, Trash2Icon, XIcon } from "lucide-react";
import { useEffect, useMemo, useState } from "react";
import { useSearchParams } from "react-router";
import { ApiError, api } from "@/api/client";
import type { Goal, GraphUpdated, GraphVersion, PatchOp, SimRun, Task, TaskLogEntry } from "@/api/types";
import { type GraphEdge, type GraphNode, GraphCanvas } from "@/components/GraphCanvas";
import { JsonView } from "@/components/JsonView";
import { Empty, ErrorNote, Field, KeyValue, NativeSelect, Screen, Section } from "@/components/layout";
import { defaultsOf, missingRequired, ParamForm } from "@/components/ParamForm";
import { STATUS_COLORS, StatusBadge } from "@/components/status";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { Dialog, DialogContent, DialogFooter, DialogHeader, DialogTitle } from "@/components/ui/overlays";
import { Checkbox, Label, ScrollArea, Tabs, TabsContent, TabsList, TabsTrigger } from "@/components/ui/primitives";
import { useCreateGoal, useGoalKinds, useGoals, useGraph, useSimRuns, useSkills, useSwarmList } from "@/hooks/queries";
import { describeOp, opTone } from "@/lib/patch";
import { ago, cn, duration } from "@/lib/utils";
import { turtleName, useFleet } from "@/stores/fleetStore";
import { useSelection } from "@/stores/selectionStore";
import { useTasks } from "@/stores/taskStore";

const FINISHED = new Set(["done", "failed", "cancelled"]);

/** Graph edits go out with the version they were made against; the store is updated first and rolled back on error. */
function useGraphPatch(graphId: string | undefined) {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: async ({ ops }: { ops: PatchOp[]; optimistic?: () => () => void }) => {
      const g = graphId ? useTasks.getState().graphs[graphId] : undefined;
      if (!g) throw new Error("graph not loaded");
      return api.patch<GraphUpdated>(`graphs/${g.id}`, { base_version: g.version, ops });
    },
    onMutate: ({ optimistic }) => ({ rollback: optimistic?.() }),
    onError: (_e, _v, ctx) => {
      ctx?.rollback?.();
      void qc.invalidateQueries({ queryKey: ["graph", graphId] });
    },
    onSuccess: () => void qc.invalidateQueries({ queryKey: ["graph", graphId] }),
  });
}

function NewGoalDialog({ swarmId, open, onOpenChange, onCreated }: { swarmId: string; open: boolean; onOpenChange: (o: boolean) => void; onCreated: (g: Goal) => void }) {
  const kinds = useGoalKinds();
  const [kind, setKind] = useState("mine_region");
  const info = kinds.data?.find((k) => k.kind === kind);
  const [params, setParams] = useState<Record<string, unknown>>({});
  const [title, setTitle] = useState("");
  useEffect(() => {
    if (info) setParams(defaultsOf(info.params_schema));
  }, [info]);
  const create = useCreateGoal();
  const missing = info ? missingRequired(info.params_schema, params) : [];
  return (
    <Dialog open={open} onOpenChange={onOpenChange}>
      <DialogContent className="max-h-[85vh] overflow-auto sm:max-w-xl">
        <DialogHeader>
          <DialogTitle>New goal</DialogTitle>
        </DialogHeader>
        <div className="grid grid-cols-2 gap-3">
          <Field label="Kind">
            <NativeSelect name="goal-kind" value={kind} onChange={(e) => setKind(e.target.value)}>
              {(kinds.data ?? []).map((k) => (
                <option key={k.kind}>{k.kind}</option>
              ))}
            </NativeSelect>
          </Field>
          <Field label="Title (optional)">
            <Input name="goal-title" value={title} onChange={(e) => setTitle(e.target.value)} />
          </Field>
        </div>
        {info ? <p className="text-sm text-muted-foreground">{info.description}</p> : null}
        {info ? <ParamForm schema={info.params_schema} value={params} onChange={setParams} /> : null}
        <ErrorNote error={create.error} />
        <DialogFooter>
          <Button
            disabled={!info || missing.length > 0 || create.isPending}
            onClick={() =>
              create.mutate(
                { swarm_id: swarmId, kind, params, title: title || null },
                {
                  onSuccess: (v) => {
                    onCreated(v.goal);
                    onOpenChange(false);
                  },
                },
              )
            }
          >
            Create draft
          </Button>
        </DialogFooter>
      </DialogContent>
    </Dialog>
  );
}

function AddTaskDialog({
  open,
  onOpenChange,
  onAdd,
  tasks,
}: {
  open: boolean;
  onOpenChange: (o: boolean) => void;
  onAdd: (op: PatchOp) => void;
  tasks: Task[];
}) {
  const skills = useSkills();
  const [skill, setSkill] = useState("");
  const info = skills.data?.find((s) => s.name === skill) ?? skills.data?.[0];
  const [params, setParams] = useState<Record<string, unknown>>({});
  const [title, setTitle] = useState("");
  const [deps, setDeps] = useState<string[]>([]);
  useEffect(() => {
    if (info) setParams(defaultsOf(info.params_schema));
  }, [info]);
  const missing = info ? missingRequired(info.params_schema, params) : [];
  return (
    <Dialog open={open} onOpenChange={onOpenChange}>
      <DialogContent className="max-h-[85vh] overflow-auto sm:max-w-xl">
        <DialogHeader>
          <DialogTitle>Add a task</DialogTitle>
        </DialogHeader>
        <div className="grid grid-cols-2 gap-3">
          <Field label="Skill">
            <NativeSelect name="task-skill" value={info?.name ?? ""} onChange={(e) => setSkill(e.target.value)}>
              {(skills.data ?? []).map((s) => (
                <option key={s.name}>{s.name}</option>
              ))}
            </NativeSelect>
          </Field>
          <Field label="Title">
            <Input value={title} placeholder={info?.name} onChange={(e) => setTitle(e.target.value)} />
          </Field>
        </div>
        {info ? <p className="text-sm text-muted-foreground">{info.description}</p> : null}
        {info?.requires?.length ? (
          <p className="text-xs text-muted-foreground">Needs: {info.requires.join(", ")}</p>
        ) : null}
        {info ? <ParamForm schema={info.params_schema} value={params} onChange={setParams} /> : null}
        {tasks.length ? (
          <Field label="Depends on">
            <div className="grid max-h-32 gap-1 overflow-auto">
              {tasks.map((t) => (
                <label key={t.id} className="flex items-center gap-2 text-sm">
                  <Checkbox
                    checked={deps.includes(t.id)}
                    onCheckedChange={(c) => setDeps(c ? [...deps, t.id] : deps.filter((d) => d !== t.id))}
                  />
                  {t.title}
                </label>
              ))}
            </div>
          </Field>
        ) : null}
        <DialogFooter>
          <Button
            disabled={!info || missing.length > 0}
            onClick={() => {
              if (!info) return;
              onAdd({ op: "add_task", task: { title: title || info.name, skill: info.name, params, depends_on: deps } });
              onOpenChange(false);
            }}
          >
            Add
          </Button>
        </DialogFooter>
      </DialogContent>
    </Dialog>
  );
}

function HistoryDialog({ graphId, open, onOpenChange }: { graphId: string; open: boolean; onOpenChange: (o: boolean) => void }) {
  const versions = useQuery({ queryKey: ["graph", graphId, "versions"], queryFn: () => api.get<GraphVersion[]>(`graphs/${graphId}/versions`), enabled: open });
  const [sel, setSel] = useState<number | null>(null);
  const list = versions.data ?? [];
  const cur = list.find((v) => v.version === sel) ?? list[list.length - 1];
  return (
    <Dialog open={open} onOpenChange={onOpenChange}>
      <DialogContent className="sm:max-w-3xl">
        <DialogHeader>
          <DialogTitle>Version history</DialogTitle>
        </DialogHeader>
        <div className="grid h-96 grid-cols-[12rem_1fr] gap-3">
          <ScrollArea className="rounded-md border">
            {list.map((v) => (
              <button
                key={v.version}
                type="button"
                className={cn("block w-full px-2 py-1.5 text-left text-sm hover:bg-accent", cur?.version === v.version && "bg-accent")}
                onClick={() => setSel(v.version)}
              >
                <div>v{v.version}</div>
                <div className="text-xs text-muted-foreground">
                  {v.author}, {ago(v.t)}
                </div>
              </button>
            ))}
          </ScrollArea>
          <ScrollArea className="rounded-md border p-2">
            {cur ? (
              <div className="space-y-1 font-mono text-xs">
                {((cur.patch.ops as Record<string, unknown>[] | undefined) ?? []).map((op, i) => (
                  <div key={i} className={opTone(op)}>
                    {describeOp(op)}
                  </div>
                ))}
                <JsonView value={cur.patch} className="mt-2" />
              </div>
            ) : (
              <Empty>No versions.</Empty>
            )}
          </ScrollArea>
        </div>
      </DialogContent>
    </Dialog>
  );
}

export function SimReport({ run }: { run: SimRun }) {
  return (
    <div className="space-y-3" data-sim-run={run.id}>
      <KeyValue
        rows={[
          ["Status", <StatusBadge key="s" status={run.status} />],
          ["Virtual time", duration((run.virtual_s ?? 0) * 1000)],
          ["Changed cells", String(run.changed_cells ?? 0)],
          ["Started", ago(run.created_at)],
        ]}
      />
      {run.error ? <ErrorNote error={new Error(run.error)} /> : null}
      <Section title="Tasks">
        <div className="space-y-1 text-sm">
          {(run.tasks ?? []).map((t) => (
            <div key={t.task_id} className="flex items-center gap-2">
              <StatusBadge status={t.status} />
              <span className="truncate">{t.title}</span>
              <span className="font-mono text-xs text-muted-foreground">{t.skill}</span>
              {t.error ? <span className="truncate text-xs text-destructive">{t.error}</span> : null}
            </div>
          ))}
        </div>
      </Section>
      <Section title="Turtles">
        <div className="space-y-1 text-sm">
          {(run.turtles ?? []).map((t) => (
            <div key={t.turtle_id}>
              #{t.turtle_id}: {t.moves} moves, {t.fuel_used ?? "?"} fuel
            </div>
          ))}
        </div>
      </Section>
    </div>
  );
}

function SimDialog({ runId, open, onOpenChange }: { runId: string | null; open: boolean; onOpenChange: (o: boolean) => void }) {
  const runs = useSimRuns();
  const run = runs.data?.find((r) => r.id === runId);
  return (
    <Dialog open={open} onOpenChange={onOpenChange}>
      <DialogContent className="max-h-[85vh] overflow-auto sm:max-w-xl">
        <DialogHeader>
          <DialogTitle>Dry run</DialogTitle>
        </DialogHeader>
        {run ? <SimReport run={run} /> : <p className="text-sm text-muted-foreground">Starting…</p>}
      </DialogContent>
    </Dialog>
  );
}

function TaskInspector({ task, goal, onPatch, patching }: { task: Task; goal: Goal; onPatch: (ops: PatchOp[], optimistic?: () => () => void) => void; patching: boolean }) {
  const skills = useSkills();
  const turtles = useFleet((s) => s.turtles);
  const schema = skills.data?.find((s) => s.name === task.skill)?.params_schema;
  const [params, setParams] = useState<Record<string, unknown>>(task.params ?? {});
  const [title, setTitle] = useState(task.title);
  const [maxAttempts, setMaxAttempts] = useState(task.max_attempts ?? 3);
  useEffect(() => {
    setParams(task.params ?? {});
    setTitle(task.title);
    setMaxAttempts(task.max_attempts ?? 3);
  }, [task.id, task.params, task.title, task.max_attempts]);
  const log = useQuery({ queryKey: ["task", task.id, "log"], queryFn: () => api.get<TaskLogEntry[]>(`tasks/${task.id}/log`, { limit: 200 }) });
  const act = useMutation({
    mutationFn: ({ what, body }: { what: string; body?: unknown }) => api.post<Task>(`tasks/${task.id}/${what}`, body),
    onSuccess: () => void log.refetch(),
  });
  const dirty = title !== task.title || maxAttempts !== (task.max_attempts ?? 3) || JSON.stringify(params) !== JSON.stringify(task.params ?? {});
  const editable = !FINISHED.has(task.status ?? "") && task.status !== "running";
  const save = () =>
    onPatch([{ op: "update_task", task_id: task.id, title, params, max_attempts: maxAttempts }], () => {
      const prev = useTasks.getState().editTask(task.graph_id, task.id, { title, params, max_attempts: maxAttempts });
      return () => {
        if (prev) useTasks.getState().editTask(task.graph_id, task.id, prev);
      };
    });
  return (
    <aside className="flex w-[24rem] shrink-0 flex-col border-l bg-card/40" data-task-inspector={task.id}>
      <div className="flex items-center gap-2 border-b px-3 py-2">
        <span className="truncate font-semibold">{task.title}</span>
        <StatusBadge status={task.status} className="ml-auto" />
      </div>
      <Tabs defaultValue="task" className="flex min-h-0 flex-1 flex-col">
        <TabsList className="mx-3 mt-2">
          <TabsTrigger value="task">Task</TabsTrigger>
          <TabsTrigger value="log">Log</TabsTrigger>
          <TabsTrigger value="raw">Raw</TabsTrigger>
        </TabsList>
        <ScrollArea className="min-h-0 flex-1">
          <TabsContent value="task" className="space-y-4 p-3">
            <div className="flex flex-wrap gap-1.5">
              <Button size="sm" variant="outline" disabled={task.status === "running" || task.status === "assigned"} onClick={() => act.mutate({ what: "retry", body: { reset_checkpoint: false } })}>
                <RotateCcwIcon /> Retry
              </Button>
              {task.status === "paused" ? (
                <Button size="sm" variant="outline" onClick={() => act.mutate({ what: "resume" })}>
                  <PlayIcon /> Resume
                </Button>
              ) : (
                <Button size="sm" variant="outline" disabled={FINISHED.has(task.status ?? "")} onClick={() => act.mutate({ what: "pause" })}>
                  <PauseIcon /> Pause
                </Button>
              )}
              <Button size="sm" variant="outline" disabled={FINISHED.has(task.status ?? "")} onClick={() => act.mutate({ what: "cancel" })}>
                <XIcon /> Cancel
              </Button>
              <Button
                size="sm"
                variant="outline"
                disabled={!editable || patching}
                onClick={() => onPatch([{ op: "remove_task", task_id: task.id, bridge: true }])}
              >
                <Trash2Icon /> Delete
              </Button>
            </div>
            <ErrorNote error={act.error} />
            <KeyValue
              rows={[
                ["Skill", <span key="s" className="font-mono text-xs">{task.skill}</span>],
                ["Goal", goal.title],
                ["Turtle", task.assigned_turtle != null ? turtleName(turtles[task.assigned_turtle], task.assigned_turtle) : task.last_turtle != null ? `last ${turtleName(turtles[task.last_turtle], task.last_turtle)}` : "none"],
                ["Attempts", `${task.attempts ?? 0} / ${task.max_attempts ?? "?"}`],
                ["Progress", task.progress != null ? `${Math.round(task.progress * 100)} % ${task.progress_note ?? ""}` : "-"],
                ["Created by", task.created_by ?? "?"],
              ]}
            />
            {task.error ? (
              <div className="rounded-md bg-destructive/10 p-2 text-xs">
                <div className="font-mono text-destructive">{task.error.code}</div>
                <div>{task.error.message}</div>
              </div>
            ) : null}
            <Field label="Preferred turtle">
              <NativeSelect
                value={task.preferred_turtle ?? ""}
                onChange={(e) => act.mutate({ what: "assign", body: { turtle_id: e.target.value ? Number(e.target.value) : null } })}
              >
                <option value="">any</option>
                {Object.values(turtles)
                  .filter((t) => t.swarm_id === task.swarm_id)
                  .map((t) => (
                    <option key={t.id} value={t.id}>
                      {turtleName(t)}
                    </option>
                  ))}
              </NativeSelect>
            </Field>
            <Section
              title="Parameters"
              actions={
                <Button size="sm" disabled={!dirty || !editable || patching} onClick={save}>
                  Save
                </Button>
              }
            >
              <Field label="Title">
                <Input value={title} disabled={!editable} onChange={(e) => setTitle(e.target.value)} />
              </Field>
              <Field label="Max attempts">
                <Input type="number" min={1} value={maxAttempts} disabled={!editable} onChange={(e) => setMaxAttempts(Number(e.target.value))} />
              </Field>
              {schema ? <ParamForm schema={schema} value={params} onChange={setParams} disabled={!editable} /> : <JsonView value={task.params} />}
            </Section>
            <Section title="Requirements">
              <JsonView value={task.requirements ?? {}} />
            </Section>
            {task.checkpoint ? (
              <Section title="Checkpoint">
                <JsonView value={task.checkpoint} />
              </Section>
            ) : null}
            {task.result !== undefined && task.result !== null ? (
              <Section title="Result">
                <JsonView value={task.result} />
              </Section>
            ) : null}
          </TabsContent>
          <TabsContent value="log" className="space-y-1 p-3 font-mono text-xs">
            {(log.data ?? []).map((e, i) => (
              <div key={i} className="rounded border p-1.5">
                <div className="flex gap-2">
                  <span>{e.event}</span>
                  <span className="ml-auto text-muted-foreground">{ago(e.t)}</span>
                </div>
                {e.data && Object.keys(e.data).length ? <div className="truncate text-muted-foreground">{JSON.stringify(e.data)}</div> : null}
              </div>
            ))}
          </TabsContent>
          <TabsContent value="raw" className="p-3">
            <JsonView value={task} />
          </TabsContent>
        </ScrollArea>
      </Tabs>
    </aside>
  );
}

export function StagingScreen() {
  const [params, setParams] = useSearchParams();
  const swarms = useSwarmList();
  const swarmId = params.get("swarm") ?? swarms[0]?.id ?? null;
  const goalsQ = useGoals(swarmId);
  const storeGoals = useTasks((s) => s.goals);
  const [showFinished, setShowFinished] = useState(false);
  const goals = useMemo(
    () =>
      Object.values(storeGoals)
        .filter((g) => g.swarm_id === swarmId && (showFinished || !FINISHED.has(g.status ?? "")))
        .sort((a, b) => (b.created_at ?? 0) - (a.created_at ?? 0)),
    [storeGoals, swarmId, showFinished],
  );
  const graphParam = params.get("graph");
  const goalId = params.get("goal") ?? (graphParam ? Object.values(storeGoals).find((g) => g.graph_id === graphParam)?.id : undefined) ?? null;
  const goal = goalId ? storeGoals[goalId] : undefined;
  const { graph } = useGraph(goal?.graph_id ?? graphParam);
  const taskId = params.get("task");
  const selectTask = useSelection((s) => s.selectTask);
  const progress = useTasks((s) => s.progress);
  const [newGoal, setNewGoal] = useState(false);
  const [addTask, setAddTask] = useState(false);
  const [history, setHistory] = useState(false);
  const [simRun, setSimRun] = useState<string | null>(null);
  const set = (k: string, v: string | null) =>
    setParams(
      (p) => {
        const n = new URLSearchParams(p);
        if (v === null) n.delete(k);
        else n.set(k, v);
        if (k === "swarm") {
          n.delete("goal");
          n.delete("graph");
          n.delete("task");
        }
        if (k === "goal") {
          n.delete("graph");
          n.delete("task");
        }
        return n;
      },
      { replace: true },
    );
  useEffect(() => selectTask(taskId), [taskId, selectTask]);
  const patch = useGraphPatch(graph?.id);
  const onPatch = (ops: PatchOp[], optimistic?: () => () => void) => patch.mutate({ ops, optimistic });
  const goalAct = useMutation({
    mutationFn: async (what: "commit" | "pause" | "resume" | "cancel" | "delete"): Promise<Goal | null> => {
      if (what !== "delete") return api.post<Goal>(`goals/${goal?.id}/${what}`);
      await api.del(`goals/${goal?.id}`);
      return null;
    },
    onSuccess: (r, what) => {
      if (what === "delete" && goal) {
        useTasks.getState().removeGoal(goal.id);
        set("goal", null);
      } else if (r) useTasks.getState().upsertGoal(r);
    },
  });
  const simulate = useMutation({
    mutationFn: () => api.post<SimRun>("sim/runs", { goal_id: goal?.id }),
    onSuccess: (r) => setSimRun(r.id),
  });
  const tasks = useMemo(() => Object.values(graph?.tasks ?? {}).sort((a, b) => (a.seq ?? 0) - (b.seq ?? 0)), [graph]);
  const nodes: GraphNode[] = useMemo(
    () =>
      tasks.map((t) => ({
        id: t.id,
        label: t.title,
        sub: `${t.skill}${t.assigned_turtle != null ? ` · #${t.assigned_turtle}` : ""}${(t.attempts ?? 0) > 1 ? ` · try ${t.attempts}` : ""}`,
        color: STATUS_COLORS[t.status ?? "pending"],
        progress: t.status === "running" ? (progress[t.id]?.progress ?? t.progress ?? 0) : null,
        badge: <StatusBadge status={t.status} />,
        height: 72,
      })),
    [tasks, progress],
  );
  const edges: GraphEdge[] = useMemo(
    () => tasks.flatMap((t) => (t.depends_on ?? []).map((d) => ({ source: d, target: t.id, animated: t.status === "running" }))),
    [tasks],
  );
  const task = taskId ? graph?.tasks[taskId] : undefined;
  const editable = goal && !FINISHED.has(goal.status ?? "");
  const conflict = patch.error instanceof ApiError && patch.error.status === 409;
  const counts = tasks.reduce<Record<string, number>>((acc, t) => ({ ...acc, [t.status ?? "pending"]: (acc[t.status ?? "pending"] ?? 0) + 1 }), {});
  return (
    <Screen title="Staging" className="flex overflow-hidden">
      <aside className="flex w-72 shrink-0 flex-col border-r">
        <div className="space-y-2 border-b p-3">
          <NativeSelect name="staging-swarm" className="w-full" value={swarmId ?? ""} onChange={(e) => set("swarm", e.target.value)}>
            {swarms.map((s) => (
              <option key={s.id} value={s.id}>
                {s.name}
              </option>
            ))}
          </NativeSelect>
          <div className="flex items-center gap-2">
            <Button size="sm" disabled={!swarmId} onClick={() => setNewGoal(true)}>
              <PlusIcon /> Goal
            </Button>
            <Label className="ml-auto flex items-center gap-1.5 text-xs text-muted-foreground">
              <Checkbox checked={showFinished} onCheckedChange={(c) => setShowFinished(c === true)} /> finished
            </Label>
          </div>
        </div>
        <ScrollArea className="min-h-0 flex-1">
          <div className="grid gap-1 p-2">
            {goals.map((g) => (
              <button
                key={g.id}
                type="button"
                data-goal={g.id}
                className={cn("rounded-md border p-2 text-left hover:bg-accent/40", g.id === goalId && "border-primary bg-accent/40")}
                onClick={() => set("goal", g.id)}
              >
                <div className="flex items-center gap-2">
                  <span className="truncate text-sm font-medium">{g.title}</span>
                  <StatusBadge status={g.status} className="ml-auto" />
                </div>
                <div className="text-xs text-muted-foreground">
                  {g.kind} · {g.created_by} · {ago(g.created_at)}
                </div>
              </button>
            ))}
            {!goals.length && !goalsQ.isLoading ? <Empty>No goals{swarmId ? "" : " (create a swarm first)"}.</Empty> : null}
          </div>
        </ScrollArea>
      </aside>
      <div className="flex min-w-0 flex-1 flex-col">
        {goal ? (
          <>
            <div className="flex flex-wrap items-center gap-2 border-b px-3 py-2">
              <span className="font-semibold">{goal.title}</span>
              <span data-goal-status={goal.status}>
                <StatusBadge status={goal.status} />
              </span>
              {graph ? <Badge variant="outline">v{graph.version}</Badge> : null}
              <span className="text-xs text-muted-foreground">
                {Object.entries(counts)
                  .map(([k, v]) => `${v} ${k}`)
                  .join(", ")}
              </span>
              <div className="ml-auto flex flex-wrap gap-1.5">
                {goal.status === "draft" ? (
                  <Button size="sm" onClick={() => goalAct.mutate("commit")} disabled={goalAct.isPending}>
                    <SendIcon /> Commit
                  </Button>
                ) : null}
                {goal.status === "running" || goal.status === "planned" ? (
                  <Button size="sm" variant="outline" onClick={() => goalAct.mutate("pause")}>
                    <PauseIcon /> Pause
                  </Button>
                ) : null}
                {goal.status === "paused" ? (
                  <Button size="sm" variant="outline" onClick={() => goalAct.mutate("resume")}>
                    <PlayIcon /> Resume
                  </Button>
                ) : null}
                <Button size="sm" variant="outline" disabled={!editable} onClick={() => setAddTask(true)}>
                  <PlusIcon /> Task
                </Button>
                <Button size="sm" variant="outline" disabled={!editable || simulate.isPending} onClick={() => simulate.mutate()}>
                  <FlaskConicalIcon /> Simulate
                </Button>
                <Button size="sm" variant="outline" disabled={!graph} onClick={() => setHistory(true)}>
                  <HistoryIcon /> History
                </Button>
                <Button size="sm" variant="outline" disabled={!editable} onClick={() => goalAct.mutate("cancel")}>
                  <XIcon /> Cancel
                </Button>
                <Button size="sm" variant="ghost" onClick={() => goalAct.mutate("delete")} aria-label="delete goal">
                  <Trash2Icon />
                </Button>
              </div>
            </div>
            <ErrorNote error={goalAct.error ?? simulate.error} />
            {patch.error ? (
              <div className="px-3 py-1">
                <ErrorNote error={patch.error} />
                {conflict ? <p className="text-xs text-muted-foreground">Someone else changed the graph; it was reloaded.</p> : null}
              </div>
            ) : null}
            <div className="min-h-0 flex-1">
              <GraphCanvas
                nodes={nodes}
                edges={edges}
                selected={taskId}
                onSelect={(id) => set("task", id)}
                onConnect={editable ? (source, target) =>
                  onPatch([{ op: "add_edge", task_id: target, depends_on: source }], () => {
                    const t = useTasks.getState().graphs[graph?.id ?? ""]?.tasks[target];
                    const prev = t ? useTasks.getState().editTask(t.graph_id, target, { depends_on: [...(t.depends_on ?? []), source] }) : undefined;
                    return () => prev && useTasks.getState().editTask(prev.graph_id, target, prev);
                  }) : undefined}
                onDeleteEdge={editable ? (source, target) =>
                  onPatch([{ op: "remove_edge", task_id: target, depends_on: source }], () => {
                    const t = useTasks.getState().graphs[graph?.id ?? ""]?.tasks[target];
                    const prev = t ? useTasks.getState().editTask(t.graph_id, target, { depends_on: (t.depends_on ?? []).filter((d) => d !== source) }) : undefined;
                    return () => prev && useTasks.getState().editTask(prev.graph_id, target, prev);
                  }) : undefined}
                onDeleteNode={editable ? (id) => onPatch([{ op: "remove_task", task_id: id, bridge: true }]) : undefined}
              />
            </div>
          </>
        ) : (
          <Empty>Select a goal, or create one (here or from the World, Items, Blueprints and Progression screens).</Empty>
        )}
      </div>
      {task && goal ? <TaskInspector key={task.id} task={task} goal={goal} onPatch={onPatch} patching={patch.isPending} /> : null}
      {newGoal && swarmId ? <NewGoalDialog swarmId={swarmId} open={newGoal} onOpenChange={setNewGoal} onCreated={(g) => set("goal", g.id)} /> : null}
      {addTask && graph ? <AddTaskDialog open={addTask} onOpenChange={setAddTask} tasks={tasks} onAdd={(op) => onPatch([op])} /> : null}
      {history && graph ? <HistoryDialog graphId={graph.id} open={history} onOpenChange={setHistory} /> : null}
      {simRun ? <SimDialog runId={simRun} open={!!simRun} onOpenChange={(o) => !o && setSimRun(null)} /> : null}
    </Screen>
  );
}
