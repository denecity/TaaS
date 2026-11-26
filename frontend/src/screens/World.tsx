import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { BoxSelectIcon, LayersIcon, MousePointerIcon, StampIcon } from "lucide-react";
import { useEffect, useMemo, useRef, useState } from "react";
import { useNavigate, useSearchParams } from "react-router";
import { api } from "@/api/client";
import type { BlueprintBlocks, CellOut, GoalView, Mirror, Preview, ReservationOut, Rotation } from "@/api/types";
import { ws } from "@/api/ws";
import { ItemIcon } from "@/components/ItemIcon";
import { ErrorNote, Field, KeyValue, NativeSelect, Screen, Section } from "@/components/layout";
import { STATUS_COLORS, StatusBadge } from "@/components/status";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { Checkbox, Label, ScrollArea } from "@/components/ui/primitives";
import { BoxOutline, Cubes, TurtleMarker, VoxelScene, type Pick } from "@/components/VoxelScene";
import { useBlueprints, useCreateGoal, useDims, useLiveSims, useMachines, useRegistry, useSimRuns, useSwarmList } from "@/hooks/queries";
import { decodeBlueprint, toWorld } from "@/lib/blueprint";
import type { ColorMode } from "@/lib/looks";
import { ago, cn } from "@/lib/utils";
import { turtleName, useFleet } from "@/stores/fleetStore";
import { useSelection } from "@/stores/selectionStore";
import { useTasks } from "@/stores/taskStore";
import { useWorld } from "@/stores/worldStore";

type Tool = "select" | "box" | "blueprint";
type Layers = { turtles: boolean; reservations: boolean; hints: boolean; machines: boolean; ghost: boolean; sim: boolean };
type Vec = [number, number, number];

const OVERWORLD = "minecraft:overworld";

function NumberInput({ name, value, onChange, className }: { name: string; value: number; onChange: (v: number) => void; className?: string }) {
  return <Input name={name} type="number" className={cn("h-8 w-20", className)} value={value} onChange={(e) => onChange(Number(e.target.value))} />;
}

function CellPanel({ dim, pick }: { dim: string; pick: Pick }) {
  const cell = useQuery({
    queryKey: ["world", "block", dim, pick.x, pick.y, pick.z],
    queryFn: () => api.get<CellOut>("world/block", { x: pick.x, y: pick.y, z: pick.z, dim }),
  });
  const c = cell.data;
  return (
    <Section title={`Cell ${pick.x} ${pick.y} ${pick.z}`}>
      {c ? (
        <div className="space-y-2">
          {c.block ? (
            <div className="flex items-center gap-2">
              <ItemIcon item={c.block} size={24} />
              <span className="font-mono text-xs">{c.block}</span>
            </div>
          ) : null}
          <KeyValue
            rows={[
              ["Source", c.source],
              ["Seen", c.t ? ago(c.t) : "never"],
              ["Category", c.category ?? "-"],
              ...Object.entries(c.state ?? {}).map(([k, v]): [string, string] => [k, v]),
            ]}
          />
        </div>
      ) : (
        <ErrorNote error={cell.error} />
      )}
    </Section>
  );
}

function useReservations(enabled: boolean) {
  const qc = useQueryClient();
  const q = useQuery({ queryKey: ["reservations"], queryFn: () => api.get<ReservationOut[]>("reservations"), enabled });
  const last = useRef(0);
  useEffect(() => {
    if (!enabled) return;
    // Reservations follow turtle moves: refresh on pose events, at most every 2 s.
    return ws.subscribe("turtle.pose", (e) => {
      if (e.t - last.current < 2000) return;
      last.current = e.t;
      void qc.invalidateQueries({ queryKey: ["reservations"] });
    });
  }, [enabled, qc]);
  return q;
}

