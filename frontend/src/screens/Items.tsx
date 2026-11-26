import { useMutation, useQueries, useQuery } from "@tanstack/react-query";
import { MapPinIcon, SearchIcon } from "lucide-react";
import { useEffect, useMemo, useState } from "react";
import { Link, useNavigate, useSearchParams } from "react-router";
import { api, enc } from "@/api/client";
import type { ItemDetail, ItemInfo, Located, ModInfo, PlanStep, ProductionPlan, Recipe } from "@/api/types";
import { type GraphEdge, type GraphNode, GraphCanvas } from "@/components/GraphCanvas";
import { ItemIcon } from "@/components/ItemIcon";
import { Empty, ErrorNote, Field, KeyValue, NativeSelect, Screen, Section } from "@/components/layout";
import { RecipeView } from "@/components/RecipeView";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { Checkbox, Label, ScrollArea, Tabs, TabsContent, TabsList, TabsTrigger } from "@/components/ui/primitives";
import { useCreateGoal, useSwarmList } from "@/hooks/queries";
import { cn } from "@/lib/utils";
import { useContent } from "@/stores/contentStore";

const SOURCE_COLORS: Record<string, string> = {
  stock: "#22c55e",
  surplus: "#4ade80",
  mine: "#a16207",
  recipe: "#3b82f6",
  manual: "#f59e0b",
  missing: "#ef4444",
};

/** Plan steps as a tree on the graph canvas: each step points to the step that consumes it. */
export function planGraph(plan: ProductionPlan): { nodes: GraphNode[]; edges: GraphEdge[] } {
  const nodes: GraphNode[] = [];
  const edges: GraphEdge[] = [];
  let n = 0;
  const walk = (s: PlanStep, parent: string | null) => {
    const id = `s${n++}`;
    nodes.push({
      id,
      label: `${s.count}× ${s.item.split(":").pop()}`,
      sub: `${s.source}${s.machine_type ? ` · ${s.machine_type}` : s.process_type ? ` · ${s.process_type}` : ""}${s.batches ? ` · ${s.batches} batches` : ""}`,
      color: SOURCE_COLORS[s.source],
      icon: <ItemIcon item={s.item} size={24} tooltip={false} />,
    });
    if (parent) edges.push({ source: id, target: parent });
    for (const c of s.inputs ?? []) walk(c, id);
  };
  for (const s of plan.steps ?? []) walk(s, null);
  return { nodes, edges };
}

export function PlanSummary({ plan }: { plan: ProductionPlan }) {
  return (
    <div className="space-y-2 text-sm">
      <KeyValue
        rows={[
          ["Estimated time", `${Math.round(plan.est_time_s ?? 0)} s`],
          ["Machines", (plan.machines ?? []).join(", ") || "none"],
        ]}
      />
      {Object.keys(plan.raw ?? {}).length ? (
        <Field label="Raw materials">
          <div className="flex flex-wrap gap-1">
            {Object.entries(plan.raw ?? {}).map(([i, c]) => (
              <ItemIcon key={i} item={i} count={c} size={24} />
            ))}
          </div>
        </Field>
      ) : null}
      {Object.keys(plan.from_stock ?? {}).length ? (
        <Field label="From storage">
          <div className="flex flex-wrap gap-1">
            {Object.entries(plan.from_stock ?? {}).map(([i, c]) => (
              <ItemIcon key={i} item={i} count={c} size={24} />
            ))}
          </div>
        </Field>
      ) : null}
      {plan.missing_machines?.length ? <p className="text-warning">Missing machines: {plan.missing_machines.join(", ")}</p> : null}
      {plan.manual?.length ? <p className="text-warning">Manual steps: {plan.manual.join(", ")}</p> : null}
      {plan.unresolved?.length ? <p className="text-destructive">No source for: {plan.unresolved.join(", ")}</p> : null}
    </div>
  );
}

