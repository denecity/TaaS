/** One-line descriptions of graph patch operations (version history, LLM proposals). */

export function describeOp(op: Record<string, unknown>): string {
  switch (op.op) {
    case "add_task": {
      const t = op.task as { title?: string; skill?: string } | undefined;
      return `+ task ${t?.title ?? ""} (${t?.skill ?? "?"})`;
    }
    case "remove_task":
      return `- task ${String(op.task_id)}`;
    case "update_task": {
      const fields = Object.keys(op).filter((k) => !["op", "task_id"].includes(k) && op[k] !== null && op[k] !== false);
      return `~ task ${String(op.task_id)}: ${fields.join(", ")}`;
    }
    case "add_edge":
      return `+ edge ${String(op.depends_on)} → ${String(op.task_id)}`;
    case "remove_edge":
      return `- edge ${String(op.depends_on)} → ${String(op.task_id)}`;
    default:
      // The first version of a graph holds the task specs it was created with.
      return op.title ? `+ task ${String(op.title)} (${String(op.skill)})` : JSON.stringify(op);
  }
}

export function opTone(op: Record<string, unknown>): string {
  const k = String(op.op ?? "");
  if (k.startsWith("remove")) return "text-destructive";
  if (k.startsWith("update")) return "text-warning";
  return "text-success";
}