export function WorldScreen() {
  const [search] = useSearchParams();
  const navigate = useNavigate();
  const turtles = useFleet((s) => s.turtles);
  const swarms = useSwarmList();
  const dims = useDims();
  const live = useLiveSims();
  const sections = useWorld((s) => s.sections);
  const setDimStore = useWorld((s) => s.setDim);
  const selectTurtle = useSelection((s) => s.selectTurtle);
  const selectedTurtle = useSelection((s) => s.turtleId);
  const selectBlock = useSelection((s) => s.selectBlock);
  const firstLive = Object.values(turtles).find((t) => t.pose);
  const [dim, setDim] = useState(search.get("dim") ?? firstLive?.dim ?? OVERWORLD);
  const [center, setCenter] = useState<Vec>(() => {
    const x = search.get("x");
    if (x !== null) return [Number(x), Number(search.get("y") ?? 64), Number(search.get("z") ?? 0)];
    const p = firstLive?.pose;
    return p ? [p.x, p.y, p.z] : [0, 64, 0];
  });
  const [radius, setRadius] = useState(32);
  const [mode, setMode] = useState<ColorMode>("texture");
  const [tool, setTool] = useState<Tool>(search.get("bp") ? "blueprint" : "select");
  const [layers, setLayers] = useState<Layers>({ turtles: true, reservations: false, hints: true, machines: true, ghost: true, sim: true });
  const [pick, setPick] = useState<Pick | null>(null);
  const [boxA, setBoxA] = useState<Vec>([center[0] - 2, center[1] - 3, center[2] - 2]);
  const [boxB, setBoxB] = useState<Vec>([center[0] + 2, center[1] - 1, center[2] + 2]);
  const [boxStep, setBoxStep] = useState<0 | 1>(0);
  const [boxSwarm, setBoxSwarm] = useState<string>("");
  const [bpId, setBpId] = useState(search.get("bp") ?? "");
  const [placement, setPlacement] = useState<{ x: number; y: number; z: number; rotation: Rotation; mirror: Mirror }>({
    x: center[0],
    y: center[1],
    z: center[2],
    rotation: 0,
    mirror: "none",
  });
  const [bpSwarm, setBpSwarm] = useState("");
  const [simRunId, setSimRunId] = useState("");

  useEffect(() => setDimStore(dim), [dim, setDimStore]);
  useEffect(() => {
    const [cx, cy, cz] = center;
    const v = Math.max(16, Math.round(radius / 2));
    ws.setRegion({ dim, x1: cx - radius, y1: cy - v, z1: cz - radius, x2: cx + radius, y2: cy + v, z2: cz + radius });
  }, [dim, center, radius]);
  useEffect(() => () => ws.setRegion(null), []);

  const visible = useMemo(() => Object.values(sections).filter((s) => s.dim === dim), [sections, dim]);
  const registry = useRegistry("block");
  const categories = useMemo(
    () => (mode === "category" ? Object.fromEntries((registry.data ?? []).map((e) => [e.name, e.category ?? "unknown"])) : undefined),
    [registry.data, mode],
  );
  const machines = useMachines();
  const blueprints = useBlueprints();
  const simRuns = useSimRuns();
  const reservations = useReservations(layers.reservations);
  const graphs = useTasks((s) => s.graphs);
  const hints = useMemo(() => {
    const by: Record<string, Vec[]> = {};
    if (!layers.hints) return by;
    for (const g of Object.values(graphs)) {
      for (const t of Object.values(g.tasks)) {
        const h = t.position_hint;
        if (!h || h.length < 3 || ["done", "cancelled"].includes(t.status ?? "")) continue;
        (by[t.status ?? "pending"] ??= []).push([Number(h[0]), Number(h[1]), Number(h[2])]);
      }
    }
    return by;
  }, [graphs, layers.hints]);

  const bpBlocks = useQuery({
    queryKey: ["blueprints", bpId, "blocks"],
    queryFn: () => api.get<BlueprintBlocks>(`blueprints/${bpId}/blocks`),
    enabled: !!bpId && tool === "blueprint",
  });
  const ghost = useMemo(() => {
    if (!bpBlocks.data || tool !== "blueprint") return [];
    return decodeBlueprint(bpBlocks.data, 20_000).map((c) => toWorld(c, placement));
  }, [bpBlocks.data, placement, tool]);
  const preview = useMutation({
    mutationFn: () => api.post<Preview>(`blueprints/${bpId}/preview`, { ...placement, dim }),
  });
  const createGoal = useCreateGoal();
  const place = useMutation({
    mutationFn: () => api.post<GoalView>(`blueprints/${bpId}/place`, { ...placement, dim, swarm_id: bpSwarm || swarms[0]?.id }),
    onSuccess: (v) => {
      useTasks.getState().upsertGoal(v.goal);
      navigate(`/staging?swarm=${v.goal.swarm_id}&goal=${v.goal.id}`);
    },
  });

  const onPick = (p: Pick) => {
    if (tool === "select") {
      setPick(p);
      selectBlock({ dim, x: p.x, y: p.y, z: p.z });
    } else if (tool === "box") {
      if (boxStep === 0) {
        setBoxA([p.x, p.y, p.z]);
        setBoxB([p.x, p.y, p.z]);
        setBoxStep(1);
      } else {
        setBoxB([p.x, p.y, p.z]);
        setBoxStep(0);
      }
    } else {
      setPlacement((pl) => ({ ...pl, x: p.front.x, y: p.front.y, z: p.front.z }));
    }
  };
  const mineSwarm = boxSwarm || swarms.find((s) => Object.values(turtles).some((t) => t.swarm_id === s.id && t.dim === dim))?.id || swarms[0]?.id;
  const allDims = [...new Set([OVERWORLD, ...(dims.data ?? []), ...(live.data ?? []).flatMap((l) => Object.values(turtles).filter((t) => l.turtle_ids.includes(t.id)).map((t) => t.dim ?? OVERWORLD))])];
  const simRun = simRuns.data?.find((r) => r.id === simRunId);
  const dimTurtles = Object.values(turtles).filter((t) => (t.dim ?? OVERWORLD) === dim && t.pose);
  const swarmColor = (id: string | null | undefined) => (id ? useFleet.getState().swarms[id]?.color : undefined) ?? "#e0a030";

  return (
    <Screen title="World" className="flex overflow-hidden">
      <div className="relative min-w-0 flex-1">
        <VoxelScene sections={visible} mode={mode} categories={categories} target={center} onPick={onPick}>
          {layers.turtles
            ? dimTurtles.map((t) =>
                t.pose ? (
                  <TurtleMarker
                    key={t.id}
                    x={t.pose.x}
                    y={t.pose.y}
                    z={t.pose.z}
                    heading={t.pose.heading}
                    color={swarmColor(t.swarm_id)}
                    label={turtleName(t)}
                    selected={selectedTurtle === t.id}
                    onClick={() => selectTurtle(t.id)}
                  />
                ) : null,
              )
            : null}
          {layers.reservations ? <Cubes cells={(reservations.data ?? []).filter((r) => r.dim === dim).map((r) => [r.x, r.y, r.z])} color="#38bdf8" opacity={0.2} scale={0.9} /> : null}
          {Object.entries(hints).map(([status, cells]) => (
            <Cubes key={status} cells={cells} color={STATUS_COLORS[status] ?? "#888"} opacity={0.5} scale={0.4} />
          ))}
          {layers.machines ? <Cubes cells={(machines.data ?? []).filter((m) => (m.dim ?? OVERWORLD) === dim).map((m) => [m.x, m.y, m.z])} color="#a855f7" opacity={0.5} scale={1.05} /> : null}
          {layers.ghost && tool === "blueprint" ? <Cubes cells={ghost} color="#60a5fa" opacity={0.25} scale={0.98} /> : null}
          {layers.sim && simRun?.region ? (
            <BoxOutline a={[simRun.region.min.x, simRun.region.min.y, simRun.region.min.z]} b={[simRun.region.max.x, simRun.region.max.y, simRun.region.max.z]} color="#22c55e" />
          ) : null}
          {tool === "box" ? <BoxOutline a={boxA} b={boxB} /> : null}
          {pick && tool === "select" ? <BoxOutline a={[pick.x, pick.y, pick.z]} b={[pick.x, pick.y, pick.z]} color="#ffffff" /> : null}
        </VoxelScene>
        <div className="pointer-events-none absolute top-2 left-2 flex gap-1">
          {(
            [
              ["select", MousePointerIcon, "Select cell"],
              ["box", BoxSelectIcon, "Select box"],
              ["blueprint", StampIcon, "Paste blueprint"],
            ] as const
          ).map(([t, Icon, title]) => (
            <Button
              key={t}
              size="sm"
              variant={tool === t ? "default" : "secondary"}
              className="pointer-events-auto"
              onClick={() => setTool(t)}
              data-tool={t}
              title={title}
            >
              <Icon /> {title}
            </Button>
          ))}
        </div>
        <div className="pointer-events-none absolute bottom-2 left-2 text-xs text-muted-foreground">
          {visible.length} sections · {dim}
        </div>
      </div>
      <aside className="w-80 shrink-0 border-l">
        <ScrollArea className="h-full">
          <div className="space-y-5 p-3">
            <Section title="View">
              <Field label="Dimension">
                <NativeSelect name="world-dim" value={dim} onChange={(e) => setDim(e.target.value)}>
                  {allDims.map((d) => (
                    <option key={d}>{d}</option>
                  ))}
                </NativeSelect>
              </Field>
              <Field label="Centre and radius">
                <div className="flex gap-1">
                  <NumberInput name="cx" value={center[0]} onChange={(v) => setCenter([v, center[1], center[2]])} />
                  <NumberInput name="cy" value={center[1]} onChange={(v) => setCenter([center[0], v, center[2]])} />
                  <NumberInput name="cz" value={center[2]} onChange={(v) => setCenter([center[0], center[1], v])} />
                </div>
                <NativeSelect value={radius} onChange={(e) => setRadius(Number(e.target.value))}>
                  {[16, 32, 48, 64].map((r) => (
                    <option key={r} value={r}>
                      radius {r}
                    </option>
                  ))}
                </NativeSelect>
              </Field>
              <Field label="Go to turtle">
                <NativeSelect
                  value=""
                  onChange={(e) => {
                    const t = turtles[Number(e.target.value)];
                    if (t?.pose) {
                      setDim(t.dim ?? OVERWORLD);
                      setCenter([t.pose.x, t.pose.y, t.pose.z]);
                    }
                  }}
                >
                  <option value="">choose…</option>
                  {Object.values(turtles)
                    .filter((t) => t.pose)
                    .map((t) => (
                      <option key={t.id} value={t.id}>
                        {turtleName(t)}
                      </option>
                    ))}
                </NativeSelect>
              </Field>
              <Field label="Colours">
                <NativeSelect name="world-mode" value={mode} onChange={(e) => setMode(e.target.value as ColorMode)}>
                  <option value="texture">textures</option>
                  <option value="category">category</option>
                  <option value="source">source</option>
                </NativeSelect>
              </Field>
            </Section>
            <Section title={<span className="inline-flex items-center gap-1"><LayersIcon className="size-3.5" /> Layers</span>}>
              <div className="grid grid-cols-2 gap-1.5">
                {(Object.keys(layers) as (keyof Layers)[]).map((k) => (
                  <Label key={k} className="flex items-center gap-1.5 text-xs">
                    <Checkbox checked={layers[k]} onCheckedChange={(c) => setLayers({ ...layers, [k]: c === true })} />
                    {k === "hints" ? "task hints" : k === "ghost" ? "blueprint" : k === "sim" ? "simulation" : k}
                  </Label>
                ))}
              </div>
              {layers.sim ? (
                <NativeSelect value={simRunId} onChange={(e) => setSimRunId(e.target.value)}>
                  <option value="">no simulation run</option>
                  {(simRuns.data ?? []).map((r) => (
                    <option key={r.id} value={r.id}>
                      {r.id} ({r.status})
                    </option>
                  ))}
                </NativeSelect>
              ) : null}
            </Section>
            {tool === "select" && pick ? <CellPanel dim={dim} pick={pick} /> : null}
            {tool === "select" && !pick ? <p className="text-xs text-muted-foreground">Click a block to see what is known about it.</p> : null}
            {tool === "box" ? (
              <Section title="Mine a box">
                <p className="text-xs text-muted-foreground">Click two blocks, or type the corners.</p>
                {(["a", "b"] as const).map((corner) => {
                  const v = corner === "a" ? boxA : boxB;
                  const setV = corner === "a" ? setBoxA : setBoxB;
                  const n = corner === "a" ? 1 : 2;
                  return (
                    <div key={corner} className="flex gap-1">
                      <NumberInput name={`x${n}`} value={v[0]} onChange={(x) => setV([x, v[1], v[2]])} />
                      <NumberInput name={`y${n}`} value={v[1]} onChange={(y) => setV([v[0], y, v[2]])} />
                      <NumberInput name={`z${n}`} value={v[2]} onChange={(z) => setV([v[0], v[1], z])} />
                    </div>
                  );
                })}
                <p className="text-xs text-muted-foreground">
                  {(Math.abs(boxA[0] - boxB[0]) + 1) * (Math.abs(boxA[1] - boxB[1]) + 1) * (Math.abs(boxA[2] - boxB[2]) + 1)} blocks
                </p>
                <Field label="Swarm">
                  <NativeSelect name="box-swarm" value={mineSwarm ?? ""} onChange={(e) => setBoxSwarm(e.target.value)}>
                    {swarms.map((s) => (
                      <option key={s.id} value={s.id}>
                        {s.name}
                      </option>
                    ))}
                  </NativeSelect>
                </Field>
                <ErrorNote error={createGoal.error} />
                <Button
                  disabled={!mineSwarm || createGoal.isPending}
                  onClick={() =>
                    mineSwarm &&
                    createGoal.mutate(
                      {
                        swarm_id: mineSwarm,
                        kind: "mine_region",
                        params: { x1: boxA[0], y1: boxA[1], z1: boxA[2], x2: boxB[0], y2: boxB[1], z2: boxB[2] },
                      },
                      { onSuccess: (v) => navigate(`/staging?swarm=${v.goal.swarm_id}&goal=${v.goal.id}`) },
                    )
                  }
                >
                  Create mine_region goal
                </Button>
              </Section>
            ) : null}
            {tool === "blueprint" ? (
              <Section title="Paste a blueprint">
                <NativeSelect value={bpId} onChange={(e) => setBpId(e.target.value)}>
                  <option value="">choose a blueprint…</option>
                  {(blueprints.data ?? []).map((b) => (
                    <option key={b.id} value={b.id}>
                      {b.name} ({b.size.x}×{b.size.y}×{b.size.z})
                    </option>
                  ))}
                </NativeSelect>
                <p className="text-xs text-muted-foreground">Click a block face to move the origin there.</p>
                <div className="flex gap-1">
                  <NumberInput name="px" value={placement.x} onChange={(x) => setPlacement({ ...placement, x })} />
                  <NumberInput name="py" value={placement.y} onChange={(y) => setPlacement({ ...placement, y })} />
                  <NumberInput name="pz" value={placement.z} onChange={(z) => setPlacement({ ...placement, z })} />
                </div>
                <div className="flex gap-1">
                  <NativeSelect value={placement.rotation} onChange={(e) => setPlacement({ ...placement, rotation: Number(e.target.value) as Rotation })}>
                    {[0, 90, 180, 270].map((r) => (
                      <option key={r} value={r}>
                        rotate {r}°
                      </option>
                    ))}
                  </NativeSelect>
                  <NativeSelect value={placement.mirror} onChange={(e) => setPlacement({ ...placement, mirror: e.target.value as Mirror })}>
                    <option value="none">no mirror</option>
                    <option value="left_right">mirror left/right</option>
                    <option value="front_back">mirror front/back</option>
                  </NativeSelect>
                </div>
                <Button variant="outline" disabled={!bpId || preview.isPending} onClick={() => preview.mutate()}>
                  Check placement
                </Button>
                <ErrorNote error={preview.error ?? place.error} />
                {preview.data ? (
                  <div className="space-y-2">
                    <KeyValue
                      rows={[
                        ["Conflicts", String(preview.data.conflicts_total ?? 0)],
                        ["Unknown cells", String(preview.data.unknown_cells ?? 0)],
                        ["Time", `${Math.round(preview.data.est_time_s ?? 0)} s`],
                        ["Fuel", String(preview.data.est_fuel ?? 0)],
                      ]}
                    />
                    <div className="flex flex-wrap gap-1">
                      {Object.entries(preview.data.bom).map(([item, n]) => (
                        <ItemIcon key={item} item={item} count={n} size={24} />
                      ))}
                    </div>
                    <div className="space-y-0.5">
                      {preview.data.palette
                        .filter((p) => p.placeability !== "ok")
                        .map((p) => (
                          <div key={p.index} className="flex items-center gap-1 text-xs">
                            <StatusBadge status={p.placeability} />
                            <span className="truncate font-mono">{p.block}</span>
                          </div>
                        ))}
                    </div>
                    <Field label="Swarm">
                      <NativeSelect value={bpSwarm} onChange={(e) => setBpSwarm(e.target.value)}>
                        {swarms.map((s) => (
                          <option key={s.id} value={s.id}>
                            {s.name}
                          </option>
                        ))}
                      </NativeSelect>
                    </Field>
                    <Button disabled={place.isPending || !swarms.length} onClick={() => place.mutate()}>
                      Plan the build
                    </Button>
                  </div>
                ) : null}
              </Section>
            ) : null}
            <Section title="Turtles here">
              <div className="space-y-1">
                {dimTurtles.map((t) => (
                  <button
                    type="button"
                    key={t.id}
                    className={cn("flex w-full items-center gap-2 rounded px-1 py-0.5 text-left text-xs hover:bg-accent", selectedTurtle === t.id && "bg-accent")}
                    onClick={() => {
                      selectTurtle(t.id);
                      if (t.pose) setCenter([t.pose.x, t.pose.y, t.pose.z]);
                    }}
                  >
                    <span className="size-2 rounded-full" style={{ background: swarmColor(t.swarm_id) }} />
                    {turtleName(t)}
                    <StatusBadge status={t.status} className="ml-auto" />
                  </button>
                ))}
                {!dimTurtles.length ? <p className="text-xs text-muted-foreground">No turtles in this dimension.</p> : null}
              </div>
            </Section>
          </div>
        </ScrollArea>
      </aside>
    </Screen>
  );
}
