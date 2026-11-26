import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { CopyIcon, DownloadIcon, Trash2Icon } from "lucide-react";
import { useEffect, useState } from "react";
import { Link } from "react-router";
import { api } from "@/api/client";
import { loadContent } from "@/api/live";
import type { ContentStatus, Health, PluginStatus, ReportEntry, SettingsView, SnapshotInfo } from "@/api/types";
import { Empty, ErrorNote, Field, KeyValue, NativeSelect, Screen, Section } from "@/components/layout";
import { ProgressBar } from "@/components/status";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Card } from "@/components/ui/card";
import { Input } from "@/components/ui/input";
import { Checkbox, Label } from "@/components/ui/primitives";
import { Table, TableBody, TableCell, TableHead, TableHeader, TableRow } from "@/components/ui/table";
import { useSettings } from "@/hooks/queries";
import { ago, duration } from "@/lib/utils";
import { useContent } from "@/stores/contentStore";

function RuntimeSettings({ s }: { s: SettingsView }) {
  const qc = useQueryClient();
  const worlds = useQuery({ queryKey: ["sim", "worlds"], queryFn: () => api.get<string[]>("sim/worlds") });
  const [key, setKey] = useState("");
  const [model, setModel] = useState(s.llm.model);
  const [maxSteps, setMaxSteps] = useState(s.llm.max_steps);
  const [autoRepair, setAutoRepair] = useState(s.llm.auto_repair);
  const [baseUrl, setBaseUrl] = useState(s.llm.base_url);
  const [world, setWorld] = useState(s.sim_default_world);
  useEffect(() => {
    setModel(s.llm.model);
    setMaxSteps(s.llm.max_steps);
    setAutoRepair(s.llm.auto_repair);
    setBaseUrl(s.llm.base_url);
    setWorld(s.sim_default_world);
  }, [s]);
  const save = useMutation({
    mutationFn: (body: Record<string, unknown>) => api.patch<SettingsView>("settings", body),
    onSuccess: () => {
      setKey("");
      void qc.invalidateQueries({ queryKey: ["settings"] });
      void qc.invalidateQueries({ queryKey: ["llm", "status"] });
    },
  });
  return (
    <Section title="Runtime settings" actions={<span className="text-xs text-muted-foreground">stored in the database, over taas.toml</span>}>
      <div className="grid max-w-2xl grid-cols-2 gap-3">
        <Field label={`OpenRouter API key (${s.llm.api_key_set ? "set" : "not set"})`} hint="Never sent back to the browser.">
          <div className="flex gap-1">
            <Input type="password" autoComplete="off" value={key} placeholder={s.llm.api_key_set ? "••••••••" : "sk-or-…"} onChange={(e) => setKey(e.target.value)} />
            {s.llm.api_key_set ? (
              <Button variant="outline" onClick={() => save.mutate({ openrouter_api_key: "" })}>
                Remove
              </Button>
            ) : null}
          </div>
        </Field>
        <Field label="Model">
          <Input value={model} onChange={(e) => setModel(e.target.value)} />
        </Field>
        <Field label="Max tool steps per conversation">
          <Input type="number" min={1} max={200} value={maxSteps} onChange={(e) => setMaxSteps(Number(e.target.value))} />
        </Field>
        <Field label="Base URL">
          <Input value={baseUrl} onChange={(e) => setBaseUrl(e.target.value)} />
        </Field>
        <Label className="flex items-center gap-2 text-sm">
          <Checkbox checked={autoRepair} onCheckedChange={(c) => setAutoRepair(c === true)} />
          Ask the model for a repair when a task blocks or fails its last attempt
        </Label>
        <Field label="Simulation world for unseen cells">
          <NativeSelect value={world} onChange={(e) => setWorld(e.target.value)}>
            {(worlds.data ?? [world]).map((w) => (
              <option key={w}>{w}</option>
            ))}
          </NativeSelect>
        </Field>
      </div>
      <ErrorNote error={save.error} />
      <Button
        className="w-fit"
        disabled={save.isPending}
        onClick={() =>
          save.mutate({
            ...(key ? { openrouter_api_key: key } : {}),
            model,
            max_steps: maxSteps,
            auto_repair: autoRepair,
            base_url: baseUrl,
            sim_default_world: world,
          })
        }
      >
        Save
      </Button>
    </Section>
  );
}

