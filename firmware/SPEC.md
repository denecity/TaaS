# Turtle firmware v2: implementation spec

Status: implemented in `firmware/kinsky_turtle.lua`. Acceptance tests (section 13) run in `tests/firmware/` under a Lua 5.2 CC: Tweaked emulator.

This spec replaces `firmware/kinsky_turtle.lua` (v1) and its wire protocol. There is no backward compatibility. The TaaS 2 backend speaks this protocol from the start (`docs/ARCHITECTURE.md` section 5.1; server-side duties are summarised in section 12).

Normative words: **must**, **must not**, **should**, **may**.
Platform facts cited below were checked against the docs in `firmware/spec/` and against the CC: Tweaked source at commit `2dee09a`.

---

## 1. Goals

1. **Full API reach.** A command can call anything a normal CC: Tweaked program can: every global API, `shell`, `require`, `cc.*` modules, every peripheral (including all Advanced Peripherals blocks, turtle upgrades and integrations).
2. **Nothing is lost.** No incoming message, no game event and no return value may be silently dropped. The only exception is the explicit overflow limits in section 9, and an overflow must always be reported.
3. **Concurrency.** Several commands can run at once. A long command doesn't block other commands, keep-alives or event forwarding.
4. **Control.** Any running command can be aborted or given a timeout.
5. **Few round trips.** Several steps can be sent in one message, and helper functions can be uploaded once and reused.
6. **Survives disconnects.** Running commands keep running while the connection is down. Their results and events are delivered after reconnecting.

Non-goals: authenticating the *server* to the turtle (TLS via `wss://` covers that), persisting commands across turtle reboots, and sandboxing commands (the server is trusted).

---

## 2. Platform facts the design relies on

| # | Fact | Source |
|---|---|---|
| P1 | Websocket input arrives only as `websocket_message` events `(url, contents, binary)`. `ws.receive()` is just a loop over `os.pullEvent` that throws away every other event. | `WebsocketHandle.java:141-152`, `spec/cc-tweaked/event/websocket_message.md` |
| P2 | Turtle actions (`forward`, `dig`, ...) yield waiting for a `turtle_response` event with a matching id. Detailed `getItemDetail` and other main-thread methods yield for `task_complete`. | `TurtleAPI.java`, `TurtleBrain.java:635` |
| P3 | Under `parallel`-style scheduling, a coroutine that yields with filter `f` is resumed only for events named `f` (or with every event if `f` is nil). Events go to all coroutines, so concurrent coroutines don't steal each other's events. | `rom/apis/parallel.lua` |
| P4 | `http.websocketAsync(url \| {url, headers, timeout})` returns immediately and later queues `websocket_success (url, handle)` or `websocket_failure (url, err)`. The table form exists since 1.105.0. | `spec/cc-tweaked/module/http.md` |
| P5 | `websocket_closed (url, reason, code)` is queued **only when the server closes** the socket. A local `handle.close()` queues nothing and is idempotent. | `Websocket.java:248-251, 298-301` |
| P6 | Max websocket message size defaults to 128 KiB (`max_websocket_message`) in each direction. Sending more throws. | `AddressRule.java:24` |
| P7 | Since 1.109.0, text websocket messages carry raw bytes (no UTF-8 conversion). Lua strings coming from Java are 8-bit (chars above 255 become `?`). | `spec/cc-tweaked/module/http.md` changes |
| P8 | `textutils.serializeJSON` drops the numeric keys of mixed tables, errors on functions and cycles, and builds strings by repeated concatenation. | `rom/apis/textutils.lua:453-520` |
| P9 | `_ENV`, `load(src, name, "t", env)`, `table.pack/unpack`, `goto`, and yielding across `pcall` are all supported. | `spec/cc-tweaked/reference/feature_compat.md` |
| P10 | `turtle.getItemCount` is immediate. `turtle.getItemDetail(slot, true)` is a main-thread task (about one tick each). Several of them issued from parallel coroutines complete in the same tick. | `TurtleAPI.java:343, 800` |
| P11 | Code that runs about 7 s without yielding gets "Too long without yielding" thrown into it. | CC: Tweaked behaviour |

---

## 3. Wire protocol

### 3.1 Framing

- Each websocket text message is exactly one JSON object with a string field `type`.
- Encoding follows section 6. Output is pure ASCII.
- Field names use `snake_case`. Unknown fields must be ignored by both sides.
- Request ids (`id`) are strings chosen by the server, 1–64 characters, unique among requests still running on that turtle.
- Timestamps are integers in ms since the Unix epoch (`os.epoch("utc")`).

### 3.2 Turtle → server

