import { describe, expect, it } from "vitest";
import { globMatch, type SocketLike, WsClient } from "./ws";

class FakeSocket implements SocketLike {
  readyState = 0;
  sent: Record<string, unknown>[] = [];
  onopen: ((ev: unknown) => void) | null = null;
  onclose: ((ev: { code: number }) => void) | null = null;
  onmessage: ((ev: { data: unknown }) => void) | null = null;
  onerror: ((ev: unknown) => void) | null = null;
  closed = false;
  send(data: string) {
    this.sent.push(JSON.parse(data));
  }
  close() {
    this.closed = true;
    this.readyState = 3;
    this.onclose?.({ code: 1006 });
  }
  open() {
    this.readyState = 1;
    this.onopen?.({});
  }
  receive(msg: object) {
    this.onmessage?.({ data: JSON.stringify(msg) });
  }
}

function rig() {
  const sockets: FakeSocket[] = [];
  const timers: { fn: () => void; ms: number }[] = [];
  const client = new WsClient({
    url: "ws://test/ws",
    socket: () => {
      const s = new FakeSocket();
      sockets.push(s);
      return s;
    },
    schedule: (fn, ms) => {
      timers.push({ fn, ms });
      return timers.length;
    },
    cancel: () => undefined,
  });
  return { client, sockets, timers };
}

describe("globMatch", () => {
  it("matches exact topics, prefixes and everything", () => {
    expect(globMatch("turtle.*", "turtle.pose")).toBe(true);
    expect(globMatch("turtle.*", "task.updated")).toBe(false);
    expect(globMatch("*", "log")).toBe(true);
    expect(globMatch("task.updated", "task.updated")).toBe(true);
    expect(globMatch("task.updated", "task.updatedx")).toBe(false);
    expect(globMatch("sim.?un", "sim.run")).toBe(true);
  });
});

describe("WsClient", () => {
  it("sends subscriptions once open, refcounted", () => {
    const { client, sockets } = rig();
    const offA = client.subscribe("turtle.*", () => undefined);
    client.connect();
    const s = sockets[0] as FakeSocket;
    s.open();
    expect(s.sent).toEqual([{ op: "subscribe", topics: ["turtle.*"] }]);
    const offB = client.subscribe("turtle.*", () => undefined);
    expect(s.sent).toHaveLength(1); // already subscribed
    expect(client.subscriptions()).toEqual({ "turtle.*": 2 });
    offA();
    expect(s.sent).toHaveLength(1);
    offB();
    expect(s.sent.at(-1)).toEqual({ op: "unsubscribe", topics: ["turtle.*"] });
    offB(); // idempotent
    expect(client.subscriptions()).toEqual({});
  });

  it("dispatches events by pattern and passes sections and deltas", () => {
    const { client, sockets } = rig();
    const got: string[] = [];
    client.subscribe("task.*", (e) => got.push(`task:${e.topic}`));
    client.subscribe("log", (e) => got.push(`log:${e.topic}`));
    const sections: number[] = [];
    const deltas: number[] = [];
    client.onSections((_d, s) => sections.push(s.length));
    client.onDelta((_d, c) => deltas.push(c.length));
    client.connect();
    const s = sockets[0] as FakeSocket;
    s.open();
    s.receive({ type: "hello", topics: ["log", "task.updated"] });
    s.receive({ type: "event", topic: "task.updated", t: 1, payload: {} });
    s.receive({ type: "event", topic: "log", t: 2, payload: {} });
    s.receive({ type: "event", topic: "turtle.pose", t: 3, payload: {} });
    s.receive({ type: "sections", dim: "minecraft:overworld", sections: [{}, {}] });
    s.receive({ type: "delta", dim: "minecraft:overworld", cells: [{}] });
    s.onmessage?.({ data: "not json" });
    expect(got).toEqual(["task:task.updated", "log:log"]);
    expect(sections).toEqual([2]);
    expect(deltas).toEqual([1]);
    expect(client.topics).toEqual(["log", "task.updated"]);
  });

  it("reconnects with backoff and re-sends topics and the region", () => {
    const { client, sockets, timers } = rig();
    const statuses: string[] = [];
    client.onStatus((st) => statuses.push(st));
    client.subscribe("log", () => undefined);
    client.connect();
    (sockets[0] as FakeSocket).open();
    client.setRegion({ dim: "taas:sim_1", x1: 0, y1: 0, z1: 0, x2: 15, y2: 15, z2: 15 });
    expect((sockets[0] as FakeSocket).sent.at(-1)).toMatchObject({ op: "region", dim: "taas:sim_1", x2: 15 });

    for (let i = 0; i < 7; i++) {
      (sockets.at(-1) as FakeSocket).close();
      const t = timers.at(-1);
      t?.fn();
    }
    expect(timers.map((t) => t.ms)).toEqual([1000, 2000, 4000, 8000, 16000, 30000, 30000]);
    const last = sockets.at(-1) as FakeSocket;
    last.open();
    expect(last.sent).toEqual([
      { op: "subscribe", topics: ["log"] },
      { op: "region", dim: "taas:sim_1", x1: 0, y1: 0, z1: 0, x2: 15, y2: 15, z2: 15 },
    ]);
    // An open connection resets the backoff.
    last.close();
    expect(timers.at(-1)?.ms).toBe(1000);
    expect(statuses).toContain("open");
    expect(statuses.at(-1)).toBe("closed");
  });

  it("stops reconnecting after close()", () => {
    const { client, sockets, timers } = rig();
    client.connect();
    (sockets[0] as FakeSocket).open();
    client.close();
    expect(timers).toHaveLength(0);
    expect((sockets[0] as FakeSocket).closed).toBe(true);
    client.setRegion(null); // no socket: dropped quietly
  });
});
