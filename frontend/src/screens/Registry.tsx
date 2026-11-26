import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { RefreshCwIcon } from "lucide-react";
import { useMemo, useState } from "react";
import { api } from "@/api/client";
import type { ProfileInfo, RegistryEntry } from "@/api/types";
import { ItemIcon } from "@/components/ItemIcon";
import { Empty, ErrorNote, NativeSelect, Screen, Section } from "@/components/layout";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { Tabs, TabsContent, TabsList, TabsTrigger } from "@/components/ui/primitives";
import { Table, TableBody, TableCell, TableHead, TableHeader, TableRow } from "@/components/ui/table";
import { useRegistry } from "@/hooks/queries";
import { ago } from "@/lib/utils";

/** Categories the profiles and the planner know; operators can pick any of them (or type another). */
const KNOWN_CATEGORIES = ["unknown", "junk", "valuable", "protected", "dangerous", "container", "falling", "fluid", "machine"];
const MAX_ROWS = 500;

interface RegistryDiff {
  snapshot_id: string | null;
  declared: Record<string, number>;
  observed: Record<string, number>;
  unknown_to_content: Record<string, string[]>;
  unknown_mods: string[];
  unseen_mods: string[];
}

function EntryTable({ entries, kind }: { entries: RegistryEntry[]; kind: "block" | "item" }) {
  const qc = useQueryClient();
  const [text, setText] = useState("");
  const [cat, setCat] = useState("");
  const set = useMutation({
    mutationFn: ({ name, category }: { name: string; category: string | null }) => api.patch<RegistryEntry>(`registry/${kind}/${name}`, { category }),
    onSuccess: () => void qc.invalidateQueries({ queryKey: ["registry"] }),
  });
  const categories = useMemo(() => [...new Set([...KNOWN_CATEGORIES, ...entries.map((e) => e.category ?? "unknown")])].sort(), [entries]);
  const rows = entries.filter((e) => (!text || e.name.includes(text) || (e.display_name ?? "").toLowerCase().includes(text.toLowerCase())) && (!cat || e.category === cat));
  return (
    <div className="space-y-2">
      <div className="flex gap-2">
        <Input className="w-64" placeholder="filter" value={text} onChange={(e) => setText(e.target.value)} />
        <NativeSelect value={cat} onChange={(e) => setCat(e.target.value)}>
          <option value="">all categories</option>
          {categories.map((c) => (
            <option key={c}>{c}</option>
          ))}
        </NativeSelect>
        <span className="self-center text-xs text-muted-foreground">
          {rows.length} of {entries.length}
        </span>
      </div>
      <ErrorNote error={set.error} />
      <Table>
        <TableHeader>
          <TableRow>
            <TableHead>{kind === "block" ? "Block" : "Item"}</TableHead>
            <TableHead>Category</TableHead>
            <TableHead>Why</TableHead>
            <TableHead>{kind === "block" ? "Placed by" : "Places"}</TableHead>
            <TableHead>Last seen</TableHead>
          </TableRow>
        </TableHeader>
        <TableBody>
          {rows.slice(0, MAX_ROWS).map((e) => (
            <TableRow key={e.name}>
              <TableCell>
                <div className="flex items-center gap-2">
                  <ItemIcon item={e.name} size={20} />
                  <div>
                    <div className="font-mono text-xs">{e.name}</div>
                    {e.display_name ? <div className="text-xs text-muted-foreground">{e.display_name}</div> : null}
                  </div>
                </div>
              </TableCell>
              <TableCell>
                <select
                  className="rounded border bg-background px-1 text-xs"
                  value={e.category ?? "unknown"}
                  onChange={(ev) => set.mutate({ name: e.name, category: ev.target.value })}
                  data-category={e.name}
                >
                  {categories.map((c) => (
                    <option key={c}>{c}</option>
                  ))}
                </select>
              </TableCell>
              <TableCell className="text-xs text-muted-foreground">
                {e.category_reason}
                {e.category_reason === "operator override" ? (
                  <Button variant="link" size="sm" className="h-auto px-1 text-xs" onClick={() => set.mutate({ name: e.name, category: null })}>
                    reset
                  </Button>
                ) : null}
              </TableCell>
              <TableCell className="font-mono text-xs">{(kind === "block" ? e.placed_by : e.places_as) ?? "-"}</TableCell>
              <TableCell className="text-xs">{ago(e.last_seen)}</TableCell>
            </TableRow>
          ))}
        </TableBody>
      </Table>
      {rows.length > MAX_ROWS ? <p className="text-xs text-muted-foreground">Showing the first {MAX_ROWS}; filter to see others.</p> : null}
    </div>
  );
}