function Obtain({ item }: { item: string }) {
  const swarms = useSwarmList();
  const navigate = useNavigate();
  const [count, setCount] = useState(16);
  const [swarm, setSwarm] = useState("");
  const [useStock, setUseStock] = useState(true);
  const swarmId = swarm || swarms[0]?.id;
  const plan = useMutation({ mutationFn: () => api.post<ProductionPlan>("plan", { items: { [item]: count }, swarm_id: swarmId, use_stock: useStock }) });
  const create = useCreateGoal();
  const graph = useMemo(() => (plan.data ? planGraph(plan.data) : null), [plan.data]);
  return (
    <div className="space-y-3">
      <div className="flex flex-wrap items-end gap-2">
        <Field label="Count">
          <Input type="number" min={1} className="w-24" value={count} onChange={(e) => setCount(Number(e.target.value))} />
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
        <Label className="flex items-center gap-1.5 pb-2 text-xs">
          <Checkbox checked={useStock} onCheckedChange={(c) => setUseStock(c === true)} /> use storage
        </Label>
        <Button variant="outline" onClick={() => plan.mutate()} disabled={plan.isPending}>
          Plan
        </Button>
        <Button
          disabled={!swarmId || create.isPending || !plan.data}
          onClick={() =>
            swarmId &&
            create.mutate(
              { swarm_id: swarmId, kind: "obtain_items", params: { items: { [item]: count }, use_stock: useStock }, title: `Obtain ${count} ${item}` },
              { onSuccess: (v) => navigate(`/staging?swarm=${v.goal.swarm_id}&goal=${v.goal.id}`) },
            )
          }
        >
          Create goal
        </Button>
      </div>
      <ErrorNote error={plan.error ?? create.error} />
      {plan.data ? (
        <div className="grid gap-3 lg:grid-cols-[18rem_1fr]">
          <PlanSummary plan={plan.data} />
          <div className="h-96 rounded-md border">{graph ? <GraphCanvas nodes={graph.nodes} edges={graph.edges} direction="RIGHT" minimap={false} /> : null}</div>
        </div>
      ) : null}
    </div>
  );
}

