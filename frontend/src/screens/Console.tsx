import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { BotIcon, PauseIcon, PlayIcon, SendIcon, Trash2Icon, WrenchIcon } from "lucide-react";
import { useEffect, useMemo, useRef, useState } from "react";
import { Link } from "react-router";
import { api } from "@/api/client";
import type { ChatMessage, ChatResult, LlmStatus, PlanResult, Proposal } from "@/api/types";
import { ws } from "@/api/ws";
import { JsonView } from "@/components/JsonView";
import { Empty, ErrorNote, NativeSelect, Screen, Section } from "@/components/layout";
import { StatusBadge } from "@/components/status";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Input, Textarea } from "@/components/ui/input";
import { Checkbox, Label, ScrollArea, Tabs, TabsContent, TabsList, TabsTrigger } from "@/components/ui/primitives";
import { useSimRuns, useSwarmList } from "@/hooks/queries";
import { describeOp, opTone } from "@/lib/patch";
import { ago, cn } from "@/lib/utils";
import { filterLogs, type LogFilter, useLogs } from "@/stores/logStore";
import { SimReport } from "./Staging";

const LEVEL_TONE: Record<string, string> = { DEBUG: "text-muted-foreground", WARNING: "text-warning", ERROR: "text-destructive", CRITICAL: "text-destructive" };

