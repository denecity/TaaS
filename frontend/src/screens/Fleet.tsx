import { useMutation, useQuery } from "@tanstack/react-query";
import {
  BotIcon,
  MoreHorizontalIcon,
  PlayIcon,
  PlusIcon,
  RefreshCwIcon,
  SquareIcon,
  Trash2Icon,
} from "lucide-react";
import { useEffect, useMemo, useState } from "react";
import { Link } from "react-router";
import { api, errorText } from "@/api/client";
import { loadFleet } from "@/api/live";
import type {
  ContainerView,
  ExecOut,
  LiveSim,
  Swarm,
  SwarmPolicies,
  Task,
  TurtleRecord,
} from "@/api/types";
import { ItemIcon } from "@/components/ItemIcon";
import { JsonView } from "@/components/JsonView";
import {
  Empty,
  ErrorNote,
  Field,
  KeyValue,
  NativeSelect,
  Screen,
  Section,
} from "@/components/layout";
import { ParamForm } from "@/components/ParamForm";
import {
  FuelBar,
  HealthFlags,
  PoseBadge,
  ProgressBar,
  StatusBadge,
} from "@/components/status";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Card } from "@/components/ui/card";
import { Input, Textarea } from "@/components/ui/input";
import {
  Dialog,
  DialogContent,
  DialogFooter,
  DialogHeader,
  DialogTitle,
  DropdownMenu,
  DropdownMenuContent,
  DropdownMenuItem,
  DropdownMenuTrigger,
} from "@/components/ui/overlays";
import {
  ScrollArea,
  Tabs,
  TabsContent,
  TabsList,
  TabsTrigger,
} from "@/components/ui/primitives";
import {
  useContainers,
  useLiveSims,
  useSchema,
  useSwarmList,
} from "@/hooks/queries";
import { turtleName, useFleet } from "@/stores/fleetStore";
import { useLogs } from "@/stores/logStore";
import { useSelection } from "@/stores/selectionStore";
import { useTasks } from "@/stores/taskStore";
import { ago, cn } from "@/lib/utils";

const SAFETY_REFETCH_MS = 30_000;
const UNASSIGNED = "__none__";
const OVERWORLD = "minecraft:overworld";

function useCurrentTask(taskId: string | null | undefined): Task | undefined {
  const fromStore = useTasks((s) => {
    if (!taskId) return undefined;
    for (const g of Object.values(s.graphs))
      if (g.tasks[taskId]) return g.tasks[taskId];
    return undefined;
  });
  const q = useQuery({
    queryKey: ["task", taskId],
    queryFn: () => api.get<Task>(`tasks/${taskId}`),
    enabled: !!taskId && !fromStore,
    staleTime: 5_000,
  });
  return fromStore ?? q.data;
}

function Inventory({ t, size = 20 }: { t: TurtleRecord; size?: number }) {
  const slots = t.inventory ?? [];
  return (
    <div className="grid w-fit grid-cols-4 gap-0.5">
      {Array.from({ length: 16 }).map((_, i) => {
        const s = slots[i];
        return (
          <div
            key={i}
            className={cn(
              "flex items-center justify-center rounded-sm border bg-muted/30",
              (t.selected_slot ?? 1) === i + 1 && "border-primary",
            )}
            style={{ width: size + 4, height: size + 4 }}
          >
            {s ? <ItemIcon item={s.name} count={s.count} size={size} /> : null}
          </div>
        );
      })}
    </div>
  );
}

