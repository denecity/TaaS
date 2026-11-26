/**
 * React Flow canvas laid out by elkjs in a worker. Used by Staging (task graphs), Progression (quest trees) and the
 * production plan preview. Edges point from a prerequisite to what needs it.
 */
import {
  Background,
  type Connection,
  Controls,
  type Edge,
  Handle,
  MarkerType,
  MiniMap,
  type Node,
  type NodeProps,
  Position,
  ReactFlow,
  useEdgesState,
  useNodesState,
} from "@xyflow/react";
import "@xyflow/react/dist/style.css";
import { useEffect, useMemo, useState } from "react";
import { layout, type Positions } from "@/lib/layout";
import { cn } from "@/lib/utils";

export interface GraphNode {
  id: string;
  label: React.ReactNode;
  sub?: React.ReactNode;
  color?: string;
  badge?: React.ReactNode;
  icon?: React.ReactNode;
  progress?: number | null;
  width?: number;
  height?: number;
  dim?: boolean;
}

export interface GraphEdge {
  source: string;
  target: string;
  animated?: boolean;
  dashed?: boolean;
}

type BoxData = GraphNode & { selected: boolean; editable: boolean; horizontal: boolean } & Record<string, unknown>;
type BoxNode = Node<BoxData, "box">;

const W = 200;
const H = 64;

function BoxNodeView({ data }: NodeProps<BoxNode>) {
  return (
    <div
      className={cn(
        "relative overflow-hidden rounded-md border bg-card text-card-foreground shadow-sm",
        data.selected && "ring-2 ring-ring",
        data.dim && "opacity-50",
      )}
      style={{ width: data.width ?? W, minHeight: data.height ?? H }}
      data-node={data.id}
    >
      <div className="absolute inset-y-0 left-0 w-1" style={{ background: data.color ?? "var(--border)" }} />
      <Handle type="target" position={data.horizontal ? Position.Left : Position.Top} isConnectable={data.editable} />
      <div className="flex items-start gap-2 py-1.5 pr-2 pl-3">
        {data.icon}
        <div className="min-w-0 flex-1">
          <div className="truncate text-xs font-medium">{data.label}</div>
          {data.sub ? <div className="truncate text-[11px] text-muted-foreground">{data.sub}</div> : null}
          {data.badge ? <div className="mt-1">{data.badge}</div> : null}
        </div>
      </div>
      {data.progress != null ? (
        <div className="absolute inset-x-0 bottom-0 h-0.5 bg-muted">
          <div className="h-full bg-info" style={{ width: `${Math.round(data.progress * 100)}%` }} />
        </div>
      ) : null}
      <Handle type="source" position={data.horizontal ? Position.Right : Position.Bottom} isConnectable={data.editable} />
    </div>
  );
}

const nodeTypes = { box: BoxNodeView };

export function GraphCanvas({
  nodes,
  edges,
  selected,
  onSelect,
  onConnect,
  onDeleteEdge,
  onDeleteNode,
  direction = "RIGHT",
  className,
  minimap = true,
}: {
  nodes: GraphNode[];
  edges: GraphEdge[];
  selected?: string | null;
  onSelect?: (id: string | null) => void;
  onConnect?: (source: string, target: string) => void;
  onDeleteEdge?: (source: string, target: string) => void;
  onDeleteNode?: (id: string) => void;
  direction?: "RIGHT" | "DOWN";
  className?: string;
  minimap?: boolean;
}) {
  const editable = !!onConnect;
  const horizontal = direction === "RIGHT";
  const shape = useMemo(
    () => JSON.stringify([nodes.map((n) => [n.id, n.width ?? W, n.height ?? H]), edges.map((e) => [e.source, e.target]), direction]),
    [nodes, edges, direction],
  );
  const [positions, setPositions] = useState<Positions>({});
  const [ready, setReady] = useState(false);
  useEffect(() => {
    let cancelled = false;
    const [ns, es, dir] = JSON.parse(shape) as [[string, number, number][], [string, string][], "RIGHT" | "DOWN"];
    layout({
      nodes: ns.map(([id, width, height]) => ({ id, width, height })),
      edges: es.map(([source, target]) => ({ id: `${source}->${target}`, source, target })),
      direction: dir,
    })
      .then((p) => {
        if (!cancelled) {
          setPositions(p);
          setReady(true);
        }
      })
      .catch(() => {
        if (!cancelled) {
          setPositions(Object.fromEntries(ns.map(([id], i) => [id, { x: (i % 6) * (W + 40), y: Math.floor(i / 6) * (H + 40) }])));
          setReady(true);
        }
      });
    return () => {
      cancelled = true;
    };
  }, [shape]);

  const [rfNodes, setRfNodes, onNodesChange] = useNodesState<BoxNode>([]);
  const [rfEdges, setRfEdges, onEdgesChange] = useEdgesState<Edge>([]);
  useEffect(() => {
    setRfNodes((prev) => {
      const held = new Map(prev.map((n) => [n.id, n.position]));
      return nodes.map((n) => ({
        id: n.id,
        type: "box" as const,
        position: positions[n.id] ?? held.get(n.id) ?? { x: 0, y: 0 },
        data: { ...n, selected: n.id === selected, editable, horizontal },
        selected: n.id === selected,
        deletable: !!onDeleteNode,
      }));
    });
  }, [nodes, positions, selected, editable, horizontal, onDeleteNode, setRfNodes]);
  useEffect(() => {
    setRfEdges(
      edges.map((e) => ({
        id: `${e.source}->${e.target}`,
        source: e.source,
        target: e.target,
        animated: e.animated,
        style: e.dashed ? { strokeDasharray: "4 3" } : undefined,
        markerEnd: { type: MarkerType.ArrowClosed },
        deletable: !!onDeleteEdge,
      })),
    );
  }, [edges, onDeleteEdge, setRfEdges]);

  return (
    <div className={cn("h-full w-full", className)} data-ready={ready}>
      <ReactFlow<BoxNode, Edge>
        nodes={rfNodes}
        edges={rfEdges}
        nodeTypes={nodeTypes}
        onNodesChange={onNodesChange}
        onEdgesChange={onEdgesChange}
        onNodeClick={(_, n) => onSelect?.(n.id)}
        onPaneClick={() => onSelect?.(null)}
        onConnect={(c: Connection) => {
          if (c.source && c.target && c.source !== c.target) onConnect?.(c.source, c.target);
        }}
        onEdgesDelete={(es) => {
          for (const e of es) onDeleteEdge?.(e.source, e.target);
        }}
        onNodesDelete={(ns) => {
          for (const n of ns) onDeleteNode?.(n.id);
        }}
        nodesConnectable={editable}
        deleteKeyCode={onDeleteEdge || onDeleteNode ? ["Delete", "Backspace"] : null}
        fitView
        minZoom={0.1}
        proOptions={{ hideAttribution: true }}
        forceColorMode="dark"
        key={ready ? "laid-out" : "pending"}
      >
        <Background gap={24} size={1} />
        <Controls showInteractive={false} />
        {minimap ? <MiniMap pannable zoomable nodeColor={(n) => (n.data as BoxData | undefined)?.color ?? "#666"} /> : null}
      </ReactFlow>
    </div>
  );
}