| `type` | When | Fields |
|---|---|---|
| `hello` | First message on every connection | `computer_id` int, `boot` string (random per firmware start), `firmware` "2.0.0", `protocol` 2, `label` string\|null, `pose` Pose\|null (section 11), `running` [ids], `queued` [ids], `max_message` int, `outbox_dropped` int |
| `result` | A request finished | see 3.4. Always carries `pose`. |
| `events` | Batched game events | `events`: [ `{name, args:[...], t, count}` ], `dropped` int (omitted if 0) |
| `heartbeat` | No message sent for `HEARTBEAT_MS` | `t`, `fuel` int\|"unlimited", `running` int (count), `pose` |
| `chunk` | Part of a message larger than `max_message` | `chunk_of` string, `seq` 1..total, `total` int, `data` string |

### 3.3 Server → turtle

| `type` | Purpose | Fields (`?` = optional) |
|---|---|---|
| `exec` | Run one Lua chunk | `id`, `src`, `timeout?` seconds, `queue?` string |
| `batch` | Run several chunks in order in one worker | `id`, `steps` [src], `stop_on_error?` (default true), `stop_on_false?` (default false), `timeout?`, `queue?` |
| `abort` | Stop running or queued requests | `id?`, and exactly one of `target` (id) or `all: true` |
| `config` | Change runtime settings | `id?`, `events?` `{enabled?, allow?: [names] \| false, deny?: [names]}`, `max_message?` int ≥ 4096 |
| `status` | Ask for runtime state | `id` |
| `reset_env` | Drop everything commands have defined | `id?` |
| `set_pose` | Set position and heading (section 11.4) | `id?`, `x`, `y`, `z`, `heading` 0–3 |
| `ping` | Round-trip check | `id` |
| `chunk` | Part of a large server message | same shape as 3.2 |

The turtle must not run anything before the server has sent a request. There is no implicit startup command.

### 3.4 Result shape

Every request that has an `id` gets exactly one `result`, unless the turtle reboots first:

```json
{ "type": "result", "id": "r42", "ok": true, "n": 2, "values": [false, "Movement obstructed"], "ms": 412 }
{ "type": "result", "id": "r43", "ok": false, "error": { "kind": "runtime", "message": "cmd:1: attempt to index nil", "traceback": "..." }, "ms": 3 }
```

- `ok` is true when the chunk ran to completion without throwing. A turtle action that *returns* `false, reason` is still `ok: true`. Its return values are in `values`.
- `n` is the exact number of return values. `values` has exactly `n` entries, with `nil` encoded as `null` (holes are kept).
- `ms` is wall time from when the worker started (not when it was queued) to when it finished. It is `0` if the request never started.
- `error.kind` is one of:

| kind | Meaning |
|---|---|
| `compile` | `src` failed to compile. `message` is the second compile error (see 5.1). For batches, `step` gives the 1-based step index. |
| `runtime` | The chunk threw. `message` is `tostring(err)` and `traceback` is `debug.traceback(co, message)`. |
| `aborted` | Stopped by an `abort` message. |
| `timeout` | Ran past `timeout`. |
| `duplicate_id` | A request with this `id` is still running or queued. |
| `bad_request` | Missing or invalid fields. |
| `internal` | A firmware bug was caught while handling the request. |

- Batch results also carry `completed` (number of steps run), `total`, and `steps`: a list of per-step objects `{ok, n, values}` or `{ok:false, error}`. These are sent whatever the outcome, so partial progress is visible after an abort or timeout.
- Replies to `abort`, `status`, `config`, `reset_env` and `ping` are normal `ok: true` results with `n: 1`. Their single value is:
  - `abort`: the list of ids it stopped
  - `status`: the object in 8.4
  - `config`: the effective config
  - `reset_env`: `true`
  - `set_pose`: the new pose
  - `ping`: the turtle's `t`
- Every `result` carries `pose`: the turtle's pose at the moment the result is sent (section 11).

### 3.5 Ordering guarantees

1. All outgoing messages leave through one FIFO (the outbox), in the order they were produced.
2. Before any `result` is put in the outbox, the event buffer must be flushed into it. So the server always gets the events a command caused (for example `turtle_inventory` from a dig) before that command's `result`.
3. The chunks of one message are contiguous in the outbox.

---

## 4. Runtime architecture

The firmware is a single Lua program. It has no `parallel` at the top level: its own `main` is the only top-level coroutine, and it schedules the workers itself.

```
                ┌───────────────────── main loop ─────────────────────┐
 os.pullEventRaw│ 1. terminate? → shutdown                              │
 ──────────────►│ 2. snapshot = copy(workers)                           │
                │ 3. internal(ev)? (our timers, our websocket events)   │
                │       └─ websocket_message → decode → handlers        │
                │    else if forwardable(ev) → event buffer             │
                │ 4. resume every worker in snapshot whose filter       │
                │    matches ev[1] (or filter == nil)                   │
                │ 5. remove finished workers                            │
                └───────────────────────────────────────────────────────┘
```