function TurtleCard({
  t,
  swarm,
}: {
  t: TurtleRecord;
  swarm: Swarm | undefined;
}) {
  const select = useSelection((s) => s.selectTurtle);
  const selected = useSelection((s) => s.turtleId === t.id);
  const task = useCurrentTask(t.current_task_id);
  const progress = useTasks((s) =>
    t.current_task_id ? s.progress[t.current_task_id] : undefined,
  );
  return (
    <Card
      draggable
      onDragStart={(e) => e.dataTransfer.setData("text/turtle", String(t.id))}
      onClick={() => select(t.id)}
      className={cn(
        "cursor-pointer gap-2 p-3 transition-colors hover:bg-accent/40",
        selected && "ring-2 ring-ring",
        !t.online && "opacity-60",
      )}
      data-turtle={t.id}
    >
      <div className="flex items-center gap-2">
        <BotIcon className="size-4" style={{ color: swarm?.color }} />
        <span className="truncate text-sm font-medium">{turtleName(t)}</span>
        <StatusBadge
          status={t.online ? t.status : "offline"}
          className="ml-auto"
        />
      </div>
      <FuelBar fuel={t.fuel} limit={t.fuel_limit} />
      <div className="flex items-center justify-between gap-2">
        <PoseBadge pose={t.pose} />
        <HealthFlags health={t.health} compact />
      </div>
      <div className="flex flex-wrap gap-0.5">
        {(t.inventory ?? [])
          .filter(Boolean)
          .slice(0, 8)
          .map((s, i) =>
            s ? (
              <ItemIcon key={i} item={s.name} count={s.count} size={18} />
            ) : null,
          )}
      </div>
      {task ? (
        <div className="space-y-1 rounded bg-muted/40 p-1.5 text-xs">
          <div className="flex items-center gap-1">
            <span className="truncate">{task.title}</span>
            <StatusBadge status={task.status} className="ml-auto" />
          </div>
          <ProgressBar value={progress?.progress ?? task.progress} />
          {progress?.note || task.progress_note ? (
            <div className="truncate text-muted-foreground">
              {progress?.note ?? task.progress_note}
            </div>
          ) : null}
        </div>
      ) : null}
    </Card>
  );
}

function SwarmDialog({
  swarm,
  open,
  onOpenChange,
}: {
  swarm?: Swarm;
  open: boolean;
  onOpenChange: (o: boolean) => void;
}) {
  const schema = useSchema("SwarmPolicies");
  const [name, setName] = useState(swarm?.name ?? "");
  const [color, setColor] = useState(swarm?.color ?? "#e0a030");
  const [priority, setPriority] = useState(swarm?.priority ?? 0);
  const [policies, setPolicies] = useState<Partial<SwarmPolicies>>(
    swarm?.policies ?? {},
  );
  const save = useMutation({
    mutationFn: () =>
      swarm
        ? api.patch<Swarm>(`swarms/${swarm.id}`, {
            name,
            color,
            priority,
            policies,
          })
        : api.post<Swarm>("swarms", {
            name,
            color,
            priority,
            policies: Object.keys(policies).length ? policies : null,
          }),
    onSuccess: (s) => {
      useFleet.getState().upsertSwarm(s);
      onOpenChange(false);
    },
  });
  return (
    <Dialog open={open} onOpenChange={onOpenChange}>
      <DialogContent className="max-h-[85vh] overflow-auto sm:max-w-xl">
        <DialogHeader>
          <DialogTitle>
            {swarm ? `Edit ${swarm.name}` : "New swarm"}
          </DialogTitle>
        </DialogHeader>
        <div className="grid grid-cols-[1fr_auto_6rem] gap-3">
          <Field label="Name">
            <Input
              name="swarm-name"
              value={name}
              onChange={(e) => setName(e.target.value)}
            />
          </Field>
          <Field label="Colour">
            <Input
              type="color"
              className="w-14 p-1"
              value={color}
              onChange={(e) => setColor(e.target.value)}
            />
          </Field>
          <Field label="Priority">
            <Input
              type="number"
              value={priority}
              onChange={(e) => setPriority(Number(e.target.value))}
            />
          </Field>
        </div>
        <Section title="Policies">
          {schema.data ? (
            <ParamForm
              schema={schema.data}
              value={policies as Record<string, unknown>}
              onChange={(v) => setPolicies(v as Partial<SwarmPolicies>)}
            />
          ) : (
            <p className="text-xs text-muted-foreground">Loading…</p>
          )}
        </Section>
        <ErrorNote error={save.error} />
        <DialogFooter>
          <Button
            disabled={!name.trim() || save.isPending}
            onClick={() => save.mutate()}
          >
            {swarm ? "Save" : "Create"}
          </Button>
        </DialogFooter>
      </DialogContent>
    </Dialog>
  );
}

