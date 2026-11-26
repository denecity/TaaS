import { ChevronDownIcon, ChevronRightIcon } from "lucide-react";
import { useState } from "react";
import { cn } from "@/lib/utils";

function Leaf({ value }: { value: unknown }) {
  if (value === null) return <span className="text-muted-foreground">null</span>;
  if (typeof value === "string") return <span className="text-success">"{value}"</span>;
  if (typeof value === "number") return <span className="text-info">{value}</span>;
  if (typeof value === "boolean") return <span className="text-warning">{String(value)}</span>;
  return <span>{String(value)}</span>;
}

function Node({ name, value, depth }: { name?: string; value: unknown; depth: number }) {
  const isObj = value !== null && typeof value === "object";
  const [open, setOpen] = useState(depth < 2);
  const label = name !== undefined ? <span className="text-muted-foreground">{name}: </span> : null;
  if (!isObj) {
    return (
      <div>
        {label}
        <Leaf value={value} />
      </div>
    );
  }
  const entries = Array.isArray(value) ? value.map((v, i) => [String(i), v] as const) : Object.entries(value as object);
  const brackets = Array.isArray(value) ? ["[", "]"] : ["{", "}"];
  return (
    <div>
      <button type="button" className="inline-flex items-center hover:text-foreground" onClick={() => setOpen(!open)}>
        {open ? <ChevronDownIcon className="size-3" /> : <ChevronRightIcon className="size-3" />}
        {label}
        <span className="text-muted-foreground">
          {brackets[0]}
          {open ? "" : ` ${entries.length} ${brackets[1]}`}
        </span>
      </button>
      {open ? (
        <div className="ml-4 border-l pl-2">
          {entries.map(([k, v]) => (
            <Node key={k} name={k} value={v} depth={depth + 1} />
          ))}
          <span className="text-muted-foreground">{brackets[1]}</span>
        </div>
      ) : null}
    </div>
  );
}

export function JsonView({ value, className }: { value: unknown; className?: string }) {
  return (
    <div className={cn("overflow-auto rounded-md bg-muted/40 p-2 font-mono text-xs", className)}>
      <Node value={value} depth={0} />
    </div>
  );
}