function Firmware({ publicUrl }: { publicUrl: string }) {
  const cmd = `wget run ${publicUrl.replace(/\/$/, "")}/firmware/install.lua`;
  return (
    <Section title="Turtle firmware">
      <p className="text-sm text-muted-foreground">Run this on a turtle (it needs the HTTP API enabled). It installs the firmware and connects back to this server.</p>
      <div className="flex max-w-2xl items-center gap-2">
        <code className="flex-1 rounded-md bg-muted px-2 py-1.5 font-mono text-sm" data-install-command>
          {cmd}
        </code>
        <Button variant="outline" size="icon" onClick={() => void navigator.clipboard?.writeText(cmd)} aria-label="copy">
          <CopyIcon />
        </Button>
      </div>
      <p className="text-xs text-muted-foreground">
        The address comes from <code>server.public_url</code> in <code>taas.toml</code>; it must be reachable from the Minecraft server.
      </p>
    </Section>
  );
}

function Content() {
  const qc = useQueryClient();
  const status = useContent((s) => s.status);
  const progress = useContent((s) => s.progress);
  const [force, setForce] = useState(false);
  const snapshots = useQuery({ queryKey: ["content", "snapshots"], queryFn: () => api.get<SnapshotInfo[]>("content/snapshots") });
  const report = useQuery({ queryKey: ["content", "report"], queryFn: () => api.get<ReportEntry[]>("content/report"), enabled: !!status?.active });
  const start = useMutation({
    mutationFn: () => api.post<ContentStatus>("content/import", { force, activate: true }),
    onSuccess: (s) => useContent.getState().setStatus(s),
  });
  const snap = useMutation({
    mutationFn: async ({ id, what }: { id: string; what: "activate" | "delete" }): Promise<void> => {
      if (what === "activate") await api.post<ContentStatus>(`content/snapshots/${id}/activate`);
      else await api.del(`content/snapshots/${id}`);
    },
    onSuccess: () => {
      void loadContent();
      void qc.invalidateQueries({ queryKey: ["content"] });
    },
  });
  const a = status?.active;
  const importing = status?.importing ?? false;
  const levels = (report.data ?? []).reduce<Record<string, number>>((acc, r) => ({ ...acc, [r.level ?? "info"]: (acc[r.level ?? "info"] ?? 0) + 1 }), {});
  return (
    <Section title="Content">
      <KeyValue
        rows={[
          ["Client folder", <code key="c" className="text-xs">{status?.client_path ?? "?"}</code>],
          ["Active snapshot", a ? <span key="a" className="font-mono text-xs">{a.id}</span> : "none"],
          ["Pack", a ? `${a.pack_name ?? "?"} ${a.pack_version ?? ""}` : "-"],
          ["Minecraft", a ? `${a.minecraft ?? "?"} (${a.loader ?? "?"} ${a.loader_version ?? ""})` : "-"],
          ["Contents", a ? Object.entries(a.stats ?? {}).map(([k, v]) => `${v} ${k}`).join(", ") : "-"],
        ]}
      />
      <div className="flex items-center gap-3">
        <Button disabled={importing || start.isPending} onClick={() => start.mutate()}>
          <DownloadIcon /> {importing ? "Importing…" : "Import client folder"}
        </Button>
        <Label className="flex items-center gap-1.5 text-xs">
          <Checkbox checked={force} onCheckedChange={(c) => setForce(c === true)} /> rebuild even if nothing changed
        </Label>
      </div>
      {progress && (importing || !progress.finished || progress.error) ? (
        <Card className="max-w-2xl gap-1 p-3">
          <div className="flex justify-between text-sm">
            <span>{progress.stage}</span>
            <span className="text-muted-foreground">
              {progress.done}/{progress.total}
            </span>
          </div>
          <ProgressBar value={progress.total ? progress.done / progress.total : null} />
          {progress.message ? <p className="text-xs text-muted-foreground">{progress.message}</p> : null}
          {progress.error ? <p className="text-xs text-destructive">{progress.error}</p> : null}
        </Card>
      ) : null}
      <ErrorNote error={start.error ?? snap.error} />
      <Field label="Snapshots">
        <Table>
          <TableHeader>
            <TableRow>
              <TableHead>Snapshot</TableHead>
              <TableHead>Pack</TableHead>
              <TableHead>Created</TableHead>
              <TableHead />
            </TableRow>
          </TableHeader>
          <TableBody>
            {(snapshots.data ?? []).map((s) => (
              <TableRow key={s.id}>
                <TableCell className="font-mono text-xs">
                  {s.id}
                  {!s.complete ? <Badge variant="warning" className="ml-1">incomplete</Badge> : null}
                  {s.has_export ? <Badge variant="info" className="ml-1">export</Badge> : null}
                </TableCell>
                <TableCell>
                  {s.pack_name ?? "?"} {s.pack_version ?? ""}
                </TableCell>
                <TableCell>{ago(s.created_at)}</TableCell>
                <TableCell className="space-x-1 text-right">
                  {a?.id === s.id ? (
                    <Badge variant="success">active</Badge>
                  ) : (
                    <>
                      <Button size="sm" variant="outline" disabled={!s.complete} onClick={() => snap.mutate({ id: s.id, what: "activate" })}>
                        Activate
                      </Button>
                      <Button size="icon-sm" variant="ghost" onClick={() => snap.mutate({ id: s.id, what: "delete" })} aria-label="delete snapshot">
                        <Trash2Icon />
                      </Button>
                    </>
                  )}
                </TableCell>
              </TableRow>
            ))}
          </TableBody>
        </Table>
      </Field>
      {report.data?.length ? (
        <Field label={`Import report (${Object.entries(levels).map(([k, v]) => `${v} ${k}`).join(", ")})`}>
          <div className="max-h-72 space-y-0.5 overflow-auto rounded-md border p-2 text-xs">
            {report.data.map((r, i) => (
              <div key={i} className={r.level === "error" ? "text-destructive" : r.level === "warning" ? "text-warning" : ""}>
                <span className="font-mono">{r.kind}</span> {r.message}
                {r.count && r.count > 1 ? ` (×${r.count})` : ""}
                {r.path ? <span className="text-muted-foreground"> {r.path}</span> : null}
              </div>
            ))}
          </div>
        </Field>
      ) : null}
    </Section>
  );
}