function Logs() {
  const entries = useLogs((s) => s.entries);
  const filter = useLogs((s) => s.filter);
  const setFilter = useLogs((s) => s.setFilter);
  const paused = useLogs((s) => s.paused);
  const setPaused = useLogs((s) => s.setPaused);
  const clear = useLogs((s) => s.clear);
  const rows = useMemo(() => filterLogs(entries, filter).slice(-1000), [entries, filter]);
  const end = useRef<HTMLDivElement>(null);
  const [follow, setFollow] = useState(true);
  useEffect(() => {
    if (follow) end.current?.scrollIntoView({ block: "end" });
  }, [rows, follow]);
  return (
    <div className="flex h-full flex-col gap-2">
      <div className="flex flex-wrap items-center gap-2">
        <NativeSelect value={filter.level} onChange={(e) => setFilter({ level: e.target.value as LogFilter["level"] })}>
          {["DEBUG", "INFO", "WARNING", "ERROR"].map((l) => (
            <option key={l}>{l}</option>
          ))}
        </NativeSelect>
        <Input className="h-9 w-64" placeholder="text or logger" value={filter.text} onChange={(e) => setFilter({ text: e.target.value })} />
        <Input
          className="h-9 w-28"
          placeholder="turtle id"
          value={filter.turtleId ?? ""}
          onChange={(e) => setFilter({ turtleId: e.target.value ? Number(e.target.value) : null })}
        />
        <Input className="h-9 w-48" placeholder="task id" value={filter.taskId ?? ""} onChange={(e) => setFilter({ taskId: e.target.value || null })} />
        <Label className="flex items-center gap-1.5 text-xs">
          <Checkbox checked={follow} onCheckedChange={(c) => setFollow(c === true)} /> follow
        </Label>
        <Button size="sm" variant="outline" onClick={() => setPaused(!paused)}>
          {paused ? <PlayIcon /> : <PauseIcon />} {paused ? "Resume" : "Pause"}
        </Button>
        <Button size="sm" variant="ghost" onClick={clear}>
          <Trash2Icon /> Clear
        </Button>
        <span className="text-xs text-muted-foreground">
          {rows.length} of {entries.length}
        </span>
      </div>
      <ScrollArea className="min-h-0 flex-1 rounded-md border bg-muted/20">
        <div className="p-2 font-mono text-xs">
          {rows.map((e, i) => (
            <div key={`${e.t}-${i}`} className={cn("flex gap-2 py-px", LEVEL_TONE[e.level])}>
              <span className="shrink-0 text-muted-foreground">{new Date(e.t).toLocaleTimeString()}</span>
              <span className="w-14 shrink-0">{e.level}</span>
              <span className="w-40 shrink-0 truncate text-muted-foreground">{e.logger}</span>
              <span className="min-w-0 break-words">{e.message}</span>
              {e.turtle_id != null ? <span className="shrink-0 text-info">#{e.turtle_id}</span> : null}
              {e.task_id ? <span className="shrink-0 text-muted-foreground">{e.task_id}</span> : null}
            </div>
          ))}
          {!rows.length ? <div className="text-muted-foreground">No log lines yet (they arrive live from the server).</div> : null}
          <div ref={end} />
        </div>
      </ScrollArea>
    </div>
  );
}

function MessageView({ m }: { m: ChatMessage }) {
  if (m.role === "tool") {
    return (
      <details className="rounded border bg-muted/30 px-2 py-1 text-xs">
        <summary className="cursor-pointer text-muted-foreground">
          <WrenchIcon className="inline size-3" /> {m.name ?? "tool"} result
        </summary>
        <pre className="mt-1 max-h-48 overflow-auto whitespace-pre-wrap">{m.content}</pre>
      </details>
    );
  }
  return (
    <div className={cn("rounded-md px-3 py-2 text-sm", m.role === "user" ? "ml-12 bg-primary/15" : "mr-12 bg-muted/50")}>
      {m.content ? <div className="whitespace-pre-wrap">{m.content}</div> : null}
      {(m.tool_calls ?? []).map((c, i) => {
        const f = (c as { function?: { name?: string; arguments?: string } }).function;
        return (
          <div key={i} className="mt-1 font-mono text-xs text-muted-foreground">
            → {f?.name}({f?.arguments})
          </div>
        );
      })}
    </div>
  );
}

function Chat() {
  const status = useQuery({ queryKey: ["llm", "status"], queryFn: () => api.get<LlmStatus>("llm/status") });
  const swarms = useSwarmList();
  const [convo, setConvo] = useState<ChatMessage[]>([]);
  const [session, setSession] = useState<string | null>(null);
  const [live, setLive] = useState<ChatMessage[]>([]);
  const [text, setText] = useState("");
  const [mode, setMode] = useState<"chat" | "plan">("chat");
  const [swarm, setSwarm] = useState("");
  const [planned, setPlanned] = useState<string[]>([]);
  useEffect(
    () =>
      ws.subscribe("llm.message", (e) => {
        if (e.payload.message.role === "system") return;
        if (session === null || e.payload.session_id === session || e.payload.session_id.startsWith("plan")) setLive((l) => [...l, e.payload.message]);
      }),
    [session],
  );
  const send = useMutation({
    mutationFn: async (content: string) => {
      const user: ChatMessage = { role: "user", content };
      setConvo((c) => [...c, user]);
      setLive([]);
      if (mode === "plan") {
        const r = await api.post<PlanResult>("llm/plan", { prompt: content, swarm_id: swarm || swarms[0]?.id || null });
        setPlanned(r.goal_ids ?? []);
        return r.chat;
      }
      return api.post<ChatResult>("llm/chat", { messages: [...convo, user], session_id: session });
    },
    onSuccess: (r) => {
      if (mode === "chat") setSession(r.session_id);
      setConvo((c) => (mode === "chat" ? r.messages.filter((m) => m.role !== "system") : [...c, ...r.messages.filter((m) => m.role !== "system" && m.role !== "user")]));
      setLive([]);
    },
  });
  const s = status.data;
  return (
    <div className="flex h-full flex-col gap-2">
      <div className="flex items-center gap-2 text-sm">
        <BotIcon className="size-4" />
        {s ? (
          <>
            <Badge variant={s.enabled ? "success" : "secondary"}>{s.enabled ? "enabled" : "no API key"}</Badge>
            <span className="font-mono text-xs">{s.model}</span>
            <span className="text-xs text-muted-foreground">
              {s.tools.length} tools · {s.max_steps} steps · auto repair {s.auto_repair ? "on" : "off"}
            </span>
          </>
        ) : null}
        <div className="ml-auto flex items-center gap-2">
          <NativeSelect value={mode} onChange={(e) => setMode(e.target.value as "chat" | "plan")}>
            <option value="chat">chat (all tools)</option>
            <option value="plan">planner (creates draft goals)</option>
          </NativeSelect>
          {mode === "plan" ? (
            <NativeSelect value={swarm} onChange={(e) => setSwarm(e.target.value)}>
              {swarms.map((x) => (
                <option key={x.id} value={x.id}>
                  {x.name}
                </option>
              ))}
            </NativeSelect>
          ) : null}
          <Button
            size="sm"
            variant="ghost"
            onClick={() => {
              setConvo([]);
              setSession(null);
              setLive([]);
              setPlanned([]);
            }}
          >
            New conversation
          </Button>
        </div>
      </div>
      {!s?.enabled ? (
        <p className="text-xs text-muted-foreground">
          Set an OpenRouter API key in <Link className="text-primary underline" to="/settings">Settings</Link> to talk to the model.
        </p>
      ) : null}
      <ScrollArea className="min-h-0 flex-1 rounded-md border">
        <div className="space-y-2 p-3">
          {convo.map((m, i) => (
            <MessageView key={i} m={m} />
          ))}
          {send.isPending
            ? live.filter((m) => m.role !== "user").map((m, i) => (
                <div key={`l${i}`} className="opacity-70">
                  <MessageView m={m} />
                </div>
              ))
            : null}
          {send.isPending ? <p className="text-xs text-muted-foreground">Thinking…</p> : null}
          {planned.length ? (
            <div className="flex flex-wrap gap-2 text-sm">
              Draft goals:
              {planned.map((g) => (
                <Link key={g} className="text-primary underline" to={`/staging?goal=${g}`}>
                  {g}
                </Link>
              ))}
            </div>
          ) : null}
          {!convo.length && !send.isPending ? <Empty>Ask about the fleet, or tell it what to build.</Empty> : null}
        </div>
      </ScrollArea>
      <ErrorNote error={send.error} />
      <div className="flex gap-2">
        <Textarea
          className="min-h-12"
          value={text}
          placeholder={mode === "plan" ? "Describe what the swarm should do" : "Message"}
          onChange={(e) => setText(e.target.value)}
          onKeyDown={(e) => {
            if (e.key === "Enter" && !e.shiftKey && text.trim()) {
              e.preventDefault();
              send.mutate(text.trim());
              setText("");
            }
          }}
        />
        <Button
          disabled={!text.trim() || send.isPending || !s?.enabled}
          onClick={() => {
            send.mutate(text.trim());
            setText("");
          }}
        >
          <SendIcon />
        </Button>
      </div>
    </div>
  );
}

function Proposals() {
  const qc = useQueryClient();
  const [status, setStatus] = useState("proposed");
  const list = useQuery({ queryKey: ["llm", "proposals", status], queryFn: () => api.get<Proposal[]>("llm/proposals", { status: status || undefined }) });
  const act = useMutation({
    mutationFn: ({ id, what }: { id: string; what: "apply" | "reject" }) => api.post<Proposal>(`llm/proposals/${id}/${what}`),
    onSuccess: () => void qc.invalidateQueries({ queryKey: ["llm", "proposals"] }),
  });
  return (
    <div className="space-y-3">
      <NativeSelect value={status} onChange={(e) => setStatus(e.target.value)}>
        <option value="proposed">proposed</option>
        <option value="applied">applied</option>
        <option value="rejected">rejected</option>
        <option value="failed">failed</option>
        <option value="">all</option>
      </NativeSelect>
      <ErrorNote error={act.error ?? list.error} />
      {(list.data ?? []).map((p) => (
        <div key={p.id} className="space-y-2 rounded-md border p-3" data-proposal={p.id}>
          <div className="flex items-center gap-2">
            <StatusBadge status={p.status} />
            <Link className="text-sm hover:text-primary" to={`/staging?swarm=${p.swarm_id}&goal=${p.goal_id}&task=${p.task_id}`}>
              repair of {p.task_id}
            </Link>
            <span className="ml-auto text-xs text-muted-foreground">{ago(p.created_at)}</span>
          </div>
          {p.reason ? <p className="text-sm">{p.reason}</p> : null}
          <div className="font-mono text-xs">
            {((p.patch.ops ?? []) as Record<string, unknown>[]).map((op, i) => (
              <div key={i} className={opTone(op)}>
                {describeOp(op)}
              </div>
            ))}
          </div>
          {p.error ? <p className="text-xs text-destructive">{p.error}</p> : null}
          {p.status === "proposed" ? (
            <div className="flex gap-1.5">
              <Button size="sm" onClick={() => act.mutate({ id: p.id, what: "apply" })}>
                Apply and retry
              </Button>
              <Button size="sm" variant="outline" onClick={() => act.mutate({ id: p.id, what: "reject" })}>
                Reject
              </Button>
            </div>
          ) : null}
          <details>
            <summary className="cursor-pointer text-xs text-muted-foreground">patch</summary>
            <JsonView value={p.patch} />
          </details>
        </div>
      ))}
      {list.data && !list.data.length ? <Empty>No proposals.</Empty> : null}
    </div>
  );
}

function SimRuns() {
  const runs = useSimRuns();
  const [sel, setSel] = useState<string | null>(null);
  const list = [...(runs.data ?? [])].sort((a, b) => (b.created_at ?? 0) - (a.created_at ?? 0));
  const run = list.find((r) => r.id === sel) ?? list[0];
  return (
    <div className="grid h-full grid-cols-[18rem_1fr] gap-3">
      <ScrollArea className="rounded-md border">
        {list.map((r) => (
          <button key={r.id} type="button" onClick={() => setSel(r.id)} className={cn("block w-full border-b px-2 py-1.5 text-left text-sm hover:bg-accent", run?.id === r.id && "bg-accent")}>
            <div className="flex items-center gap-2">
              <span className="font-mono text-xs">{r.id}</span>
              <StatusBadge status={r.status} className="ml-auto" />
            </div>
            <div className="text-xs text-muted-foreground">
              goal {r.goal_id} · {ago(r.created_at)}
            </div>
          </button>
        ))}
        {!list.length ? <Empty>No dry runs yet (Staging → Simulate).</Empty> : null}
      </ScrollArea>
      <ScrollArea className="rounded-md border p-3">{run ? <SimReport run={run} /> : null}</ScrollArea>
    </div>
  );
}

export function ConsoleScreen() {
  return (
    <Screen title="Console" className="p-3">
      <Tabs defaultValue="logs" className="flex h-full flex-col">
        <TabsList>
          <TabsTrigger value="logs">Logs</TabsTrigger>
          <TabsTrigger value="chat">LLM chat</TabsTrigger>
          <TabsTrigger value="proposals">Repair proposals</TabsTrigger>
          <TabsTrigger value="sim">Simulation runs</TabsTrigger>
        </TabsList>
        <TabsContent value="logs" className="min-h-0 flex-1 pt-2">
          <Logs />
        </TabsContent>
        <TabsContent value="chat" className="min-h-0 flex-1 pt-2">
          <Chat />
        </TabsContent>
        <TabsContent value="proposals" className="min-h-0 flex-1 overflow-auto pt-2">
          <Section title="">
            <Proposals />
          </Section>
        </TabsContent>
        <TabsContent value="sim" className="min-h-0 flex-1 pt-2">
          <SimRuns />
        </TabsContent>
      </Tabs>
    </Screen>
  );
}