function ItemPage({ id, onItem }: { id: string; onItem: (id: string) => void }) {
  const detail = useQuery({ queryKey: ["items", "detail", id], queryFn: () => api.get<ItemDetail>(`content/items/${enc(id)}`) });
  const uses = useQuery({ queryKey: ["items", "uses", id], queryFn: () => api.get<Recipe[]>(`content/uses/${enc(id)}`) });
  const block = detail.data?.item.block;
  const seen = useQuery({
    queryKey: ["world", "find", block],
    queryFn: () => api.get<Located[]>("world/find", { block, limit: 50 }),
    enabled: !!block,
  });
  const swarms = useSwarmList();
  const stocks = useQueries({
    queries: swarms.map((s) => ({ queryKey: ["stock", s.id], queryFn: () => api.get<Record<string, number>>(`swarms/${s.id}/stock`) })),
  });
  if (detail.error) return <ErrorNote error={detail.error} />;
  const d = detail.data;
  if (!d) return <p className="p-4 text-sm text-muted-foreground">Loading…</p>;
  return (
    <div className="space-y-4 p-4" data-item-page={id}>
      <div className="flex items-center gap-3">
        <ItemIcon item={id} size={48} tooltip={false} />
        <div>
          <h2 className="text-lg font-semibold">{d.item.name}</h2>
          <div className="font-mono text-xs text-muted-foreground">{id}</div>
          <div className="text-xs text-muted-foreground">
            {d.item.mod} · stacks to {d.item.max_stack ?? 64}
            {d.item.block ? ` · places ${d.item.block}` : ""}
          </div>
        </div>
      </div>
      <Tabs defaultValue="recipes">
        <TabsList>
          <TabsTrigger value="recipes">Recipes ({d.recipes?.length ?? 0})</TabsTrigger>
          <TabsTrigger value="uses">Uses ({uses.data?.length ?? d.uses ?? 0})</TabsTrigger>
          <TabsTrigger value="tags">Tags ({d.tags?.length ?? 0})</TabsTrigger>
          <TabsTrigger value="drops">Drops ({d.dropped_by?.length ?? 0})</TabsTrigger>
          <TabsTrigger value="world">World</TabsTrigger>
          <TabsTrigger value="obtain">Obtain</TabsTrigger>
        </TabsList>
        <TabsContent value="recipes" className="flex flex-wrap gap-2 pt-3">
          {(d.recipes ?? []).map((r) => (
            <RecipeView key={r.id} recipe={r} onItem={onItem} />
          ))}
          {!d.recipes?.length ? <Empty>No recipes make this item.</Empty> : null}
        </TabsContent>
        <TabsContent value="uses" className="flex flex-wrap gap-2 pt-3">
          {(uses.data ?? []).slice(0, 100).map((r) => (
            <RecipeView key={r.id} recipe={r} onItem={onItem} />
          ))}
          {uses.data && !uses.data.length ? <Empty>Not used in any recipe.</Empty> : null}
        </TabsContent>
        <TabsContent value="tags" className="flex flex-wrap gap-1 pt-3">
          {(d.tags ?? []).map((t) => (
            <Link key={t} to={`/items?q=${enc(`#${t}`)}`}>
              <Badge variant="outline">#{t}</Badge>
            </Link>
          ))}
        </TabsContent>
        <TabsContent value="drops" className="space-y-1 pt-3 text-sm">
          {(d.dropped_by ?? []).map((l, i) => (
            <div key={i} className="flex items-center gap-2">
              <ItemIcon item={l.block} size={20} />
              <span className="font-mono text-xs">{l.block}</span>
              <span className="text-muted-foreground">
                {l.min === l.max ? l.min : `${l.min}–${l.max}`}
                {l.chance != null && l.chance < 1 ? ` (${Math.round(l.chance * 100)} %)` : ""}
                {l.silk_touch ? " · silk touch" : l.silk_touch === false ? " · no silk touch" : ""}
                {l.fortune ? " · fortune" : ""}
              </span>
            </div>
          ))}
          {!d.dropped_by?.length ? <Empty>No block drops this item.</Empty> : null}
        </TabsContent>
        <TabsContent value="world" className="space-y-4 pt-3">
          <Section title="In storage">
            <div className="space-y-1 text-sm">
              {swarms.map((s, i) => (
                <div key={s.id} className="flex gap-2">
                  <span>{s.name}</span>
                  <span className="font-mono">{stocks[i]?.data?.[id] ?? 0}</span>
                </div>
              ))}
            </div>
          </Section>
          <Section title="Seen in the world">
            {!block ? (
              <p className="text-xs text-muted-foreground">Not a block.</p>
            ) : (
              <div className="grid gap-1 text-xs sm:grid-cols-2">
                {(seen.data ?? []).map((p) => (
                  <Link key={`${p.dim}${p.x},${p.y},${p.z}`} className="flex items-center gap-1 font-mono hover:text-primary" to={`/world?dim=${enc(p.dim)}&x=${p.x}&y=${p.y}&z=${p.z}`}>
                    <MapPinIcon className="size-3" />
                    {p.x} {p.y} {p.z} <span className="text-muted-foreground">{p.dim}</span>
                  </Link>
                ))}
                {seen.data && !seen.data.length ? <span className="text-muted-foreground">No turtle has seen it yet.</span> : null}
              </div>
            )}
          </Section>
        </TabsContent>
        <TabsContent value="obtain" className="pt-3">
          <Obtain item={id} />
        </TabsContent>
      </Tabs>
    </div>
  );
}

export function ItemsScreen() {
  const [params, setParams] = useSearchParams();
  const active = useContent((s) => s.status?.active);
  const q = params.get("q") ?? "";
  const mod = params.get("mod") ?? "";
  const item = params.get("item");
  const [text, setText] = useState(q);
  useEffect(() => setText(q), [q]);
  useEffect(() => {
    const h = setTimeout(() => {
      if (text !== q)
        setParams(
          (p) => {
            const n = new URLSearchParams(p);
            if (text) n.set("q", text);
            else n.delete("q");
            return n;
          },
          { replace: true },
        );
    }, 250);
    return () => clearTimeout(h);
  }, [text, q, setParams]);
  const mods = useQuery({ queryKey: ["content", "mods"], queryFn: () => api.get<ModInfo[]>("content/mods"), enabled: !!active });
  const items = useQuery({
    queryKey: ["items", "search", q, mod],
    queryFn: () => api.get<ItemInfo[]>("content/items", { q, mod: mod || undefined, limit: 300 }),
    enabled: !!active,
  });
  const setParam = (k: string, v: string | null) =>
    setParams((p) => {
      const n = new URLSearchParams(p);
      if (v) n.set(k, v);
      else n.delete(k);
      return n;
    });
  if (!active) {
    return (
      <Screen title="Items">
        <Empty>
          No content snapshot yet. Import the client folder from <Link className="text-primary underline" to="/settings">Settings</Link>.
        </Empty>
      </Screen>
    );
  }
  return (
    <Screen title="Items" className="flex overflow-hidden">
      <aside className="flex w-96 shrink-0 flex-col border-r">
        <div className="space-y-2 border-b p-3">
          <div className="relative">
            <SearchIcon className="absolute top-2.5 left-2 size-4 text-muted-foreground" />
            <Input className="pl-8" placeholder="name, id, @mod, #tag" value={text} onChange={(e) => setText(e.target.value)} name="item-search" />
          </div>
          <NativeSelect className="w-full" value={mod} onChange={(e) => setParam("mod", e.target.value)}>
            <option value="">all mods</option>
            {(mods.data ?? []).map((m) => (
              <option key={m.id} value={m.id}>
                {m.name}
              </option>
            ))}
          </NativeSelect>
        </div>
        <ScrollArea className="min-h-0 flex-1">
          <div className="grid grid-cols-[repeat(auto-fill,minmax(2.75rem,1fr))] gap-1 p-2">
            {(items.data ?? []).map((i) => (
              <button
                key={i.id}
                type="button"
                className={cn("flex aspect-square items-center justify-center rounded border bg-muted/20 hover:bg-accent", item === i.id && "border-primary bg-accent")}
                onClick={() => setParam("item", i.id)}
              >
                <ItemIcon item={i.id} size={32} />
              </button>
            ))}
          </div>
          {items.data && !items.data.length ? <Empty>Nothing matches.</Empty> : null}
          <ErrorNote error={items.error} />
        </ScrollArea>
      </aside>
      <div className="min-w-0 flex-1 overflow-auto">{item ? <ItemPage key={item} id={item} onItem={(i) => setParam("item", i)} /> : <Empty>Pick an item.</Empty>}</div>
    </Screen>
  );
}
