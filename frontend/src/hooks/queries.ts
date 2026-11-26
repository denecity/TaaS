/** Shared queries and mutations. Query keys start with the resource name, as `api/live.ts` invalidates them. */
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useEffect } from "react";
import { api, enc } from "@/api/client";
import type {
  AtlasIndex,
  BlueprintMeta,
  ContainerView,
  Goal,
  GoalKindInfo,
  GoalView,
  GraphView,
  ItemInfo,
  LiveSim,
  Machine,
  MachineType,
  RegistryEntry,
  RenderDescriptors,
  SettingsView,
  SimRun,
  SkillInfo,
} from "@/api/types";
import type { JsonSchema } from "@/components/ParamForm";
import { useFleet } from "@/stores/fleetStore";
import { useTasks } from "@/stores/taskStore";

export const useSkills = () => useQuery({ queryKey: ["skills"], queryFn: () => api.get<SkillInfo[]>("skills"), staleTime: Infinity });

export const useGoalKinds = () =>
  useQuery({ queryKey: ["goal-kinds"], queryFn: () => api.get<GoalKindInfo[]>("goal-kinds"), staleTime: Infinity });

export const useMachineTypes = () =>
  useQuery({ queryKey: ["machine-types"], queryFn: () => api.get<MachineType[]>("machine-types") });

export const useMachines = () => useQuery({ queryKey: ["machines"], queryFn: () => api.get<Machine[]>("machines") });

export const useBlueprints = () => useQuery({ queryKey: ["blueprints"], queryFn: () => api.get<BlueprintMeta[]>("blueprints") });

export const useContainers = (swarmId?: string | null) =>
  useQuery({
    queryKey: ["containers", swarmId ?? null],
    queryFn: () => api.get<ContainerView[]>("containers", { swarm_id: swarmId ?? undefined }),
  });

export const useSettings = () => useQuery({ queryKey: ["settings"], queryFn: () => api.get<SettingsView>("settings") });

export const useSimRuns = () => useQuery({ queryKey: ["sim", "runs"], queryFn: () => api.get<SimRun[]>("sim/runs") });

export const useLiveSims = () => useQuery({ queryKey: ["sim", "live"], queryFn: () => api.get<LiveSim[]>("sim/live") });

export const useDims = () => useQuery({ queryKey: ["world", "dims"], queryFn: () => api.get<string[]>("world/dims") });

export const useRegistry = (kind?: "block" | "item") =>
  useQuery({ queryKey: ["registry", kind ?? null], queryFn: () => api.get<RegistryEntry[]>("registry", { kind }) });

export const useItemInfo = (id: string | null | undefined, enabled = true) =>
  useQuery({
    queryKey: ["items", "info", id],
    queryFn: () => api.get<{ item: ItemInfo }>(`content/items/${enc(id ?? "")}`).then((d) => d.item),
    enabled: !!id && enabled,
    staleTime: 5 * 60_000,
    retry: false,
  });

export const useAtlas = (enabled = true) =>
  useQuery({
    queryKey: ["atlas"],
    queryFn: () => api.get<AtlasIndex>("content/atlas"),
    enabled,
    retry: false,
    staleTime: Infinity,
  });

const descriptorCache = new Map<string, RenderDescriptors[string] | null>();

/** Render descriptors for blocks, fetched in batches and cached until the content snapshot changes. */
export async function fetchDescriptors(blocks: string[]): Promise<RenderDescriptors> {
  const missing = [...new Set(blocks)].filter((b) => !descriptorCache.has(b));
  for (let i = 0; i < missing.length; i += 4096) {
    const batch = missing.slice(i, i + 4096);
    const got = await api.post<RenderDescriptors>("content/render", { blocks: batch }).catch(() => ({}) as RenderDescriptors);
    for (const b of batch) descriptorCache.set(b, got[b] ?? null);
  }
  const out: RenderDescriptors = {};
  for (const b of blocks) {
    const d = descriptorCache.get(b);
    if (d) out[b] = d;
  }
  return out;
}

export function clearDescriptorCache(): void {
  descriptorCache.clear();
}

/** Goals of a swarm (or all), kept in the task store. */
export function useGoals(swarmId: string | null | undefined) {
  const setGoals = useTasks((s) => s.setGoals);
  const q = useQuery({
    queryKey: ["goals", swarmId ?? null],
    queryFn: () => api.get<Goal[]>("goals", { swarm_id: swarmId ?? undefined }),
  });
  useEffect(() => {
    if (q.data) setGoals(q.data);
  }, [q.data, setGoals]);
  return q;
}

/** A graph with its tasks, refetched when the server reports a newer version. */
export function useGraph(graphId: string | null | undefined) {
  const setGraph = useTasks((s) => s.setGraph);
  const stale = useTasks((s) => (graphId ? s.stale[graphId] : undefined));
  const graph = useTasks((s) => (graphId ? s.graphs[graphId] : undefined));
  const q = useQuery({
    queryKey: ["graph", graphId],
    queryFn: () => api.get<GraphView>(`graphs/${graphId}`),
    enabled: !!graphId,
  });
  useEffect(() => {
    if (q.data) setGraph(q.data);
  }, [q.data, setGraph]);
  const { refetch } = q;
  useEffect(() => {
    if (stale !== undefined) void refetch();
  }, [stale, refetch]);
  return { ...q, graph };
}

export function useSwarmList() {
  const swarms = useFleet((s) => s.swarms);
  return Object.values(swarms).sort((a, b) => (b.priority ?? 0) - (a.priority ?? 0) || a.name.localeCompare(b.name));
}

/** Creates a goal (a draft graph) and keeps the store current. */
export function useCreateGoal() {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: (body: { swarm_id: string; kind: string; params: Record<string, unknown>; title?: string | null }) =>
      api.post<GoalView>("goals", body),
    onSuccess: (v) => {
      useTasks.getState().upsertGoal(v.goal);
      useTasks.getState().setGraph(v.graph);
      void qc.invalidateQueries({ queryKey: ["goals"] });
    },
  });
}

/** A schema from the server's OpenAPI document, with every component schema as `$defs` (for `ParamForm`). */
export function useSchema(name: string) {
  return useQuery({
    queryKey: ["openapi"],
    queryFn: () => api.get<{ components: { schemas: Record<string, JsonSchema> } }>("/openapi.json"),
    staleTime: Infinity,
    select: (doc): JsonSchema | undefined => {
      const s = doc.components.schemas[name];
      return s ? { ...s, $defs: doc.components.schemas } : undefined;
    },
  });
}
