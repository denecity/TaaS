/**
 * The one UI websocket (`WS /ws`, see `taas/api/ws_hub.py`): topic subscriptions by glob pattern, one world region,
 * reconnect with backoff (1 s doubling to 30 s). Subscriptions are refcounted and re-sent after every reconnect.
 */
import type { DeltaCell, SectionData, Topic, TopicPayloads } from "./types";

export interface EventMessage<T extends Topic = Topic> {
  topic: T;
  t: number;
  payload: TopicPayloads[T];
}

export interface Region {
  dim: string;
  x1: number;
  y1: number;
  z1: number;
  x2: number;
  y2: number;
  z2: number;
}

export type WsStatus = "connecting" | "open" | "closed";

export interface SocketLike {
  readyState: number;
  onopen: ((ev: unknown) => void) | null;
  onclose: ((ev: { code: number }) => void) | null;
  onmessage: ((ev: { data: unknown }) => void) | null;
  onerror: ((ev: unknown) => void) | null;
  send(data: string): void;
  close(code?: number): void;
}

export interface WsOptions {
  url?: string;
  socket?: (url: string) => SocketLike;
  schedule?: (fn: () => void, ms: number) => unknown;
  cancel?: (handle: unknown) => void;
  minDelayMs?: number;
  maxDelayMs?: number;
}

type Handler = (e: EventMessage) => void;
const OPEN = 1;

/** `turtle.*` matches `turtle.pose`; `*` matches everything; `?` one character. */
export function globMatch(pattern: string, topic: string): boolean {
  if (pattern === topic || pattern === "*") return true;
  if (!pattern.includes("*") && !pattern.includes("?")) return false;
  const re = new RegExp(`^${pattern.replace(/[.+^${}()|[\]\\]/g, "\\$&").replace(/\*/g, ".*").replace(/\?/g, ".")}$`);
  return re.test(topic);
}

function defaultUrl(): string {
  const loc = globalThis.location;
  const proto = loc?.protocol === "https:" ? "wss:" : "ws:";
  return `${proto}//${loc?.host ?? "localhost"}/ws`;
}

export class WsClient {
  private readonly opts: Required<Omit<WsOptions, "url">> & { url: string };
  private sock: SocketLike | null = null;
  private readonly patterns = new Map<string, number>();
  private readonly handlers = new Set<{ pattern: string; fn: Handler }>();
  private region: Region | null = null;
  private readonly sectionHandlers = new Set<(dim: string, sections: SectionData[]) => void>();
  private readonly deltaHandlers = new Set<(dim: string, cells: DeltaCell[]) => void>();
  private readonly statusHandlers = new Set<(s: WsStatus) => void>();
  private timer: unknown = null;
  private delay: number;
  private stopped = true;
  status: WsStatus = "closed";
  topics: string[] = [];

  constructor(opts: WsOptions = {}) {
    this.opts = {
      url: opts.url ?? defaultUrl(),
      socket: opts.socket ?? ((u) => new WebSocket(u) as unknown as SocketLike),
      schedule: opts.schedule ?? ((fn, ms) => setTimeout(fn, ms)),
      cancel: opts.cancel ?? ((h) => clearTimeout(h as ReturnType<typeof setTimeout>)),
      minDelayMs: opts.minDelayMs ?? 1000,
      maxDelayMs: opts.maxDelayMs ?? 30_000,
    };
    this.delay = this.opts.minDelayMs;
  }

  connect(): void {
    this.stopped = false;
    if (this.sock) return;
    this.setStatus("connecting");
    const s = this.opts.socket(this.opts.url);
    this.sock = s;
    s.onopen = () => {
      this.delay = this.opts.minDelayMs;
      this.setStatus("open");
      const topics = [...this.patterns.keys()];
      if (topics.length) this.send({ op: "subscribe", topics });
      if (this.region) this.send({ op: "region", ...this.region });
    };
    s.onmessage = (ev) => this.receive(ev.data);
    s.onclose = () => {
      this.sock = null;
      this.setStatus("closed");
      if (!this.stopped) this.retry();
    };
    s.onerror = () => s.close();
  }

  close(): void {
    this.stopped = true;
    if (this.timer !== null) this.opts.cancel(this.timer);
    this.timer = null;
    this.sock?.close(1000);
    this.sock = null;
    this.setStatus("closed");
  }

  /** Calls `fn` for events whose topic matches `pattern`; returns the unsubscribe function. */
  subscribe<T extends Topic>(pattern: T | string, fn: (e: EventMessage<T>) => void): () => void {
    const entry = { pattern, fn: fn as Handler };
    this.handlers.add(entry);
    const n = this.patterns.get(pattern) ?? 0;
    this.patterns.set(pattern, n + 1);
    if (n === 0) this.send({ op: "subscribe", topics: [pattern] });
    let done = false;
    return () => {
      if (done) return;
      done = true;
      this.handlers.delete(entry);
      const left = (this.patterns.get(pattern) ?? 1) - 1;
      if (left <= 0) {
        this.patterns.delete(pattern);
        this.send({ op: "unsubscribe", topics: [pattern] });
      } else {
        this.patterns.set(pattern, left);
      }
    };
  }

  /** Replaces the world region (null drops it). The server answers with `sections`, then sends deltas. */
  setRegion(region: Region | null): void {
    this.region = region;
    this.send(region ? { op: "region", ...region } : { op: "region" });
  }

  onSections(fn: (dim: string, sections: SectionData[]) => void): () => void {
    this.sectionHandlers.add(fn);
    return () => this.sectionHandlers.delete(fn);
  }

  onDelta(fn: (dim: string, cells: DeltaCell[]) => void): () => void {
    this.deltaHandlers.add(fn);
    return () => this.deltaHandlers.delete(fn);
  }

  onStatus(fn: (s: WsStatus) => void): () => void {
    this.statusHandlers.add(fn);
    return () => this.statusHandlers.delete(fn);
  }

  /** Subscribed patterns with their refcounts (for tests and the status line). */
  subscriptions(): Record<string, number> {
    return Object.fromEntries(this.patterns);
  }

  private retry(): void {
    const wait = this.delay;
    this.delay = Math.min(this.delay * 2, this.opts.maxDelayMs);
    this.timer = this.opts.schedule(() => {
      this.timer = null;
      if (!this.stopped) this.connect();
    }, wait);
  }

  private send(msg: object): void {
    if (this.sock && this.sock.readyState === OPEN) this.sock.send(JSON.stringify(msg));
  }

  private setStatus(s: WsStatus): void {
    this.status = s;
    for (const fn of this.statusHandlers) fn(s);
  }

  private receive(data: unknown): void {
    let msg: { type?: string; [k: string]: unknown };
    try {
      msg = JSON.parse(String(data));
    } catch {
      return;
    }
    switch (msg.type) {
      case "event": {
        const e = msg as unknown as EventMessage;
        for (const h of [...this.handlers]) if (globMatch(h.pattern, e.topic)) h.fn(e);
        break;
      }
      case "sections":
        for (const fn of this.sectionHandlers) fn(msg.dim as string, msg.sections as SectionData[]);
        break;
      case "delta":
        for (const fn of this.deltaHandlers) fn(msg.dim as string, msg.cells as DeltaCell[]);
        break;
      case "hello":
        this.topics = (msg.topics as string[]) ?? [];
        break;
      default:
        break;
    }
  }
}

/** The app's one connection. Tests build their own `WsClient` with a fake socket. */
export const ws = new WsClient();
