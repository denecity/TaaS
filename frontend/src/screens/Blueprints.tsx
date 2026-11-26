import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { Trash2Icon, UploadIcon } from "lucide-react";
import { useEffect, useState } from "react";
import { Link, useSearchParams } from "react-router";
import { api } from "@/api/client";
import type { BlueprintMeta, Preview } from "@/api/types";
import { ItemIcon } from "@/components/ItemIcon";
import { Empty, ErrorNote, Field, KeyValue, Screen, Section } from "@/components/layout";
import { StatusBadge } from "@/components/status";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { ScrollArea } from "@/components/ui/primitives";
import { Table, TableBody, TableCell, TableHead, TableHeader, TableRow } from "@/components/ui/table";
import { useBlueprints } from "@/hooks/queries";
import { ago, cn } from "@/lib/utils";

function Details({ bp }: { bp: BlueprintMeta }) {
  const qc = useQueryClient();
  // Placeability and BOM don't depend on where it goes, apart from conflicts: check it at the origin.
  const preview = useQuery({
    queryKey: ["blueprints", bp.id, "preview", bp.mapping],
    queryFn: () => api.post<Preview>(`blueprints/${bp.id}/preview`, { x: 0, y: 64, z: 0 }),
    retry: false,
  });
  const [mapping, setMapping] = useState<Record<string, string>>(bp.mapping ?? {});
  useEffect(() => setMapping(bp.mapping ?? {}), [bp.mapping]);
  const saveMapping = useMutation({
    mutationFn: () => api.put<BlueprintMeta>(`blueprints/${bp.id}/mapping`, { mapping: Object.fromEntries(Object.entries(mapping).filter(([, v]) => v.trim())) }),
    onSuccess: () => void qc.invalidateQueries({ queryKey: ["blueprints"] }),
  });
  const remove = useMutation({
    mutationFn: () => api.del(`blueprints/${bp.id}`),
    onSuccess: () => void qc.invalidateQueries({ queryKey: ["blueprints"] }),
  });
  const p = preview.data;
  const unknown = p?.unknown_blocks ?? [];
  const counts = p?.palette.reduce<Record<string, number>>((acc, r) => ({ ...acc, [r.placeability]: (acc[r.placeability] ?? 0) + r.count }), {}) ?? {};
  return (
    <div className="space-y-5 p-4" data-blueprint={bp.id}>
      <div className="flex items-center gap-2">
        <h2 className="text-lg font-semibold">{bp.name}</h2>
        <Badge variant="outline">{bp.format}</Badge>
        <div className="ml-auto flex gap-1.5">
          <Button size="sm" asChild>
            <Link to={`/world?bp=${bp.id}`}>Place in World</Link>
          </Button>
          <Button size="sm" variant="outline" onClick={() => remove.mutate()}>
            <Trash2Icon /> Delete
          </Button>
        </div>
      </div>
      <KeyValue
        rows={[
          ["Size", `${bp.size.x} × ${bp.size.y} × ${bp.size.z}`],
          ["Solid blocks", String(bp.solid ?? 0)],
          ["Palette", `${bp.palette.length} states`],
          ["Block entities", String(bp.block_entities?.length ?? 0)],
          ["Regions", (bp.regions ?? []).join(", ") || "-"],
          ["Added", ago(bp.created_at)],
        ]}
      />
      <ErrorNote error={preview.error ?? remove.error} />
      {p ? (
        <>
          <Section title="Bill of materials">
            <div className="flex flex-wrap gap-1.5">
              {Object.entries(p.bom)
                .sort((a, b) => b[1] - a[1])
                .map(([item, n]) => (
                  <ItemIcon key={item} item={item} count={n} size={32} />
                ))}
            </div>
          </Section>
          <Section title="Placeability">
            <div className="flex flex-wrap gap-2 text-sm">
              {Object.entries(counts).map(([k, v]) => (
                <span key={k} className="inline-flex items-center gap-1">
                  <StatusBadge status={k} /> {v} cells
                </span>
              ))}
            </div>
            <Table>
              <TableHeader>
                <TableRow>
                  <TableHead>Block</TableHead>
                  <TableHead>Item</TableHead>
                  <TableHead>Cells</TableHead>
                  <TableHead>Placeability</TableHead>
                </TableRow>
              </TableHeader>
              <TableBody>
                {p.palette.map((r) => (
                  <TableRow key={r.index}>
                    <TableCell className="max-w-72 truncate font-mono text-xs" title={r.block}>
                      {r.block}
                      {!r.known ? <Badge variant="warning" className="ml-1">unknown</Badge> : null}
                    </TableCell>
                    <TableCell>{r.item ? <ItemIcon item={r.item} size={20} /> : "-"}</TableCell>
                    <TableCell>{r.count}</TableCell>
                    <TableCell>
                      <StatusBadge status={r.placeability} />
                      {r.reason ? <span className="ml-1 text-xs text-muted-foreground">{r.reason}</span> : null}
                    </TableCell>
                  </TableRow>
                ))}
              </TableBody>
            </Table>
          </Section>
          <Section
            title={`Unknown blocks (${unknown.length})`}
            actions={
              <Button size="sm" disabled={saveMapping.isPending} onClick={() => saveMapping.mutate()}>
                Save mapping
              </Button>
            }
          >
            <p className="text-xs text-muted-foreground">Blocks this pack doesn't know. Map each to a block it knows, or leave it empty to skip those cells.</p>
            <div className="grid gap-1.5">
              {[...new Set([...unknown, ...Object.keys(mapping)])].map((name) => (
                <div key={name} className="grid grid-cols-2 items-center gap-2">
                  <span className="truncate font-mono text-xs">{name}</span>
                  <Input
                    className="h-8 font-mono text-xs"
                    placeholder="minecraft:stone"
                    value={mapping[name] ?? ""}
                    onChange={(e) => setMapping({ ...mapping, [name]: e.target.value })}
                  />
                </div>
              ))}
            </div>
            <ErrorNote error={saveMapping.error} />
          </Section>
        </>
      ) : null}
    </div>
  );
}