function Plugins() {
  const plugins = useQuery({ queryKey: ["plugins"], queryFn: () => api.get<PluginStatus[]>("plugins") });
  return (
    <Section title="Plugins">
      <Table>
        <TableHeader>
          <TableRow>
            <TableHead>Plugin</TableHead>
            <TableHead>State</TableHead>
            <TableHead>Needs mods</TableHead>
            <TableHead>Registers</TableHead>
          </TableRow>
        </TableHeader>
        <TableBody>
          {(plugins.data ?? []).map((p) => (
            <TableRow key={p.id}>
              <TableCell>
                <div className="font-medium">
                  {p.name} <span className="text-xs text-muted-foreground">{p.version}</span>
                </div>
                <div className="font-mono text-xs text-muted-foreground">
                  {p.id}
                  {p.builtin ? " (built in)" : ""}
                </div>
              </TableCell>
              <TableCell>
                <Badge variant={p.active ? "success" : "secondary"}>{p.active ? "active" : "inactive"}</Badge>
                {p.reason ? <div className="text-xs text-muted-foreground">{p.reason}</div> : null}
              </TableCell>
              <TableCell className="text-xs">{(p.requires_mods ?? []).join(", ") || "-"}</TableCell>
              <TableCell className="text-xs">
                {Object.entries(p.registrations ?? {})
                  .filter(([, n]) => n)
                  .map(([k, n]) => `${n} ${k}`)
                  .join(", ") || "-"}
              </TableCell>
            </TableRow>
          ))}
        </TableBody>
      </Table>
      {plugins.data && !plugins.data.length ? <Empty>No plugins.</Empty> : null}
    </Section>
  );
}

export function SettingsScreen() {
  const settings = useSettings();
  const health = useQuery({ queryKey: ["health"], queryFn: () => api.get<Health>("health") });
  const h = health.data;
  return (
    <Screen title="Settings" className="space-y-8 p-4">
      <Section title="Server">
        {h ? (
          <KeyValue
            rows={[
              ["Version", h.version],
              ["Up for", duration(h.uptime_ms)],
              ["Turtles online", String(h.turtles_online)],
              ["Public URL", settings.data?.public_url ?? "?"],
              ["Active plugins", h.plugins_active.join(", ") || "none"],
            ]}
          />
        ) : (
          <ErrorNote error={health.error} />
        )}
        <p className="text-xs text-muted-foreground">
          Everything else (ports, folders, logging) is in <code>taas.toml</code>; restart after changing it. Category profiles are on the{" "}
          <Link className="text-primary underline" to="/registry">
            Registry
          </Link>{" "}
          screen.
        </p>
      </Section>
      {settings.data ? <RuntimeSettings s={settings.data} /> : <ErrorNote error={settings.error} />}
      {settings.data ? <Firmware publicUrl={settings.data.public_url} /> : null}
      <Content />
      <Plugins />
    </Screen>
  );
}
