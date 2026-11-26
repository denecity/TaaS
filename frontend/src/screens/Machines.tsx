import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { HammerIcon, MapPinIcon, PlusIcon, Trash2Icon } from "lucide-react";
import { useState } from "react";
import { Link, useNavigate } from "react-router";
import { api, enc } from "@/api/client";
import type { Machine, MachineType, ProcessType } from "@/api/types";
import { ItemIcon } from "@/components/ItemIcon";
import { Empty, ErrorNote, Field, NativeSelect, Screen, Section } from "@/components/layout";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { Tabs, TabsContent, TabsList, TabsTrigger } from "@/components/ui/primitives";
import { Table, TableBody, TableCell, TableHead, TableHeader, TableRow } from "@/components/ui/table";
import { useCreateGoal, useMachines, useMachineTypes, useSwarmList } from "@/hooks/queries";
import { useFleet } from "@/stores/fleetStore";

const STATUSES = ["planned", "building", "ready", "busy", "broken", "unknown"] as const;

function Coords({ v, onChange }: { v: { x: number; y: number; z: number }; onChange: (v: { x: number; y: number; z: number }) => void }) {
  return (
    <div className="flex gap-1">
      {(["x", "y", "z"] as const).map((k) => (
        <Input key={k} type="number" className="h-9 w-20" aria-label={k} value={v[k]} onChange={(e) => onChange({ ...v, [k]: Number(e.target.value) })} />
      ))}
    </div>
  );
}

function RegisterForm({ types }: { types: MachineType[] }) {
  const qc = useQueryClient();
  const swarms = useSwarmList();
  const [type, setType] = useState("");
  const [pos, setPos] = useState({ x: 0, y: 64, z: 0 });
  const [dim, setDim] = useState("minecraft:overworld");
  const [swarm, setSwarm] = useState("");
  const [label, setLabel] = useState("");
  const add = useMutation({
    mutationFn: () => api.post<Machine>("machines", { type: type || types[0]?.id, ...pos, dim, swarm_id: swarm || null, label }),
    onSuccess: () => void qc.invalidateQueries({ queryKey: ["machines"] }),
  });
  return (
    <Section title="Register a machine that is already there">
      <div className="flex flex-wrap items-end gap-2">
        <Field label="Type">
          <NativeSelect value={type || types[0]?.id} onChange={(e) => setType(e.target.value)}>
            {types.map((t) => (
              <option key={t.id} value={t.id}>
                {t.title}
              </option>
            ))}
          </NativeSelect>
        </Field>
        <Field label="Position">
          <Coords v={pos} onChange={setPos} />
        </Field>
        <Field label="Dimension">
          <Input className="w-56" value={dim} onChange={(e) => setDim(e.target.value)} />
        </Field>
        <Field label="Swarm">
          <NativeSelect value={swarm} onChange={(e) => setSwarm(e.target.value)}>
            <option value="">shared</option>
            {swarms.map((s) => (
              <option key={s.id} value={s.id}>
                {s.name}
              </option>
            ))}
          </NativeSelect>
        </Field>
        <Field label="Label">
          <Input className="w-40" value={label} onChange={(e) => setLabel(e.target.value)} />
        </Field>
        <Button disabled={!types.length || add.isPending} onClick={() => add.mutate()}>
          <PlusIcon /> Register
        </Button>
      </div>
      <ErrorNote error={add.error} />
    </Section>
  );
}

