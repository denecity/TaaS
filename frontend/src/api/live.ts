/**
 * Wires the websocket to the stores and the query cache (IMPLEMENTATION_PLAN 7.3): REST for the initial load,
 * events for updates. Topics without a store invalidate the queries that show them. After a reconnect everything is
 * reloaded, since events may have been missed.
 */
import { type QueryClient, useQueryClient } from "@tanstack/react-query";
import { useEffect, useState } from "react";
import { clearDescriptorCache } from "@/hooks/queries";
import { resetIconCache } from "@/lib/iconRender";
import { useContent } from "@/stores/contentStore";
import { useFleet } from "@/stores/fleetStore";
import { useLogs } from "@/stores/logStore";
import { useTasks } from "@/stores/taskStore";
import { useWorld } from "@/stores/worldStore";
import { api } from "./client";
import type { ContentStatus, Swarm, Topic, TurtleRecord } from "./types";
import { type WsClient, type WsStatus, ws as defaultWs } from "./ws";

/** Topic → query keys to invalidate when it fires. */
export const INVALIDATES: Partial<Record<Topic, readonly (readonly string[])[]>> = {
  "machine.updated": [["machines"]],
  "blueprint.updated": [["blueprints"]],
  "registry.updated": [["registry"]],
  "settings.updated": [["settings"], ["llm", "status"]],
  "sim.run": [["sim", "runs"]],
  "sim.live": [["sim", "live"], ["world", "dims"]],
  "llm.proposal": [["llm", "proposals"]],
  "progression.status_changed": [["progression", "status"]],
  "stock.changed": [["stock"]],
  "container.updated": [["containers"], ["stock"]],
  "content.snapshot_changed": [["content"], ["items"], ["progression"], ["atlas"], ["machine-types"]],
  "goal.updated": [["goals"]],
  "swarm.updated": [["swarms"]],
};

export async function loadFleet(): Promise<void> {
  const [turtles, swarms] = await Promise.all([api.get<TurtleRecord[]>("turtles"), api.get<Swarm[]>("swarms")]);
  useFleet.getState().setTurtles(turtles);
  useFleet.getState().setSwarms(swarms);
}

export async function loadContent(): Promise<void> {
  useContent.getState().setStatus(await api.get<ContentStatus>("content"));
}

export function wire(client: WsClient, qc: QueryClient): () => void {
  const fleet = useFleet.getState();
  const tasks = useTasks.getState();
  const logs = useLogs.getState();
  const offs: (() => void)[] = [
    client.subscribe("turtle.updated", (e) => fleet.upsertTurtle(e.payload)),
    client.subscribe("turtle.pose", (e) => fleet.setPose(e.payload.turtle_id, e.payload.pose ?? null)),
    client.subscribe("turtle.health", (e) => fleet.setHealth(e.payload.turtle_id, e.payload.health)),
    client.subscribe("turtle.removed", (e) => fleet.removeTurtle(e.payload.turtle_id)),
    client.subscribe("turtle.disconnected", (e) => fleet.setOnline(e.payload.turtle_id, false)),
    client.subscribe("turtle.command", (e) => logs.pushCommand(e.payload)),
    client.subscribe("swarm.updated", (e) => {
      if (e.payload.deleted || !e.payload.swarm) fleet.removeSwarm(e.payload.swarm_id);
      else fleet.upsertSwarm(e.payload.swarm);
    }),
    client.subscribe("goal.updated", (e) => {
      if (e.payload.deleted) tasks.removeGoal(e.payload.goal.id);
      else tasks.upsertGoal(e.payload.goal);
    }),
    client.subscribe("task.updated", (e) => tasks.applyTask(e.payload)),
    client.subscribe("task.progress", (e) => tasks.setProgress(e.payload)),
    client.subscribe("graph.updated", (e) => tasks.applyGraph(e.payload)),
    client.subscribe("log", (e) => logs.push(e.payload)),
    client.subscribe("content.import_progress", (e) => {
      useContent.getState().setProgress(e.payload);
      if (e.payload.finished) void loadContent();
    }),
    client.subscribe("content.snapshot_changed", () => {
      // textures and models belong to the snapshot: drop what was rendered from the old one
      clearDescriptorCache();
      resetIconCache();
      void loadContent();
    }),
  ];
  for (const [topic, keys] of Object.entries(INVALIDATES)) {
    offs.push(
      client.subscribe(topic, () => {
        for (const k of keys ?? []) void qc.invalidateQueries({ queryKey: [...k] });
      }),
    );
  }
  offs.push(client.onSections((dim, sections) => useWorld.getState().setSections(dim, sections)));
  offs.push(client.onDelta((dim, cells) => useWorld.getState().applyDelta(dim, cells)));
  let seenOpen = false;
  offs.push(
    client.onStatus((s) => {
      if (s !== "open") return;
      if (seenOpen) {
        void loadFleet();
        void loadContent();
        void qc.invalidateQueries();
      }
      seenOpen = true;
    }),
  );
  return () => {
    for (const off of offs) off();
  };
}

/** Mount once at the root: connects, loads the fleet and content status, and keeps them live. */
export function useLive(client: WsClient = defaultWs): WsStatus {
  const qc = useQueryClient();
  const [status, setStatus] = useState<WsStatus>(client.status);
  useEffect(() => {
    const off = wire(client, qc);
    const offStatus = client.onStatus(setStatus);
    client.connect();
    void loadFleet().catch(() => undefined);
    void loadContent().catch(() => undefined);
    return () => {
      off();
      offStatus();
      client.close();
    };
  }, [client, qc]);
  return status;
}