Rules:
- Steps 2–5 must run inside one `pcall` per event. If it fails, the error is printed, `internal_errors` is incremented, and the loop continues. The firmware must never die from a handler error.
- Workers get **every** event, including the firmware's own timer and websocket events. This is identical to running under `parallel` (P3) and is harmless.
- `terminate` is never passed to workers.
- Workers created while handling event *E* do not receive *E*: that's what the snapshot in step 2 is for.

---

## 5. Requests and workers

### 5.1 Compiling

```
compile(src, chunkname):
  if type(src) ~= "string" or src == "" → bad_request
  fn = load("return " .. src, "=" .. chunkname, "t", ENV)   -- expression form: values returned
  if fn then return fn
  fn, err = load(src, "=" .. chunkname, "t", ENV)           -- statement form: may `return ...` itself
  if fn then return fn
  return nil, err                                            -- report the statement-form error
```

The chunk name is the request id (for batches, `<id>#<step>`), so errors read like `r42:1: ...`.

### 5.2 Worker record

```
worker = {
  id        = string,
  fn        = function,           -- body run inside the coroutine
  co        = coroutine | nil,    -- nil until started
  filter    = string | nil,       -- last yield value
  queue     = string | nil,
  timeout   = number | nil,       -- seconds
  deadline  = ms | nil,           -- started + timeout*1000
  started   = ms | nil,
  done      = bool,
  aborted   = "aborted" | "timeout" | nil,
  on_done   = function(ok, payload, worker, traceback),
}
```

Global state: `workers` (an array of started, unfinished workers, in start order), `by_id` (id → worker, for both running and queued workers) and `queues` (name → `{busy = worker|nil, pending = array}`).

### 5.3 Lifecycle

- **submit(w)**
  1. If `by_id[w.id]` exists, reply `duplicate_id` and stop.
  2. Set `by_id[w.id] = w`.
  3. If `w.queue` is set and that queue is busy, append `w` to `pending` and stop. Otherwise mark the queue busy with `w`.
  4. `start(w)`.
- **start(w)**: create the coroutine, set `started` and `deadline`, append `w` to `workers`, then do the first `step(w, {n=0})` right away.
- **step(w, ev)**: `res = pack(coroutine.resume(w.co, unpack(ev, 1, ev.n)))`. Then:
  - If `res[1]` is false, call `finish(w, false, {kind="runtime", message=tostring(res[2])}, traceback)`.
  - Else, if the coroutine is dead, call `finish(w, true, values)`, where `values` is `res[2..res.n]` with `n = res.n - 1`.
  - Otherwise set `w.filter = res[2]`.
- **finish(w, ok, payload, tb)**
  1. If `w.done`, return (finish is idempotent).
  2. Set `done`, and remove the worker from `by_id`.
  3. Flush the event buffer.
  4. Call `pcall(w.on_done, ...)`.
  5. If `w` held its queue, release it and `start` the next pending worker in that queue that isn't `done`.
- **abort(w, kind)**: set `w.aborted = kind`, then call `finish(w, false, {kind=kind, message=kind})`. The coroutine is simply dropped and never resumed again.

An aborted worker's in-flight turtle action (one move or dig, already queued in the game) still completes. This must be documented in the `abort` reply, never hidden.

### 5.4 exec

1. Validate the fields:
   - `id` is a string.
   - `timeout`, if present, is a number > 0.
   - `queue`, if present, is a non-empty string.
   - Failing any of these gives `bad_request`.
2. Compile the source. On failure, reply with `compile`.
3. `submit({id, fn, timeout, queue, on_done = reply with values or error})`.

### 5.5 batch

1. Validate as for exec, plus: `steps` is a non-empty array of strings with at most `MAX_BATCH_STEPS` entries.
2. Compile **all** steps before running any of them. The first failure replies `compile` with its `step`, and nothing runs.
3. The worker body runs the steps in order. Each step runs as `r = pack(pcall(step_fn))`:
   - If `r[1]` is true, record `{ok=true, n, values}`. Stop if `stop_on_false` is set and `r[2] == false`.
   - If `r[1]` is false, record `{ok=false, error={kind="runtime", message}}`. Stop if `stop_on_error` is set.
4. `on_done` always reports `completed`, `total` and `steps` (the results recorded so far). Top-level `ok` is true when the body finished without being aborted or timing out, **even if a step failed**. The server checks `steps[i].ok`.

### 5.6 abort