function BuildForm({ types }: { types: MachineType[] }) {
  const swarms = useSwarmList();
  const navigate = useNavigate();
  const [type, setType] = useState("");
  const [swarm, setSwarm] = useState("");
  const [at, setAt] = useState(false);
  const [pos, setPos] = useState({ x: 0, y: 64, z: 0 });
  const create = useCreateGoal();
  const mt = types.find((t) => t.id === type) ?? types.find((t) => t.kind === "block" || t.structure);
  const swarmId = swarm || swarms[0]?.id;
  const go = () => {
    if (!mt || !swarmId) return;
    const title = `Build ${mt.title}`;
    const body =
      mt.kind === "block"
        ? {
            swarm_id: swarmId,
            kind: "custom",
            title,
            params: { tasks: [{ title, skill: "place_machine", params: { machine_type: mt.id, label: mt.title, ...(at ? pos : {}) } }] },
          }
        : { swarm_id: swarmId, kind: "build_blueprint", title, params: { blueprint_id: mt.structure, ...pos, gather: true } };
    create.mutate(body, { onSuccess: (v) => navigate(`/staging?swarm=${v.goal.swarm_id}&goal=${v.goal.id}`) });
  };
  const buildable = types.filter((t) => t.kind === "block" || t.structure);
  return (
    <Section title="Build a machine">
      <p className="text-xs text-muted-foreground">
        Single-block machines are placed from storage (near it, or at a cell you give). Multiblocks are built from their structure blueprint, gathering materials first.
      </p>
      <div className="flex flex-wrap items-end gap-2">
        <Field label="Type">
          <NativeSelect value={mt?.id ?? ""} onChange={(e) => setType(e.target.value)}>
            {buildable.map((t) => (
              <option key={t.id} value={t.id}>
                {t.title}
              </option>
            ))}
          </NativeSelect>
        </Field>
        <Field label="Swarm">
          <NativeSelect value={swarmId ?? ""} onChange={(e) => setSwarm(e.target.value)}>
            {swarms.map((s) => (
              <option key={s.id} value={s.id}>
                {s.name}
              </option>
            ))}
          </NativeSelect>
        </Field>
        {mt?.kind === "block" ? (
          <label className="flex items-center gap-1.5 pb-2 text-xs">
            <input type="checkbox" checked={at} onChange={(e) => setAt(e.target.checked)} /> at a given cell
          </label>
        ) : null}
        {mt?.kind !== "block" || at ? (
          <Field label="Position">
            <Coords v={pos} onChange={setPos} />
          </Field>
        ) : null}
        <Button disabled={!mt || !swarmId || create.isPending} onClick={go}>
          <HammerIcon /> Create goal
        </Button>
      </div>
      <ErrorNote error={create.error} />
    </Section>
  );
}