function Profiles() {
  const qc = useQueryClient();
  const profiles = useQuery({ queryKey: ["registry", "profiles"], queryFn: () => api.get<ProfileInfo[]>("profiles") });
  const act = useMutation({
    mutationFn: (body: { name: string } | null) => (body ? api.post<ProfileInfo[]>("profiles/active", body) : api.post<ProfileInfo[]>("profiles/reload")),
    onSuccess: () => void qc.invalidateQueries({ queryKey: ["registry"] }),
  });
  return (
    <Section
      title="Profiles"
      actions={
        <Button size="sm" variant="outline" onClick={() => act.mutate(null)} disabled={act.isPending}>
          <RefreshCwIcon /> Reload from disk
        </Button>
      }
    >
      <p className="text-xs text-muted-foreground">
        Profiles are TOML files of category rules (by name, tag, pattern or mod). Category changes made here are saved next to the active profile as{" "}
        <code>&lt;name&gt;.overrides.toml</code>.
      </p>
      <ErrorNote error={act.error} />
      <Table>
        <TableHeader>
          <TableRow>
            <TableHead>Profile</TableHead>
            <TableHead>Extends</TableHead>
            <TableHead>Rules</TableHead>
            <TableHead>File</TableHead>
            <TableHead />
          </TableRow>
        </TableHeader>
        <TableBody>
          {(profiles.data ?? []).map((p) => (
            <TableRow key={p.name}>
              <TableCell>
                <div className="font-medium">{p.name}</div>
                <div className="text-xs text-muted-foreground">{p.description}</div>
              </TableCell>
              <TableCell>{p.extends ?? "-"}</TableCell>
              <TableCell>{p.rules}</TableCell>
              <TableCell className="max-w-72 truncate font-mono text-xs">{p.path ?? "built in"}</TableCell>
              <TableCell>
                {p.active ? (
                  <Badge variant="success">active</Badge>
                ) : (
                  <Button size="sm" variant="outline" onClick={() => act.mutate({ name: p.name })}>
                    Activate
                  </Button>
                )}
              </TableCell>
            </TableRow>
          ))}
        </TableBody>
      </Table>
    </Section>
  );
}

function Diff() {
  const diff = useQuery({ queryKey: ["registry", "diff"], queryFn: () => api.get<RegistryDiff>("registry/diff") });
  const d = diff.data;
  if (!d) return <ErrorNote error={diff.error} />;
  if (!d.snapshot_id) return <Empty>No content snapshot to compare with.</Empty>;
  return (
    <div className="space-y-4">
      <div className="flex gap-4 text-sm">
        <span>
          content declares {d.declared.block ?? 0} blocks and {d.declared.item ?? 0} items
        </span>
        <span>
          turtles saw {d.observed.block ?? 0} blocks and {d.observed.item ?? 0} items
        </span>
      </div>
      {(["block", "item"] as const).map((k) => (
        <Section key={k} title={`Seen ${k}s the content doesn't know (${d.unknown_to_content[k]?.length ?? 0})`}>
          <div className="flex flex-wrap gap-1">
            {(d.unknown_to_content[k] ?? []).map((n) => (
              <Badge key={n} variant="warning" className="font-mono">
                {n}
              </Badge>
            ))}
          </div>
        </Section>
      ))}
      <Section title="Mods in the game but not in the snapshot">
        <p className="text-sm">{d.unknown_mods.join(", ") || "none"}</p>
        {d.unknown_mods.length ? <p className="text-xs text-muted-foreground">Re-import the client folder after adding mods (Settings).</p> : null}
      </Section>
      <Section title="Mods nothing has been seen from yet">
        <p className="text-sm text-muted-foreground">{d.unseen_mods.join(", ") || "none"}</p>
      </Section>
    </div>
  );
}

export function RegistryScreen() {
  const blocks = useRegistry("block");
  const items = useRegistry("item");
  const unknown = useMemo(() => [...(blocks.data ?? []), ...(items.data ?? [])].filter((e) => (e.category ?? "unknown") === "unknown"), [blocks.data, items.data]);
  return (
    <Screen title="Registry" className="p-4">
      <Tabs defaultValue="blocks">
        <TabsList>
          <TabsTrigger value="blocks">Blocks ({blocks.data?.length ?? 0})</TabsTrigger>
          <TabsTrigger value="items">Items ({items.data?.length ?? 0})</TabsTrigger>
          <TabsTrigger value="unknown">Unknown ({unknown.length})</TabsTrigger>
          <TabsTrigger value="profiles">Profiles</TabsTrigger>
          <TabsTrigger value="diff">Content vs game</TabsTrigger>
        </TabsList>
        <TabsContent value="blocks" className="pt-3">
          <EntryTable entries={blocks.data ?? []} kind="block" />
        </TabsContent>
        <TabsContent value="items" className="pt-3">
          <EntryTable entries={items.data ?? []} kind="item" />
        </TabsContent>
        <TabsContent value="unknown" className="space-y-2 pt-3">
          <p className="text-xs text-muted-foreground">Seen blocks and items that no profile rule puts in a category.</p>
          <EntryTable entries={unknown.filter((e) => e.kind === "block")} kind="block" />
          <EntryTable entries={unknown.filter((e) => e.kind === "item")} kind="item" />
        </TabsContent>
        <TabsContent value="profiles" className="pt-3">
          <Profiles />
        </TabsContent>
        <TabsContent value="diff" className="pt-3">
          <Diff />
        </TabsContent>
      </Tabs>
    </Screen>
  );
}