export function BlueprintsScreen() {
  const qc = useQueryClient();
  const [params, setParams] = useSearchParams();
  const list = useBlueprints();
  const [file, setFile] = useState<File | null>(null);
  const [name, setName] = useState("");
  const upload = useMutation({
    mutationFn: () => {
      const form = new FormData();
      if (file) form.append("file", file);
      if (name) form.append("name", name);
      return api.upload<BlueprintMeta>("blueprints", form);
    },
    onSuccess: (bp) => {
      setFile(null);
      setName("");
      void qc.invalidateQueries({ queryKey: ["blueprints"] });
      setParams({ bp: bp.id });
    },
  });
  const selected = params.get("bp");
  const bp = list.data?.find((b) => b.id === selected);
  return (
    <Screen title="Blueprints" className="flex overflow-hidden">
      <aside className="flex w-80 shrink-0 flex-col border-r">
        <div className="space-y-2 border-b p-3">
          <Field label="Upload .schem, .nbt or .litematic">
            <Input type="file" accept=".schem,.schematic,.nbt,.litematic" onChange={(e) => setFile(e.target.files?.[0] ?? null)} />
          </Field>
          <Input placeholder="name (optional)" value={name} onChange={(e) => setName(e.target.value)} />
          <Button size="sm" disabled={!file || upload.isPending} onClick={() => upload.mutate()}>
            <UploadIcon /> Upload
          </Button>
          <ErrorNote error={upload.error} />
        </div>
        <ScrollArea className="min-h-0 flex-1">
          <div className="grid gap-1 p-2">
            {(list.data ?? []).map((b) => (
              <button
                key={b.id}
                type="button"
                onClick={() => setParams({ bp: b.id })}
                className={cn("rounded-md border p-2 text-left hover:bg-accent/40", b.id === selected && "border-primary bg-accent/40")}
              >
                <div className="truncate text-sm font-medium">{b.name}</div>
                <div className="text-xs text-muted-foreground">
                  {b.size.x}×{b.size.y}×{b.size.z} · {b.solid ?? 0} blocks · {b.format}
                </div>
              </button>
            ))}
            {list.data && !list.data.length ? <Empty>No blueprints yet.</Empty> : null}
          </div>
        </ScrollArea>
      </aside>
      <div className="min-w-0 flex-1 overflow-auto">{bp ? <Details key={bp.id} bp={bp} /> : <Empty>Pick or upload a blueprint.</Empty>}</div>
    </Screen>
  );
}