- With `target`: abort the worker `by_id[target]` (running or queued). If no such worker exists, the reply is `[]`.
- With `all: true`: abort every worker in `by_id`. Collect them first, then abort, so the table isn't modified while it is being iterated.
- With neither, or both: `bad_request`.
- Each aborted worker gets its own `result` with kind `aborted`, **before** the abort request's own reply.

### 5.7 Timeouts

Housekeeping (section 8.2) runs every `HOUSEKEEPING_S` and aborts with kind `timeout` every running worker whose `deadline` has passed. Timeouts are therefore accurate to about `HOUSEKEEPING_S`. Queued workers don't time out: their clock starts at `start`.

### 5.8 Queues

- Requests with the same `queue` value run one at a time, in arrival order. Requests without a queue run concurrently with everything else.
- Recommendation for the server: send everything that moves or changes the turtle's inventory with `queue: "motion"`, and reads (`gps.locate`, inspections of peripherals) without a queue.

---

## 6. Value encoding (JSON)

The firmware must use its own encoder. `textutils.serializeJSON` must not be used, because of P8. Output is built into a buffer table and joined once with `table.concat`.

| Lua value | JSON |
|---|---|
| `nil` | `null` |
| boolean | `true` / `false` |
| number, NaN or ±inf | `null` |
| number, integral and \|x\| ≤ 2^53 | `("%.0f"):format(x)` (exact in that range; `%d` is avoided because some Lua hosts limit it to a C `long`). Zero (including `-0`) is `0`. |
| other numbers | `("%.14g"):format(x)` |
| string | `"..."`. Escape `"` `\` `\b` `\f` `\n` `\r` `\t`. Escape every other byte `< 0x20`, `0x7F`, and every byte `≥ 0x80` as `\u00XX` (lowercase hex). Use a single `gsub` with the class `[%c"\\\128-\255]`. |
| function | `"<function>"` |
| userdata / thread | `tostring(v)` as a JSON string |
| `array(t, n)` marker table (see below) | `[` `t[1]..t[n]` `]`, holes become `null` |
| table, empty | `{}` |
| table whose keys are all integers ≥ 1, with `max_key ≤ 2*count + 64` | Array of length `max_key`, holes become `null` |
| any other table | Object. String keys as-is, number keys as their number encoding in quotes, any other key as `tostring(k)` |
| table already on the current path | `"<cycle>"` |
| deeper than `MAX_DEPTH` | `"<max depth>"` |

- **Array marker:** `array(t, n)` returns `setmetatable({t = t, n = n or t.n or #t}, ARRAY_MT)`. It is used for every list the firmware builds (`values`, `steps`, `events`, `args`, id lists), so an empty list encodes as `[]`, never `{}`.
- Cycle detection uses a `seen` set that is cleared when a table is left, so a table that appears twice (not cyclically) is encoded twice.
- The server must decode `\u00XX` as code point U+00XX, which is what any standard JSON decoder does.

**Decoding** incoming JSON uses `textutils.unserializeJSON` inside `pcall`. Input that doesn't decode to a table is ignored and counted in `bad_messages`, because it has no `id` to reply to.

---

## 7. Large messages (chunking)

- **Outgoing.** After encoding, if `#s > max_message`, split `s` into slices of `floor((max_message - 256) / 2)` bytes. Escaping a slice of ASCII JSON at most doubles it, so each chunk message fits. Send them as `chunk` messages with:
  - `chunk_of`: the original message's `id`, or a generated `c_<computer_id>_<ms>_<rand>` if it has none
  - `seq`: 1..`total`
  - `data`: the slice
  
  The server concatenates the `data` fields in `seq` order and decodes the result as one message.
- **Incoming.** Same format. The firmware keeps `chunk_of → {total, parts, received, bytes, started}`.
  - When all parts are in, concatenate them and handle the result as a normal message.
  - Drop an incomplete assembly after `CHUNK_ASSEMBLY_TIMEOUT_MS` (checked in housekeeping) or if it would exceed `MAX_ASSEMBLED_BYTES`. A drop is reported as a `bad_request` result if `chunk_of` looks like a request id, otherwise just counted.
- `max_message` starts at `DEFAULT_MAX_MESSAGE` and can only be changed by `config`. The server must not send messages larger than the value the turtle announced in `hello`.

---

## 8. Connection, events, housekeeping

### 8.1 Connection state machine

```
disconnected ──connect()──► connecting ──websocket_success──► connected
     ▲                          │ websocket_failure / watchdog     │ websocket_closed / send error
     └──── reconnect timer ◄────┴──────────────────────────────────┘
```

- **connect()**
  - If `http` or `http.websocketAsync` is missing, print a hint ("enable http in the CC: Tweaked config") and schedule a reconnect.
  - Otherwise call `pcall(http.websocketAsync, {url = URL, headers = HEADERS, timeout = CONNECT_TIMEOUT_S})`. If that throws (CC: Tweaked older than 1.105), retry with `http.websocketAsync(URL, HEADERS)`. A `false, err` return counts as a failure.
- **On `websocket_success`** (url matches and state is `connecting`):
  1. Store the handle and set `attempt = 0`.
  2. Send `hello` **directly**, not through the outbox, so it goes first.
  3. Drain the outbox in order. If a send fails partway, the unsent messages stay in the outbox, in order.
- If `websocket_success` arrives in any other state, close that handle immediately. This covers a late success after the watchdog gave up.
- **On `websocket_closed`** (url matches and state is `connected`): set state to `disconnected` and schedule a reconnect. Thanks to P5, a close event can never belong to a socket we closed ourselves, so no generation check is needed.
- **When a send throws** while connected: `pcall(handle.close)`, set state to `disconnected`, and schedule a reconnect. The message that failed stays at the head of the outbox, so the order is kept.
- **Watchdog:** if the state has been `connecting` for longer than `CONNECT_TIMEOUT_S + 15` s, treat it as a failure.
- **Reconnect delay:** 1 s for the first `RECONNECT_QUICK_TRIES` attempts. After that, `min(3 * 2^min(attempt - 5, 6), 30)` s with ±20% random jitter, and never below 0.5 s. Use `os.startTimer`; the firmware must never `sleep`.
- **Headers:** if `settings.get("taas.token")` is a non-empty string, send `Authorization: Bearer <token>`. Otherwise send no extra headers.
- **URL:** the first program argument, else `settings.get("taas.url")`, else `wss://turtle.mykinsky.org/ws/turtle`. The installer (`firmware/install.lua`, served by TaaS at `/firmware/install.lua`) sets `taas.url` from the server's configured `public_url`, so the built-in default is only a fallback.

### 8.2 Housekeeping (timer every `HOUSEKEEPING_S`)

1. Abort timed-out workers (5.7).
2. Expire chunk assemblies (7).
3. Run the connect watchdog (8.1).
4. If connected and nothing has been sent for `HEARTBEAT_MS`, send a `heartbeat`.
5. Restart the timer.

The firmware owns three timer ids: housekeeping, event flush, and reconnect. These are compared by id, and any other `timer` event is not internal.

### 8.3 Event forwarding

- An event is forwarded when it isn't internal (section 4) and:
  - `config.enabled` is true, and
  - the name is in `allow` if an allow list is set, otherwise the name is not in `deny`.
- **Default `deny`:** `timer`, `alarm`, `task_complete`, `turtle_response`, `terminate`, `websocket_success`, `websocket_failure`, `websocket_message`, `websocket_closed`, `http_success`, `http_failure`, `http_check`.
  - These are plumbing events of the firmware and its workers.
  - `alarm` is denied because a worker that sets one also receives it.
  - Everything else is forwarded by default: `turtle_inventory`, `redstone`, `peripheral`, `peripheral_detach`, `modem_message`, `rednet_message`, `key`, `char`, `mouse_*`, `monitor_touch`, and Advanced Peripherals events such as `chat`, `player_join`, `player_click`.
- **Buffering:**
  - Append `{name, args = array(ev, from 2), t, count = 1}` to the buffer.
  - **Coalesce:** if the new event has no arguments and the last buffered event has the same name and no arguments, increment that event's `count` instead of appending.
  - If the buffer is full (`EVENT_BUFFER_LIMIT`), drop the oldest event and increment `dropped`.
  - If no flush timer is running, start one for `EVENT_FLUSH_S`.
- **Flushing:** send one `events` message (through the outbox) and reset the buffer. A flush happens when the flush timer fires, before any `result` (3.5), and at shutdown.
- **Custom events:** `taas.emit(name, ...)` appends a custom event with the same shape plus `custom: true`. Custom events bypass the allow/deny filters and are never coalesced.
- **Pose events:** `taas_pose` (section 11.2) is a firmware-generated custom event with one exception to the rule above: it replaces any `taas_pose` already in the buffer, so at most one, the newest, is ever buffered.

### 8.4 Status value

```
{ firmware, protocol, boot, uptime_ms, label, fuel, fuel_limit,
  running: [{id, queue, ms, waiting_for}], queued: [{id, queue}],
  outbox: int, outbox_dropped: int, events_buffered: int, events_dropped: int,
  bad_messages: int, internal_errors: int, max_message: int,
  events: {enabled, allow: [..] | null, deny: [..]} }
```

---

## 9. Limits and constants

| Name | Value | Notes |
|---|---|---|
| `DEFAULT_MAX_MESSAGE` | 131072 | P6. Changeable with `config`. |
| `OUTBOX_LIMIT` | 512 messages | When over the limit, drop the oldest message and count it in `outbox_dropped`, which is reported in the next `hello` and in status. |
| `EVENT_BUFFER_LIMIT` | 256 | |
| `EVENT_FLUSH_S` | 0.1 | |
| `HOUSEKEEPING_S` | 1 | |
| `HEARTBEAT_MS` | 20000 | |
| `CONNECT_TIMEOUT_S` | 15 | |
| `RECONNECT_QUICK_TRIES` | 5 | |
| `MAX_DEPTH` | 64 | Encoder nesting |
| `MAX_BATCH_STEPS` | 1000 | |
| `CHUNK_ASSEMBLY_TIMEOUT_MS` | 30000 | |
| `MAX_ASSEMBLED_BYTES` | 4 MiB | |

All of these must be `local` constants at the top of the file.

---

## 10. Command environment

- **Shared environment.** `ENV = setmetatable({taas = TAAS}, {__index = PROGRAM_ENV})`, where `PROGRAM_ENV` is the firmware's own `_ENV`. That environment gives access to all globals plus `shell`, `multishell`, `require` and `package`.
- **Persistence.** One `ENV` is shared by all requests until `reset_env`. Globals a command defines (`function mine_vein() ... end`) are visible to later commands. This is how the server uploads helper libraries once.
- **Writes stay local.** Writes to `ENV` never touch `_G`. Mutating a shared table (`os.foo = 1`) does, as in any CC program.
- **The `taas` table** (the only firmware-provided global, read-only by convention):

| Member | Behaviour |
|---|---|
| `taas.id` | `os.getComputerID()` |
| `taas.boot` | Boot id string (as in `hello`) |
| `taas.version` | Firmware version string |
| `taas.emit(name, ...)` | Queue a custom event (8.3). `name` must be a string, otherwise error at level 2. |
| `taas.inventory(detailed)` | `{[slot] = detail}` for all 16 slots. Checks `getItemCount(slot) > 0` first. Runs `getItemDetail(slot, detailed ~= false)` for the non-empty slots concurrently with `parallel.waitForAll` (P10), so it takes about one tick instead of up to 16. Empty slots are nil, so the encoder produces an array with `null`s. |
| `taas.encode(v)` | The firmware's JSON encoder (section 6), for commands that want to measure or pre-encode. |
| `taas.pose()` | A copy of the current pose (section 11), or nil if it is unknown. |
| `taas.gps_fix()` | Run the GPS fix procedure (11.3) now. Returns the new pose, or `nil, reason`. |

- **Tracked movement:** `ENV.turtle` is **not** the native `turtle` table. It is a table whose `__index` is the native table, with `forward`, `back`, `up`, `down`, `turnLeft` and `turnRight` replaced by the tracked versions from 11.2. Every command, including raw Lua sent by the server, therefore updates the pose. Commands must not reach the native functions through `_G.turtle`. That is allowed but untracked, and documented as such.

The v1 globals `set_name_tag`, `get_name_tag` and `get_inventory_details` are removed. Use `os.setComputerLabel`, `os.getComputerLabel` and `taas.inventory` instead.

- **Label on boot:** if the computer has no label, set it to `tostring(os.getComputerID())`, so the turtle keeps its inventory and fuel when broken.

---

## 11. Pose (position and heading)

The firmware is the source of truth for the turtle's pose. The server only mirrors it.

### 11.1 Pose record

```
pose = { x, y, z,                  -- integers, world coordinates
         heading,                  -- 0 = north (-z), 1 = east (+x), 2 = south (+z), 3 = west (-x)
         source,                   -- "gps" | "manual" | "server" | "dead_reckoning"
         fix_source,               -- "gps" | "manual" | "server": how the last absolute fix was obtained
         moves_since_fix,          -- tracked moves/turns since that fix
         uncertain,                -- true if a pending move could not be resolved on startup (11.3)
         heading_uncertain,        -- true if a pending turn could not be resolved on startup
         t }                       -- ms timestamp of the last change
```

- The pose is `nil` (unknown) until it is set by 11.3.
- Moves while the pose is unknown are not tracked. They still run, so GPS heading detection can work.

### 11.2 Tracked movement
- `forward`, `back`, `up` and `down` follow the same steps:
  1. If the pose is known, write the journal (11.5) with `pending = {op, fuel_before = turtle.getFuelLevel()}`.
  2. Call the native function and keep all its return values.
  3. On success, apply the delta (see below), increase `moves_since_fix` and set `source = "dead_reckoning"`. `fix_source` is unchanged.
  4. Write the journal with `pending = nil` and the new pose.
  5. Return the native results unchanged.
- Turns follow the same steps. Their delta is `heading ± 1 mod 4`, and they cost no fuel.
- Movement deltas by heading:
  - `forward`: north `-z`, east `+x`, south `+z`, west `-x`
  - `back`: the opposite of `forward`
  - `up` / `down`: `y ± 1`
- When the pose changes, push a `taas_pose` event (8.3) with the pose as its single argument. The event bypasses filters and is **replaced, not appended**: the buffer keeps at most one `taas_pose`, the newest. This lets the server show live movement during long on-turtle scripts without flooding the connection.

### 11.3 Startup
Steps run in this order. The first one that produces a pose wins.

1. **Journal:** load `/.taas/pose`.
   - Without `pending`: use the saved pose.
   - With `pending`: compare `turtle.getFuelLevel()` with `fuel_before`.
     - Exactly 1 lower (a move): the move happened. Apply it.
     - Equal: it didn't happen.
     - Turns cost no fuel, so a pending turn can't be checked this way. Mark the pose `heading_uncertain = true` and require a GPS fix or `set_pose`.
     - Unlimited fuel, or any other difference: keep the pre-move pose and mark `uncertain = true`.
   - An uncertain pose is reported with the flag, and the server's scheduler must not give precision work to that turtle until it is fixed.
2. **GPS** (if a wireless or ender modem is attached and `gps.locate(2)` returns a fix):
   - **Position:** taken from the fix.
   - **Heading:** take the first fix, `turtle.forward()` (native, untracked), take a second fix, `turtle.back()`. The difference gives the heading.
   - If forward is blocked, try `back()` (then reverse the difference), then up to 3 `turnRight` + `forward` attempts, turning back afterwards.
   - It never digs. If nothing works, the position is known but the heading isn't, so step 3 asks for the heading only.
   - `source = "gps"`.
3. **Manual:** print a prompt on the turtle's terminal: `x y z heading (n/e/s/w)`. It runs as an internal coroutine inside the main loop, so the connection to the server is established at the same time. `source = "manual"`.
4. **Server:** a `set_pose` message received while the prompt is open also completes startup, and the prompt is cancelled. `source = "server"`.

While no pose is known, `hello` and every result carry `pose: null`, and the firmware still accepts and runs requests.

### 11.4 set_pose
- Validates integers and `heading ∈ 0..3`. Invalid values give `bad_request`.
- Sets `source = fix_source = "server"`, `moves_since_fix = 0` and clears the uncertainty flags.
- Writes the journal, pushes `taas_pose`, and replies with the new pose.
- `set_pose` while workers are moving the turtle is allowed. The server is responsible for timing it.

### 11.5 Journal
- **File:** `/.taas/pose`. Contents: `textutils.serialize({pose = ..., pending = ... | nil, uncertain = ..., heading_uncertain = ...})`.
- **Writes:** write a temporary file first, then `fs.delete` the old file and `fs.move` the new one into place. A crash in the middle then leaves either the old or the new state, never a truncated file. On startup, if only the temporary file exists, use it.
- **Cost:** two small writes per move. This is acceptable: file writes are local and much faster than a turtle move (about 8 ticks).

### 11.6 GPS while running
- `taas.gps_fix()` (and the server, through `exec "taas.gps_fix()"`) re-fixes position and heading with the same procedure as 11.3 step 2.
- On success: `source = fix_source = "gps"`, `moves_since_fix = 0`, and the uncertainty flags are cleared.
- If the fix disagrees with the dead-reckoned pose, the GPS value wins, and a `taas_pose_correction` custom event is pushed with `{from, to}`.

---

## 12. Server-side duties

Implemented by the TaaS 2 gateway (`docs/ARCHITECTURE.md` section 5.1). Listed here so the protocol contract is complete in one document:

1. Accept `hello` and store `boot`. A changed `boot` means the turtle rebooted, so fail every pending request for that turtle.
2. Reassemble `chunk` messages. Resolve request futures by `result.id`. Route `events`. Treat `heartbeat` as liveness.
3. Mirror `pose` from every `hello`, `result`, `heartbeat` and `taas_pose` event. Never compute it independently.
4. Abort a running request with `abort {target}` when the task that waits on it is cancelled.
5. Use server-side timeouts longer than the turtle-side `timeout` they pass, so the turtle's `timeout` result arrives first.
6. Never send a message larger than the turtle's announced `max_message`. Use `chunk` instead.

---

## 13. Acceptance tests

These run under a CraftOS-PC headless instance, or a Lua 5.2+ harness that stubs `os.pullEventRaw`, `os.startTimer`, `http.websocketAsync` and `turtle`. Each test states its input and the exact expected output.

1. **Values:** `exec "turtle.forward()"` with the path blocked gives `ok:true, n:2, values:[false,"Movement obstructed"]`.
2. **Holes:** `exec "nil, 2, nil"` gives `n:3, values:[null,2,null]`.
3. **Statements:** `exec "local x = 1 return x + 1"` gives `values:[2]`. `exec "x = 5"` gives `n:0, values:[]`. A following `exec "x"` gives `values:[5]` (persistent env), and after `reset_env` it gives `values:[null]`.
4. **Errors:** `exec "error('boom')"` gives `ok:false, error.kind:"runtime"`, with a message ending in `boom` and a non-empty `traceback`. `exec "+"` gives kind `compile`.
5. **Concurrency:** `exec "sleep(2) return 1"` (id A), then immediately `exec "return 2"` (id B). B's result arrives before A's, and both arrive.
6. **No lost messages:** while `exec "turtle.forward()"` runs, send 20 `ping`s. All 20 get results.
7. **Queues:** A and B both with `queue:"motion"`, where A sleeps 1 s. B's `started` is ≥ A's finish. Between the two, an unqueued C finishes first.
8. **Abort:** `exec "while true do sleep(0.1) end"` then `abort {target}` gives the target an `aborted` result, then the abort reply `values:[[id]]`. The worker is never resumed again (its counter stops increasing).
9. **Timeout:** `exec "sleep(10)", timeout:1` gives kind `timeout` with `ms` between 1000 and 2100.
10. **Batch:** steps `["1","error('x')","3"]` give `completed:2`, `steps[2].ok:false`, top-level `ok:true`. With `stop_on_error:false`, `completed:3`.
11. **Events before result:** `exec "turtle.dig()"` on a block gives an `events` message containing `turtle_inventory`, which arrives before the `result`.
12. **Coalescing:** 50 `turtle_inventory` events within 0.1 s give one event with `count:50`.
13. **Encoding:**
    - `{1,2,nil,4}` gives `[1,2,null,4]`
    - `{[16]=x}` gives an array of length 16
    - `{1, a=2}` gives `{"1":1,"a":2}`
    - a cycle gives `"<cycle>"`
    - `"\233"` (byte 0xE9) gives `"\u00e9"` (six ASCII characters)
    - `0/0` gives `null`
    - `2^53` gives `9007199254740992`, and `2^60` (beyond 2^53) gives `1.1529215046068e+18`
14. **Chunking:** `exec "string.rep('a', 300000)"` produces `chunk` messages, each ≤ `max_message`, that reassemble into a valid result. An incoming chunked `exec` with a 300 KB `src` runs.
15. **Disconnect:** close the server socket while `exec "sleep(3) return 1"` runs. After reconnecting, `hello.running` contains the id, and the result follows.
16. **Outbox overflow:** produce 600 results while disconnected. After reconnecting, `hello.outbox_dropped` is 88 and the newest 512 messages arrive in order.
17. **Robustness:** send non-JSON, a JSON array, and `{"type":"nope","id":"x"}`. Only the last gets a reply (`bad_request`). The firmware keeps running, and `status.bad_messages` is 2.
18. **Terminate:** Ctrl+T flushes events, aborts all workers (each gets an `aborted` result if connected), closes the socket and exits.
19. **Inventory speed:** `taas.inventory(true)` with 16 full slots completes in ≤ 3 ticks.
20. **Pose tracking:** after `set_pose {0,64,0,heading:1}`, `exec "turtle.forward(); turtle.turnRight(); turtle.forward()"` gives a result with `pose = {x:1, y:64, z:1, heading:2, source:"dead_reckoning", fix_source:"server", moves_since_fix:3}`. A blocked `forward` leaves the pose unchanged.
21. **Pose events:** 30 moves inside one `exec` produce at most one buffered `taas_pose` per flush, and the last one received equals the result's `pose`.
22. **Journal recovery:** simulate a reboot with `pending = {op:"forward", fuel_before:100}` and current fuel 99. The startup pose is one block forward. With fuel 100, it is unchanged. With unlimited fuel, it is unchanged and `uncertain:true`.
23. **Startup prompt:** with no journal and no GPS, the prompt appears, the connection is made at the same time, and `hello.pose` is `null`. A `set_pose` from the server closes the prompt.
24. **GPS heading:** with a GPS stub and `forward` blocked but `back` free, the detected heading is correct and the turtle ends in its starting cell.
25. **Untracked access:** `exec "_G.turtle.forward()"` moves the turtle without changing the pose (documented behaviour).

---

## 14. File layout

- `firmware/kinsky_turtle.lua`: the whole firmware, one file (turtles install it with `wget`). Sections appear in this order: constants, encoder, outbox and connection, events, pose, environment, workers, handlers, housekeeping, startup, main loop.
- `firmware/SPEC.md`: this document.
- `firmware/spec/`: platform docs (see `firmware/spec/README.md`).