function LiveSimDialog({
  open,
  onOpenChange,
}: {
  open: boolean;
  onOpenChange: (o: boolean) => void;
}) {
  const worlds = useQuery({
    queryKey: ["sim", "worlds"],
    queryFn: () => api.get<string[]>("sim/worlds"),
    enabled: open,
  });
  const [name, setName] = useState("sim");
  const [turtles, setTurtles] = useState(3);
  const [world, setWorld] = useState("");
  const start = useMutation({
    mutationFn: () =>
      api.post<LiveSim>("sim/live", {
        name,
        turtles,
        ...(world ? { world } : {}),
      }),
    onSuccess: () => {
      void loadFleet();
      onOpenChange(false);
    },
  });
  return (
    <Dialog open={open} onOpenChange={onOpenChange}>
      <DialogContent>
        <DialogHeader>
          <DialogTitle>Add a simulated swarm</DialogTitle>
        </DialogHeader>
        <p className="text-sm text-muted-foreground">
          Simulated turtles in a generated world inside the server, in their own
          dimension. For demos and trying goals.
        </p>
        <div className="grid grid-cols-3 gap-3">
          <Field label="Name">
            <Input
              name="sim-name"
              value={name}
              onChange={(e) => setName(e.target.value)}
            />
          </Field>
          <Field label="Turtles">
            <Input
              name="sim-turtles"
              type="number"
              min={1}
              max={32}
              value={turtles}
              onChange={(e) => setTurtles(Number(e.target.value))}
            />
          </Field>
          <Field label="World">
            <NativeSelect
              value={world}
              onChange={(e) => setWorld(e.target.value)}
            >
              <option value="">default</option>
              {(worlds.data ?? []).map((w) => (
                <option key={w}>{w}</option>
              ))}
            </NativeSelect>
          </Field>
        </div>
        <ErrorNote error={start.error} />
        <DialogFooter>
          <Button disabled={start.isPending} onClick={() => start.mutate()}>
            <PlayIcon /> Start
          </Button>
        </DialogFooter>
      </DialogContent>
    </Dialog>
  );
}

const SIDES = [
  "any",
  "top",
  "bottom",
  "north",
  "south",
  "east",
  "west",
] as const;
const ROLES = ["storage", "fuel", "machine", "other"] as const;