export function MachinesScreen() {
  const qc = useQueryClient();
  const types = useMachineTypes();
  const machines = useMachines();
  const processes = useQuery({ queryKey: ["process-types"], queryFn: () => api.get<ProcessType[]>("process-types") });
  const swarms = useFleet((s) => s.swarms);
  const typeById = new Map((types.data ?? []).map((t) => [t.id, t]));
  const patch = useMutation({
    mutationFn: ({ id, body }: { id: string; body: Record<string, unknown> }) => api.patch<Machine>(`machines/${id}`, body),
    onSuccess: () => void qc.invalidateQueries({ queryKey: ["machines"] }),
  });
  const remove = useMutation({
    mutationFn: (id: string) => api.del(`machines/${id}`),
    onSuccess: () => void qc.invalidateQueries({ queryKey: ["machines"] }),
  });
  return (
    <Screen title="Machines" className="p-4">
      <Tabs defaultValue="instances">
        <TabsList>
          <TabsTrigger value="instances">Instances ({machines.data?.length ?? 0})</TabsTrigger>
          <TabsTrigger value="types">Types ({types.data?.length ?? 0})</TabsTrigger>
          <TabsTrigger value="processes">Processes ({processes.data?.length ?? 0})</TabsTrigger>
        </TabsList>
        <TabsContent value="instances" className="space-y-6 pt-3">
          <ErrorNote error={machines.error ?? patch.error ?? remove.error} />
          {machines.data?.length ? (
            <Table>
              <TableHeader>
                <TableRow>
                  <TableHead>Machine</TableHead>
                  <TableHead>Type</TableHead>
                  <TableHead>Status</TableHead>
                  <TableHead>Location</TableHead>
                  <TableHead>Swarm</TableHead>
                  <TableHead>Processes</TableHead>
                  <TableHead />
                </TableRow>
              </TableHeader>
              <TableBody>
                {machines.data.map((m) => {
                  const t = typeById.get(m.type);
                  const procs = (processes.data ?? []).filter((p) => p.machine_types?.includes(m.type)).map((p) => p.id);
                  return (
                    <TableRow key={m.id}>
                      <TableCell>
                        <div className="flex items-center gap-2">
                          {t?.block ? <ItemIcon item={t.block} size={20} /> : null}
                          <span>{m.label || m.id}</span>
                        </div>
                        {m.notes ? <div className="text-xs text-muted-foreground">{m.notes}</div> : null}
                      </TableCell>
                      <TableCell className="font-mono text-xs">{m.type}</TableCell>
                      <TableCell>
                        <select
                          className="rounded border bg-background px-1 text-xs"
                          value={m.status ?? "unknown"}
                          onChange={(e) => patch.mutate({ id: m.id, body: { status: e.target.value } })}
                        >
                          {STATUSES.map((s) => (
                            <option key={s}>{s}</option>
                          ))}
                        </select>
                      </TableCell>
                      <TableCell>
                        <Link className="inline-flex items-center gap-1 font-mono text-xs hover:text-primary" to={`/world?dim=${enc(m.dim ?? "minecraft:overworld")}&x=${m.x}&y=${m.y}&z=${m.z}`}>
                          <MapPinIcon className="size-3" /> {m.x} {m.y} {m.z}
                        </Link>
                      </TableCell>
                      <TableCell>{m.swarm_id ? (swarms[m.swarm_id]?.name ?? m.swarm_id) : "shared"}</TableCell>
                      <TableCell className="text-xs">{procs.join(", ") || "-"}</TableCell>
                      <TableCell>
                        <Button variant="ghost" size="icon-sm" onClick={() => remove.mutate(m.id)} aria-label="remove machine">
                          <Trash2Icon />
                        </Button>
                      </TableCell>
                    </TableRow>
                  );
                })}
              </TableBody>
            </Table>
          ) : (
            <Empty>No machines registered.</Empty>
          )}
          <RegisterForm types={types.data ?? []} />
          <BuildForm types={types.data ?? []} />
        </TabsContent>
        <TabsContent value="types" className="pt-3">
          <Table>
            <TableHeader>
              <TableRow>
                <TableHead>Type</TableHead>
                <TableHead>Kind</TableHead>
                <TableHead>Access</TableHead>
                <TableHead>Ports</TableHead>
                <TableHead>Needs</TableHead>
              </TableRow>
            </TableHeader>
            <TableBody>
              {(types.data ?? []).map((t) => (
                <TableRow key={t.id}>
                  <TableCell>
                    <div className="flex items-center gap-2">
                      {t.block ? <ItemIcon item={t.block} size={20} /> : null}
                      <div>
                        <div>{t.title}</div>
                        <div className="font-mono text-xs text-muted-foreground">{t.id}</div>
                      </div>
                    </div>
                  </TableCell>
                  <TableCell>
                    <Badge variant="outline">{t.kind}</Badge>
                  </TableCell>
                  <TableCell>{t.access}</TableCell>
                  <TableCell className="text-xs">{(t.ports ?? []).map((p) => `${p.name} (${p.role ?? "both"} ${p.kind ?? "items"})`).join(", ") || "-"}</TableCell>
                  <TableCell className="text-xs">{(t.requires_capabilities ?? []).join(", ") || "-"}</TableCell>
                </TableRow>
              ))}
            </TableBody>
          </Table>
        </TabsContent>
        <TabsContent value="processes" className="pt-3">
          <Table>
            <TableHeader>
              <TableRow>
                <TableHead>Process</TableHead>
                <TableHead>Machines</TableHead>
                <TableHead>Skill</TableHead>
                <TableHead>Timing</TableHead>
                <TableHead>Fuel</TableHead>
              </TableRow>
            </TableHeader>
            <TableBody>
              {(processes.data ?? []).map((p) => (
                <TableRow key={p.id}>
                  <TableCell className="font-mono text-xs">{p.id}</TableCell>
                  <TableCell className="text-xs">{(p.machine_types ?? []).join(", ") || "turtle"}</TableCell>
                  <TableCell className="font-mono text-xs">{p.skill ?? "-"}</TableCell>
                  <TableCell className="text-xs">
                    {p.timing} {p.time_s_per_item ? `(${p.time_s_per_item} s/item)` : ""}
                  </TableCell>
                  <TableCell className="text-xs">
                    {Object.entries(p.fuel ?? {})
                      .map(([f, v]) => `${f.split(":").pop()} ${v}`)
                      .join(", ") || "-"}
                  </TableCell>
                </TableRow>
              ))}
            </TableBody>
          </Table>
        </TabsContent>
      </Tabs>
    </Screen>
  );
}
