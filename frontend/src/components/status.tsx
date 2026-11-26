import { AlertTriangleIcon, CompassIcon, CrosshairIcon } from "lucide-react";
import type { HealthFlag, Pose } from "@/api/types";
import { Badge, type BadgeVariant } from "@/components/ui/badge";
import { Tooltip, TooltipContent, TooltipTrigger } from "@/components/ui/primitives";
import { ago, cn } from "@/lib/utils";

const VARIANTS: Record<string, BadgeVariant> = {
  idle: "secondary",
  busy: "info",
  running: "info",
  assigned: "info",
  ready: "outline",
  pending: "outline",
  draft: "outline",
  planned: "secondary",
  blocked: "warning",
  paused: "warning",
  maintenance: "warning",
  building: "info",
  done: "success",
  applied: "success",
  available: "info",
  ok: "success",
  ok_oriented: "success",
  approximate: "warning",
  failed: "destructive",
  error: "destructive",
  timeout: "destructive",
  broken: "destructive",
  impossible: "destructive",
  rejected: "secondary",
  cancelled: "secondary",
  offline: "secondary",
  locked: "secondary",
  unknown: "secondary",
  proposed: "warning",
};

/** Hex colours per status, for graph nodes and 3D markers. */
export const STATUS_COLORS: Record<string, string> = {
  pending: "#64748b",
  ready: "#94a3b8",
  assigned: "#38bdf8",
  running: "#3b82f6",
  paused: "#f59e0b",
  blocked: "#f97316",
  done: "#22c55e",
  failed: "#ef4444",
  cancelled: "#6b7280",
  available: "#38bdf8",
  locked: "#475569",
  draft: "#a3a3a3",
};

export function StatusBadge({ status, className }: { status: string | null | undefined; className?: string }) {
  const s = status ?? "unknown";
  return (
    <Badge variant={VARIANTS[s] ?? "outline"} className={className} data-status={s}>
      {s.replace(/_/g, " ")}
    </Badge>
  );
}

export function HealthFlags({ health, compact = false }: { health: HealthFlag[] | undefined; compact?: boolean }) {
  if (!health?.length) return compact ? null : <span className="text-xs text-muted-foreground">healthy</span>;
  return (
    <span className="inline-flex flex-wrap gap-1">
      {health.map((h) => (
        <Tooltip key={h.kind}>
          <TooltipTrigger asChild>
            <Badge variant={h.kind === "offline" || h.kind === "stuck" ? "destructive" : "warning"}>
              <AlertTriangleIcon />
              {compact ? null : h.kind.replace(/_/g, " ")}
            </Badge>
          </TooltipTrigger>
          <TooltipContent>
            <div className="font-medium">{h.kind.replace(/_/g, " ")}</div>
            <div>{h.message}</div>
            <div className="text-muted-foreground">since {ago(h.since)}</div>
          </TooltipContent>
        </Tooltip>
      ))}
    </span>
  );
}

const HEADINGS = ["north", "east", "south", "west"];

export function PoseBadge({ pose, className }: { pose: Pose | null | undefined; className?: string }) {
  if (!pose) return <span className={cn("text-xs text-muted-foreground", className)}>no pose</span>;
  const shaky = pose.uncertain || pose.heading_uncertain;
  return (
    <Tooltip>
      <TooltipTrigger asChild>
        <span className={cn("inline-flex items-center gap-1 font-mono text-xs", shaky && "text-warning", className)}>
          <CrosshairIcon className="size-3" />
          {pose.x} {pose.y} {pose.z}
          <CompassIcon className="ml-1 size-3" />
          {HEADINGS[pose.heading]?.[0]?.toUpperCase()}
        </span>
      </TooltipTrigger>
      <TooltipContent>
        <div>
          {pose.x}, {pose.y}, {pose.z} facing {HEADINGS[pose.heading]}
        </div>
        <div>
          source {pose.source.replace("_", " ")} (last fix {pose.fix_source}, {pose.moves_since_fix ?? 0} moves since)
        </div>
        <div className="text-muted-foreground">updated {ago(pose.t)}</div>
        {shaky ? <div className="text-warning">uncertain {pose.heading_uncertain ? "heading" : "position"}</div> : null}
      </TooltipContent>
    </Tooltip>
  );
}

export function FuelBar({ fuel, limit }: { fuel: number | "unlimited" | null | undefined; limit: number | "unlimited" | null | undefined }) {
  if (fuel === "unlimited") return <span className="text-xs text-muted-foreground">fuel unlimited</span>;
  if (fuel == null) return <span className="text-xs text-muted-foreground">fuel ?</span>;
  const max = typeof limit === "number" && limit > 0 ? limit : Math.max(fuel, 1);
  const pct = Math.max(0, Math.min(100, (fuel / max) * 100));
  return (
    <div className="flex items-center gap-2" title={`${fuel} / ${max}`}>
      <div className="h-1.5 flex-1 overflow-hidden rounded bg-muted">
        <div className={cn("h-full", pct < 10 ? "bg-destructive" : pct < 30 ? "bg-warning" : "bg-success")} style={{ width: `${pct}%` }} />
      </div>
      <span className="font-mono text-xs text-muted-foreground">{fuel}</span>
    </div>
  );
}

export function ProgressBar({ value, className }: { value: number | null | undefined; className?: string }) {
  const pct = Math.max(0, Math.min(100, (value ?? 0) * 100));
  return (
    <div className={cn("h-1 overflow-hidden rounded bg-muted", className)}>
      <div className="h-full bg-info transition-[width]" style={{ width: `${pct}%` }} />
    </div>
  );
}
