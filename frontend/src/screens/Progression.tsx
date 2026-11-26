import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { TargetIcon } from "lucide-react";
import { useMemo } from "react";
import { useNavigate, useSearchParams } from "react-router";
import { api, enc } from "@/api/client";
import type { NodeStatus, ProgressionNode } from "@/api/types";
import { type GraphEdge, type GraphNode, GraphCanvas } from "@/components/GraphCanvas";
import { ItemIcon } from "@/components/ItemIcon";
import { JsonView } from "@/components/JsonView";
import { Empty, ErrorNote, Field, NativeSelect, Screen, Section } from "@/components/layout";
import { STATUS_COLORS, StatusBadge } from "@/components/status";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { ScrollArea } from "@/components/ui/primitives";
import { useCreateGoal, useSwarmList } from "@/hooks/queries";

function NodePanel({ node, status, swarmId }: { node: ProgressionNode; status: NodeStatus | undefined; swarmId: string | undefined }) {
  const qc = useQueryClient();
  const navigate = useNavigate();
  const manual = useMutation({
    mutationFn: (s: "done" | "not_done" | null) => api.put<NodeStatus>(`swarms/${swarmId}/progression/${enc(node.id)}`, { status: s }),
    onSuccess: () => void qc.invalidateQueries({ queryKey: ["progression", "status"] }),
  });
  const create = useCreateGoal();
  const items = new Map((status?.items ?? []).map((p) => [p.item ?? p.tag ?? "", p]));
  return (
    <aside className="w-96 shrink-0 border-l">
      <ScrollArea className="h-full">
        <div className="space-y-4 p-3" data-node-panel={node.id}>
          <div className="flex items-start gap-2">
            {node.icon_item ? <ItemIcon item={node.icon_item} size={32} /> : null}
            <div className="min-w-0">
              <h2 className="font-semibold">{node.title || node.id}</h2>
              <div className="font-mono text-xs text-muted-foreground">{node.id}</div>
            </div>
            <StatusBadge status={status?.state ?? "locked"} className="ml-auto" />
          </div>
          {node.description ? <p className="text-sm whitespace-pre-wrap text-muted-foreground">{node.description}</p> : null}
          <Section title="Tasks">
            <div className="space-y-1.5">
              {(node.tasks ?? []).map((t, i) => {
                if (t.kind === "item" || t.kind === undefined) {
                  const it = t as { item?: string | null; tag?: string | null; count?: number };
                  const p = items.get(it.item ?? it.tag ?? "");
                  return (
                    <div key={i} className="flex items-center gap-2 text-sm">
                      {it.item ? <ItemIcon item={it.item} size={24} /> : <Badge variant="info">#{it.tag}</Badge>}
                      <span>
                        {p ? `${p.have ?? 0} / ${p.need ?? it.count ?? 1}` : `× ${it.count ?? 1}`}
                      </span>
                    </div>
                  );
                }
                if (t.kind === "advancement") return <div key={i} className="text-sm">advancement {(t as { advancement: string }).advancement}</div>;
                return (
                  <div key={i} className="text-sm text-muted-foreground">
                    {(t as { type?: string }).type ?? "custom"} task (the operator checks it)
                  </div>
                );
              })}
              {!node.tasks?.length ? <p className="text-xs text-muted-foreground">No tasks.</p> : null}
            </div>
          </Section>
          {status ? (
            <Section title="Status">
              <p className="text-xs text-muted-foreground">
                {status.inferred_done ? "Done according to storage. " : ""}
                {status.manual ? `Marked ${status.manual.replace("_", " ")} by hand.` : ""}
              </p>
              <div className="flex gap-1.5">
                <Button size="sm" variant="outline" disabled={!swarmId} onClick={() => manual.mutate("done")}>
                  Mark done
                </Button>
                <Button size="sm" variant="outline" disabled={!swarmId} onClick={() => manual.mutate("not_done")}>
                  Mark not done
                </Button>
                <Button size="sm" variant="ghost" disabled={!swarmId || !status.manual} onClick={() => manual.mutate(null)}>
                  Clear
                </Button>
              </div>
            </Section>
          ) : null}
          <ErrorNote error={manual.error ?? create.error} />
          <Button
            disabled={!swarmId || create.isPending || status?.state === "done"}
            onClick={() =>
              swarmId &&
              create.mutate(
                { swarm_id: swarmId, kind: "pursue_node", params: { node_id: node.id }, title: `Pursue ${node.title || node.id}` },
                { onSuccess: (v) => navigate(`/staging?swarm=${v.goal.swarm_id}&goal=${v.goal.id}`) },
              )
            }
          >
            <TargetIcon /> Pursue
          </Button>
          {node.rewards?.length ? (
            <Section title="Rewards">
              <JsonView value={node.rewards} />
            </Section>
          ) : null}
        </div>
      </ScrollArea>
    </aside>
  );
}

export function ProgressionScreen() {
  const [params, setParams] = useSearchParams();
  const swarms = useSwarmList();
  const nodesQ = useQuery({ queryKey: ["progression", "nodes"], queryFn: () => api.get<ProgressionNode[]>("progression/nodes") });
  const all = useMemo(() => nodesQ.data ?? [], [nodesQ.data]);
  const sources = [...new Set(all.map((n) => n.source))];
  const source = params.get("source") ?? sources[0] ?? "";
  const chapters = [...new Set(all.filter((n) => n.source === source).map((n) => n.chapter ?? ""))];
  const chapter = params.get("chapter") ?? chapters[0] ?? "";
  const swarmId = params.get("swarm") ?? swarms[0]?.id;
  const selected = params.get("node");
  const statusQ = useQuery({
    queryKey: ["progression", "status", swarmId, source],
    queryFn: () => api.get<NodeStatus[]>(`swarms/${swarmId}/progression`, { source }),
    enabled: !!swarmId && !!source,
  });
  const status = useMemo(() => new Map((statusQ.data ?? []).map((s) => [s.node_id, s])), [statusQ.data]);
  const set = (k: string, v: string | null) =>
    setParams((p) => {
      const n = new URLSearchParams(p);
      if (v) n.set(k, v);
      else n.delete(k);
      if (k === "source") n.delete("chapter");
      return n;
    });
  const visible = useMemo(() => all.filter((n) => n.source === source && (n.chapter ?? "") === chapter), [all, source, chapter]);
  const ids = new Set(visible.map((n) => n.id));
  const nodes: GraphNode[] = visible.map((n) => {
    const st = status.get(n.id);
    return {
      id: n.id,
      label: n.title || n.id.split(":").pop() || n.id,
      sub: `${n.tasks?.length ?? 0} tasks${n.optional ? " · optional" : ""}`,
      color: STATUS_COLORS[st?.state ?? "locked"],
      icon: n.icon_item ? <ItemIcon item={n.icon_item} size={24} tooltip={false} /> : undefined,
      dim: st?.state === "locked",
    };
  });
  const edges: GraphEdge[] = visible.flatMap((n) =>
    (n.dependencies ?? []).filter((d) => ids.has(d)).map((d) => ({ source: d, target: n.id, dashed: n.optional })),
  );
  const node = visible.find((n) => n.id === selected) ?? all.find((n) => n.id === selected);
  const done = visible.filter((n) => status.get(n.id)?.state === "done").length;
  return (
    <Screen
      title="Progression"
      className="flex overflow-hidden"
      actions={
        <>
          <Field label="" className="flex">
            <NativeSelect value={source} onChange={(e) => set("source", e.target.value)}>
              {sources.map((s) => (
                <option key={s}>{s}</option>
              ))}
            </NativeSelect>
          </Field>
          <NativeSelect value={chapter} onChange={(e) => set("chapter", e.target.value)}>
            {chapters.map((c) => (
              <option key={c} value={c}>
                {c || "(no chapter)"}
              </option>
            ))}
          </NativeSelect>
          <NativeSelect value={swarmId ?? ""} onChange={(e) => set("swarm", e.target.value)}>
            {swarms.map((s) => (
              <option key={s.id} value={s.id}>
                {s.name}
              </option>
            ))}
          </NativeSelect>
          <Badge variant="outline">
            {done}/{visible.length} done
          </Badge>
        </>
      }
    >
      <div className="min-w-0 flex-1">
        <ErrorNote error={nodesQ.error} />
        {visible.length ? (
          <GraphCanvas nodes={nodes} edges={edges} selected={selected} onSelect={(id) => set("node", id)} direction="DOWN" />
        ) : (
          <Empty>No progression nodes. They come from the content import (FTB Quests chapters, advancements).</Empty>
        )}
      </div>
      {node ? <NodePanel node={node} status={status.get(node.id)} swarmId={swarmId} /> : null}
    </Screen>
  );
}