/** Chests a swarm uses: storage (unload, stock, materials), fuel (refuel), machine (registered by machines). */
function ContainersDialog({
  swarm,
  dim,
  open,
  onOpenChange,
}: {
  swarm: Swarm;
  dim: string;
  open: boolean;
  onOpenChange: (o: boolean) => void;
}) {
  const list = useContainers(swarm.id);
  const [pos, setPos] = useState({ x: 0, y: 64, z: 0 });
  const [side, setSide] = useState<(typeof SIDES)[number]>("any");
  const [role, setRole] = useState<(typeof ROLES)[number]>("storage");
  const [label, setLabel] = useState("");
  const add = useMutation({
    mutationFn: () =>
      api.post<ContainerView>("containers", {
        ...pos,
        dim,
        side,
        role,
        label,
        owner_swarm_id: swarm.id,
      }),
    onSuccess: () => {
      setLabel("");
      void list.refetch();
    },
  });
  const patch = useMutation({
    mutationFn: ({
      id,
      ...body
    }: {
      id: string;
      role?: string;
      side?: string;
    }) => api.patch<ContainerView>(`containers/${id}`, body),
    onSuccess: () => void list.refetch(),
  });
  const remove = useMutation({
    mutationFn: (id: string) => api.del(`containers/${id}`),
    onSuccess: () => void list.refetch(),
  });
  const num = (k: "x" | "y" | "z") => (
    <Input
      name={`container-${k}`}
      type="number"
      className="h-8 w-20"
      value={pos[k]}
      onChange={(e) => setPos({ ...pos, [k]: Number(e.target.value) })}
    />
  );
  return (
    <Dialog open={open} onOpenChange={onOpenChange}>
      <DialogContent className="max-w-2xl">
        <DialogHeader>
          <DialogTitle>Containers of {swarm.name}</DialogTitle>
        </DialogHeader>
        <p className="text-xs text-muted-foreground">
          Turtles unload into storage chests, take materials and count stock
          from them, and refuel from fuel chests. The side is the face a turtle
          must use (“any”: whichever free cell is closest).
        </p>
        <div className="max-h-72 overflow-auto rounded border">
          <table className="w-full text-xs">
            <thead className="text-muted-foreground">
              <tr className="border-b text-left">
                <th className="px-2 py-1">Role</th>
                <th className="px-2 py-1">Position</th>
                <th className="px-2 py-1">Side</th>
                <th className="px-2 py-1">Label</th>
                <th className="px-2 py-1">Items</th>
                <th />
              </tr>
            </thead>
            <tbody>
              {(list.data ?? []).map((c) => (
                <tr
                  key={c.id}
                  className="border-b last:border-0"
                  data-container={c.id}
                >
                  <td className="px-2 py-1">
                    <NativeSelect
                      value={c.role}
                      onChange={(e) =>
                        patch.mutate({ id: c.id, role: e.target.value })
                      }
                    >
                      {ROLES.map((r) => (
                        <option key={r}>{r}</option>
                      ))}
                    </NativeSelect>
                  </td>
                  <td className="px-2 py-1 font-mono">
                    {c.x} {c.y} {c.z}
                    {c.dim !== dim ? (
                      <span className="text-muted-foreground"> · {c.dim}</span>
                    ) : null}
                  </td>
                  <td className="px-2 py-1">
                    <NativeSelect
                      value={c.side}
                      onChange={(e) =>
                        patch.mutate({ id: c.id, side: e.target.value })
                      }
                    >
                      {SIDES.map((v) => (
                        <option key={v}>{v}</option>
                      ))}
                    </NativeSelect>
                  </td>
                  <td className="px-2 py-1">{c.label}</td>
                  <td className="px-2 py-1">
                    {Object.values(c.items ?? {}).reduce((a, b) => a + b, 0)}
                  </td>
                  <td className="px-2 py-1 text-right">
                    <Button
                      variant="ghost"
                      size="icon-sm"
                      aria-label="remove container"
                      onClick={() => remove.mutate(c.id)}
                    >
                      <Trash2Icon />
                    </Button>
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
          {!list.data?.length ? <Empty>No containers yet.</Empty> : null}
        </div>
        <Section title="Add">
          <div className="flex flex-wrap items-end gap-2">
            <Field label="Position">
              <div className="flex gap-1">
                {num("x")}
                {num("y")}
                {num("z")}
              </div>
            </Field>
            <Field label="Role">
              <NativeSelect
                name="container-role"
                value={role}
                onChange={(e) =>
                  setRole(e.target.value as (typeof ROLES)[number])
                }
              >
                {ROLES.map((r) => (
                  <option key={r}>{r}</option>
                ))}
              </NativeSelect>
            </Field>
            <Field label="Side">
              <NativeSelect
                value={side}
                onChange={(e) =>
                  setSide(e.target.value as (typeof SIDES)[number])
                }
              >
                {SIDES.map((v) => (
                  <option key={v}>{v}</option>
                ))}
              </NativeSelect>
            </Field>
            <Field label="Label">
              <Input
                className="h-8 w-32"
                value={label}
                onChange={(e) => setLabel(e.target.value)}
              />
            </Field>
          </div>
          <p className="text-xs text-muted-foreground">In {dim}.</p>
        </Section>
        <ErrorNote error={add.error ?? patch.error ?? remove.error} />
        <DialogFooter>
          <Button onClick={() => add.mutate()} disabled={add.isPending}>
            <PlusIcon /> Add container
          </Button>
        </DialogFooter>
      </DialogContent>
    </Dialog>
  );
}

function SwarmColumn({
  swarm,
  turtles,
  live,
}: {
  swarm?: Swarm;
  turtles: TurtleRecord[];
  live?: LiveSim;
}) {
  const [over, setOver] = useState(false);
  const [edit, setEdit] = useState(false);
  const [boxes, setBoxes] = useState(false);
  const assign = useMutation({
    mutationFn: ({ id }: { id: number }) =>
      api.post<TurtleRecord>(`turtles/${id}/swarm`, {
        swarm_id: swarm?.id ?? null,
      }),
    onSuccess: (t) => useFleet.getState().upsertTurtle(t),
  });
  const remove = useMutation({
    mutationFn: () =>
      live ? api.del(`sim/live/${swarm?.id}`) : api.del(`swarms/${swarm?.id}`),
    onSuccess: () => {
      if (swarm) useFleet.getState().removeSwarm(swarm.id);
      void loadFleet();
    },
  });
  const online = turtles.filter((t) => t.online).length;
  return (
    <div
      className={cn(
        "flex w-72 shrink-0 flex-col rounded-lg border bg-card/30",
        over && "border-primary bg-primary/5",
      )}
      onDragOver={(e) => {
        e.preventDefault();
        setOver(true);
      }}
      onDragLeave={() => setOver(false)}
      onDrop={(e) => {
        setOver(false);
        const id = Number(e.dataTransfer.getData("text/turtle"));
        if (id) assign.mutate({ id });
      }}
      data-swarm={swarm?.id ?? UNASSIGNED}
    >
      <div className="flex items-center gap-2 border-b px-3 py-2">
        <span
          className="size-2.5 rounded-full"
          style={{ background: swarm?.color ?? "var(--muted-foreground)" }}
        />
        <span className="truncate text-sm font-semibold">
          {swarm?.name ?? "Unassigned"}
        </span>
        {swarm?.simulated ? <Badge variant="info">sim</Badge> : null}
        <span className="ml-auto text-xs text-muted-foreground">
          {online}/{turtles.length}
        </span>
        {swarm ? (
          <DropdownMenu>
            <DropdownMenuTrigger asChild>
              <Button variant="ghost" size="icon-sm" aria-label="swarm menu">
                <MoreHorizontalIcon />
              </Button>
            </DropdownMenuTrigger>
            <DropdownMenuContent align="end">
              <DropdownMenuItem onSelect={() => setEdit(true)}>
                Edit and policies
              </DropdownMenuItem>
              <DropdownMenuItem onSelect={() => setBoxes(true)}>
                Containers
              </DropdownMenuItem>
              <DropdownMenuItem asChild>
                <Link to={`/staging?swarm=${swarm.id}`}>Goals</Link>
              </DropdownMenuItem>
              <DropdownMenuItem
                className="text-destructive"
                onSelect={() => remove.mutate()}
              >
                {live ? "Stop simulation" : "Delete swarm"}
              </DropdownMenuItem>
            </DropdownMenuContent>
          </DropdownMenu>
        ) : null}
      </div>
      <ErrorNote error={assign.error ?? remove.error} />
      <ScrollArea className="min-h-0 flex-1">
        <div className="grid gap-2 p-2">
          {turtles.map((t) => (
            <TurtleCard key={t.id} t={t} swarm={swarm} />
          ))}
          {!turtles.length ? (
            <p className="py-4 text-center text-xs text-muted-foreground">
              Drop turtles here
            </p>
          ) : null}
        </div>
      </ScrollArea>
      {swarm && edit ? (
        <SwarmDialog swarm={swarm} open={edit} onOpenChange={setEdit} />
      ) : null}
      {swarm && boxes ? (
        <ContainersDialog
          swarm={swarm}
          dim={turtles.find((t) => t.dim)?.dim ?? OVERWORLD}
          open={boxes}
          onOpenChange={setBoxes}
        />
      ) : null}
    </div>
  );
}

function PoseDialog({
  t,
  open,
  onOpenChange,
}: {
  t: TurtleRecord;
  open: boolean;
  onOpenChange: (o: boolean) => void;
}) {
  const [p, setP] = useState({
    x: t.pose?.x ?? 0,
    y: t.pose?.y ?? 64,
    z: t.pose?.z ?? 0,
    heading: t.pose?.heading ?? 0,
  });
  const save = useMutation({
    mutationFn: () => api.post<TurtleRecord>(`turtles/${t.id}/pose`, p),
    onSuccess: (r) => {
      useFleet.getState().upsertTurtle(r);
      onOpenChange(false);
    },
  });
  return (
    <Dialog open={open} onOpenChange={onOpenChange}>
      <DialogContent>
        <DialogHeader>
          <DialogTitle>Set pose of {turtleName(t)}</DialogTitle>
        </DialogHeader>
        <div className="grid grid-cols-4 gap-2">
          {(["x", "y", "z"] as const).map((k) => (
            <Field key={k} label={k}>
              <Input
                type="number"
                value={p[k]}
                onChange={(e) => setP({ ...p, [k]: Number(e.target.value) })}
              />
            </Field>
          ))}
          <Field label="heading">
            <NativeSelect
              value={p.heading}
              onChange={(e) =>
                setP({ ...p, heading: Number(e.target.value) as 0 | 1 | 2 | 3 })
              }
            >
              <option value={0}>north</option>
              <option value={1}>east</option>
              <option value={2}>south</option>
              <option value={3}>west</option>
            </NativeSelect>
          </Field>
        </div>
        <ErrorNote error={save.error} />
        <DialogFooter>
          <Button onClick={() => save.mutate()} disabled={save.isPending}>
            Set pose
          </Button>
        </DialogFooter>
      </DialogContent>
    </Dialog>
  );
}

function ExecConsole({ t }: { t: TurtleRecord }) {
  const [src, setSrc] = useState("return turtle.getFuelLevel()");
  const [history, setHistory] = useState<
    { src: string; out?: ExecOut; error?: string }[]
  >([]);
  const run = useMutation({
    mutationFn: (code: string) =>
      api.post<ExecOut>(`turtles/${t.id}/exec`, { src: code }),
    onSuccess: (out, code) => setHistory((h) => [...h, { src: code, out }]),
    onError: (e, code) =>
      setHistory((h) => [...h, { src: code, error: errorText(e) }]),
  });
  return (
    <div className="grid gap-2">
      <p className="text-xs text-warning">
        Raw Lua runs on the turtle as it is. The scheduler doesn't know what it
        does.
      </p>
      <div className="max-h-64 space-y-2 overflow-auto rounded-md bg-muted/40 p-2 font-mono text-xs">
        {history.map((h, i) => (
          <div key={i}>
            <div className="text-muted-foreground">&gt; {h.src}</div>
            {h.error ? <div className="text-destructive">{h.error}</div> : null}
            {h.out ? (
              <div className={h.out.ok ? "" : "text-destructive"}>
                {h.out.ok ? JSON.stringify(h.out.values) : h.out.error}
              </div>
            ) : null}
          </div>
        ))}
        {!history.length ? (
          <div className="text-muted-foreground">No commands yet.</div>
        ) : null}
      </div>
      <Textarea
        className="font-mono text-xs"
        value={src}
        onChange={(e) => setSrc(e.target.value)}
        onKeyDown={(e) => {
          if (e.key === "Enter" && (e.ctrlKey || e.metaKey)) run.mutate(src);
        }}
      />
      <Button
        className="w-fit"
        size="sm"
        disabled={!t.online || run.isPending}
        onClick={() => run.mutate(src)}
      >
        Run (Ctrl+Enter)
      </Button>
    </div>
  );
}

function TurtleDetail({ t }: { t: TurtleRecord }) {
  const close = useSelection((s) => s.selectTurtle);
  const swarms = useFleet((s) => s.swarms);
  const commands = useLogs((s) => s.commands[t.id]);
  const task = useCurrentTask(t.current_task_id);
  const [poseOpen, setPoseOpen] = useState(false);
  const act = useMutation({
    mutationFn: (what: "abort" | "refresh" | "forget") =>
      what === "forget"
        ? api.del(`turtles/${t.id}`)
        : api.post<unknown>(`turtles/${t.id}/${what}`),
    onSuccess: (r, what) => {
      if (what === "forget") {
        useFleet.getState().removeTurtle(t.id);
        close(null);
      } else if (what === "refresh")
        useFleet.getState().upsertTurtle(r as TurtleRecord);
    },
  });
  return (
    <aside
      className="flex w-[26rem] shrink-0 flex-col border-l bg-card/40"
      data-turtle-detail={t.id}
    >
      <div className="flex items-center gap-2 border-b px-3 py-2">
        <BotIcon className="size-4" />
        <span className="font-semibold">{turtleName(t)}</span>
        <StatusBadge status={t.online ? t.status : "offline"} />
        <Button
          variant="ghost"
          size="icon-sm"
          className="ml-auto"
          onClick={() => close(null)}
          aria-label="close"
        >
          ×
        </Button>
      </div>
      <Tabs defaultValue="overview" className="flex min-h-0 flex-1 flex-col">
        <TabsList className="mx-3 mt-2">
          <TabsTrigger value="overview">Overview</TabsTrigger>
          <TabsTrigger value="commands">Commands</TabsTrigger>
          <TabsTrigger value="console">Console</TabsTrigger>
          <TabsTrigger value="raw">Raw</TabsTrigger>
        </TabsList>
        <ScrollArea className="min-h-0 flex-1">
          <TabsContent value="overview" className="space-y-4 p-3">
            <div className="flex flex-wrap gap-1.5">
              <Button
                size="sm"
                variant="outline"
                onClick={() => setPoseOpen(true)}
              >
                Set pose
              </Button>
              <Button
                size="sm"
                variant="outline"
                disabled={!t.online}
                onClick={() => act.mutate("refresh")}
              >
                <RefreshCwIcon /> Refresh
              </Button>
              <Button
                size="sm"
                variant="outline"
                disabled={!t.online}
                onClick={() => act.mutate("abort")}
              >
                <SquareIcon /> Abort
              </Button>
              <Button
                size="sm"
                variant="outline"
                disabled={t.online}
                onClick={() => act.mutate("forget")}
              >
                <Trash2Icon /> Forget
              </Button>
            </div>
            <ErrorNote error={act.error} />
            <KeyValue
              rows={[
                [
                  "Swarm",
                  t.swarm_id
                    ? (swarms[t.swarm_id]?.name ?? t.swarm_id)
                    : "none",
                ],
                ["Pose", <PoseBadge key="p" pose={t.pose} />],
                [
                  "Dimension",
                  <span key="d" className="font-mono text-xs">
                    {t.dim}
                  </span>,
                ],
                [
                  "Fuel",
                  <FuelBar key="f" fuel={t.fuel} limit={t.fuel_limit} />,
                ],
                ["Health", <HealthFlags key="h" health={t.health} />],
                ["Firmware", t.firmware ?? "?"],
                ["Last seen", ago(t.last_seen)],
                ["Last progress", ago(t.last_progress)],
              ]}
            />
            {task ? (
              <Section title="Current task">
                <Link
                  to={`/staging?swarm=${task.swarm_id}&graph=${task.graph_id}&task=${task.id}`}
                  className="block rounded-md border p-2 text-sm hover:bg-accent/40"
                >
                  <div className="flex items-center gap-2">
                    <span className="truncate">{task.title}</span>
                    <StatusBadge status={task.status} className="ml-auto" />
                  </div>
                  <div className="font-mono text-xs text-muted-foreground">
                    {task.skill}
                  </div>
                </Link>
              </Section>
            ) : null}
            <Section title="Inventory">
              <Inventory t={t} size={24} />
            </Section>
            <Section title="Equipment and peripherals">
              <KeyValue
                rows={[
                  ...Object.entries(t.equipment ?? {}).map(
                    ([side, v]): [string, React.ReactNode] => [
                      side,
                      v ? <ItemIcon key={side} item={v} size={20} /> : "empty",
                    ],
                  ),
                  ...Object.entries(t.peripherals ?? {}).map(
                    ([side, v]): [string, React.ReactNode] => [
                      `peripheral ${side}`,
                      v,
                    ],
                  ),
                ]}
              />
            </Section>
            <Section title="Capabilities">
              <div className="flex flex-wrap gap-1">
                {(t.capabilities ?? []).map((c) => (
                  <Badge key={c} variant="outline">
                    {c}
                  </Badge>
                ))}
                {!t.capabilities?.length ? (
                  <span className="text-xs text-muted-foreground">none</span>
                ) : null}
              </div>
            </Section>
          </TabsContent>
          <TabsContent value="commands" className="p-3">
            {commands?.length ? (
              <div className="space-y-1 font-mono text-xs">
                {[...commands].reverse().map((c) => (
                  <div key={c.request_id} className="rounded border p-1.5">
                    <div className="flex gap-2">
                      <span
                        className={c.ok ? "text-success" : "text-destructive"}
                      >
                        {c.ok ? "ok" : (c.error_kind ?? "error")}
                      </span>
                      <span>{c.kind}</span>
                      <span className="ml-auto text-muted-foreground">
                        {c.ms} ms
                      </span>
                    </div>
                    <div className="truncate text-muted-foreground">
                      {c.src}
                    </div>
                    {c.error ? (
                      <div className="text-destructive">{c.error}</div>
                    ) : null}
                  </div>
                ))}
              </div>
            ) : (
              <Empty>No commands since this page was opened.</Empty>
            )}
          </TabsContent>
          <TabsContent value="console" className="p-3">
            <ExecConsole t={t} />
          </TabsContent>
          <TabsContent value="raw" className="p-3">
            <JsonView value={t} />
          </TabsContent>
        </ScrollArea>
      </Tabs>
      {poseOpen ? (
        <PoseDialog t={t} open={poseOpen} onOpenChange={setPoseOpen} />
      ) : null}
    </aside>
  );
}

export function FleetScreen() {
  const turtles = useFleet((s) => s.turtles);
  const swarms = useSwarmList();
  const live = useLiveSims();
  const selected = useSelection((s) => s.turtleId);
  const [newSwarm, setNewSwarm] = useState(false);
  const [newSim, setNewSim] = useState(false);
  const [filter, setFilter] = useState("");
  useEffect(() => {
    const h = setInterval(
      () => void loadFleet().catch(() => undefined),
      SAFETY_REFETCH_MS,
    );
    return () => clearInterval(h);
  }, []);
  const groups = useMemo(() => {
    const f = filter.trim().toLowerCase();
    const list = Object.values(turtles)
      .filter(
        (t) =>
          !f ||
          String(t.id).includes(f) ||
          (t.label ?? "").toLowerCase().includes(f) ||
          (t.status ?? "").includes(f),
      )
      .sort((a, b) => Number(b.online) - Number(a.online) || a.id - b.id);
    const by = new Map<string, TurtleRecord[]>();
    for (const t of list) {
      const k =
        t.swarm_id && swarms.some((s) => s.id === t.swarm_id)
          ? t.swarm_id
          : UNASSIGNED;
      by.set(k, [...(by.get(k) ?? []), t]);
    }
    return by;
  }, [turtles, swarms, filter]);
  const sel = selected != null ? turtles[selected] : undefined;
  const liveBySwarm = new Map((live.data ?? []).map((l) => [l.swarm_id, l]));
  return (
    <Screen
      title="Fleet"
      className="flex overflow-hidden"
      actions={
        <>
          <Input
            className="h-8 w-48"
            placeholder="Filter turtles"
            value={filter}
            onChange={(e) => setFilter(e.target.value)}
          />
          <Button size="sm" variant="outline" onClick={() => setNewSim(true)}>
            <PlayIcon /> Simulated swarm
          </Button>
          <Button size="sm" onClick={() => setNewSwarm(true)}>
            <PlusIcon /> Swarm
          </Button>
        </>
      }
    >
      <div className="flex min-w-0 flex-1 gap-3 overflow-x-auto p-3">
        {swarms.map((s) => (
          <SwarmColumn
            key={s.id}
            swarm={s}
            turtles={groups.get(s.id) ?? []}
            live={liveBySwarm.get(s.id)}
          />
        ))}
        <SwarmColumn turtles={groups.get(UNASSIGNED) ?? []} />
        {!Object.keys(turtles).length ? (
          <div className="m-auto max-w-sm text-center text-sm text-muted-foreground">
            No turtles yet. Install the firmware on a turtle (Settings shows the
            install command), or start a simulated swarm.
          </div>
        ) : null}
      </div>
      {sel ? <TurtleDetail key={sel.id} t={sel} /> : null}
      {newSwarm ? (
        <SwarmDialog open={newSwarm} onOpenChange={setNewSwarm} />
      ) : null}
      {newSim ? <LiveSimDialog open={newSim} onOpenChange={setNewSim} /> : null}
    </Screen>
  );
}
