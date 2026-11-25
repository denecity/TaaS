-- Kinsky Turtle firmware v2 for TaaS 2.
--
-- One program, one event loop. It keeps a websocket to the TaaS server, runs every request in its own coroutine
-- (several at once, with queues, aborts and timeouts), forwards game events, owns the turtle's pose (journal on
-- disk, tracked movement, GPS), and encodes every result losslessly. Normative spec: firmware/SPEC.md.
--
-- Usage: kinsky_turtle [url]      (or: set taas.url wss://host/ws/turtle)

---------------------------------------------------------------------------
-- Constants (SPEC section 9)
---------------------------------------------------------------------------

local VERSION = "2.0.0"
local PROTOCOL = 2
local DEFAULT_URL = "wss://turtle.mykinsky.org/ws/turtle"

local DEFAULT_MAX_MESSAGE = 131072
local OUTBOX_LIMIT = 512
local EVENT_BUFFER_LIMIT = 256
local EVENT_FLUSH_S = 0.1
local HOUSEKEEPING_S = 1
local HEARTBEAT_MS = 20000
local CONNECT_TIMEOUT_S = 15
local RECONNECT_QUICK_TRIES = 5
local MAX_DEPTH = 64
local MAX_BATCH_STEPS = 1000
local CHUNK_ASSEMBLY_TIMEOUT_MS = 30000
local MAX_ASSEMBLED_BYTES = 4 * 1024 * 1024

local JOURNAL = "/.taas/pose"
local JOURNAL_TMP = "/.taas/pose.tmp"

local args = { ... }
local PROGRAM_ENV = _ENV
local native_turtle = turtle

local function now_ms() return os.epoch("utc") end

local COMPUTER_ID = os.getComputerID()
math.randomseed((now_ms() + COMPUTER_ID * 7919) % 2147483647)
local BOOT = ("%08x%08x"):format(math.random(0, 2147483646), math.random(0, 2147483646))
local boot_ms = now_ms()

local URL = args[1] or (settings and settings.get("taas.url")) or DEFAULT_URL
local HEADERS = {}
do
  local token = settings and settings.get("taas.token")
  if type(token) == "string" and token ~= "" then HEADERS["Authorization"] = "Bearer " .. token end
end

-- Keep inventory and fuel when the turtle is broken: unlabelled turtles lose both.
if not os.getComputerLabel() then pcall(os.setComputerLabel, tostring(COMPUTER_ID)) end

local counters = { bad_messages = 0, internal_errors = 0 }

---------------------------------------------------------------------------
-- Encoder (SPEC section 6)
---------------------------------------------------------------------------

local ARRAY_MT = {}

-- Encodes as JSON null. Lua tables can't hold nil, so fields that must be present as null use this.
local NULL = setmetatable({}, { __tostring = function() return "null" end })

-- Marks a list so it encodes as a JSON array of exactly n items (nil -> null), even when empty.
local function array(t, n)
  return setmetatable({ t = t, n = n or t.n or #t }, ARRAY_MT)
end

local ESCAPES = {
  ['"'] = '\\"', ['\\'] = '\\\\', ['\b'] = '\\b', ['\f'] = '\\f',
  ['\n'] = '\\n', ['\r'] = '\\r', ['\t'] = '\\t',
}
local function escape_char(c)
  return ESCAPES[c] or ("\\u%04x"):format(c:byte())
end

-- Every control byte, 0x7F and every byte >= 0x80 is escaped, so the output is pure ASCII.
local function encode_string(s)
  return '"' .. s:gsub('[%c"\\\128-\255]', escape_char) .. '"'
end

local TWO_53 = 2 ^ 53
local function encode_number(x)
  if x ~= x or x == math.huge or x == -math.huge then return "null" end
  -- "%.0f", not "%d": exact for every integer up to 2^53, and "%d" rejects values beyond a C long on some hosts.
  if x == 0 then return "0" end
  if x == math.floor(x) and x >= -TWO_53 and x <= TWO_53 then return ("%.0f"):format(x) end
  return ("%.14g"):format(x)
end

local encode_value

local function encode_table(t, buf, depth, path)
  if path[t] then buf[#buf + 1] = '"<cycle>"' return end
  if depth > MAX_DEPTH then buf[#buf + 1] = '"<max depth>"' return end
  path[t] = true

  local count, max_key, is_array = 0, 0, true
  for k in pairs(t) do
    count = count + 1
    if is_array and type(k) == "number" and k >= 1 and k == math.floor(k) then
      if k > max_key then max_key = k end
    else
      is_array = false
    end
  end

  if count == 0 then
    buf[#buf + 1] = "{}"
  elseif is_array and max_key <= 2 * count + 64 then
    buf[#buf + 1] = "["
    for i = 1, max_key do
      if i > 1 then buf[#buf + 1] = "," end
      encode_value(t[i], buf, depth + 1, path)
    end
    buf[#buf + 1] = "]"
  else
    buf[#buf + 1] = "{"
    local first = true
    for k, v in pairs(t) do
      if not first then buf[#buf + 1] = "," end
      first = false
      local tk = type(k)
      if tk == "string" then
        buf[#buf + 1] = encode_string(k)
      elseif tk == "number" then
        buf[#buf + 1] = '"' .. encode_number(k) .. '"'
      else
        buf[#buf + 1] = encode_string(tostring(k))
      end
      buf[#buf + 1] = ":"
      encode_value(v, buf, depth + 1, path)
    end
    buf[#buf + 1] = "}"
  end
  path[t] = nil
end

encode_value = function(v, buf, depth, path)
  local tv = type(v)
  if tv == "string" then
    buf[#buf + 1] = encode_string(v)
  elseif tv == "number" then
    buf[#buf + 1] = encode_number(v)
  elseif tv == "boolean" then
    buf[#buf + 1] = v and "true" or "false"
  elseif tv == "nil" then
    buf[#buf + 1] = "null"
  elseif tv == "table" then
    if v == NULL then
      buf[#buf + 1] = "null"
    elseif getmetatable(v) == ARRAY_MT then
      if depth > MAX_DEPTH then buf[#buf + 1] = '"<max depth>"' return end
      buf[#buf + 1] = "["
      for i = 1, v.n do
        if i > 1 then buf[#buf + 1] = "," end
        encode_value(v.t[i], buf, depth + 1, path)
      end
      buf[#buf + 1] = "]"
    else
      encode_table(v, buf, depth, path)
    end
  elseif tv == "function" then
    buf[#buf + 1] = '"<function>"'
  else
    buf[#buf + 1] = encode_string(tostring(v))
  end
end

local function encode(v)
  local buf = {}
  encode_value(v, buf, 0, {})
  return table.concat(buf)
end

-- Packs varargs, dropping the first `skip` values; keeps the exact count in n.
local function pack_from(skip, ...)
  local all = table.pack(...)
  local out = { n = math.max(all.n - skip, 0) }
  for i = skip + 1, all.n do out[i - skip] = all[i] end
  return out
end

local function set_of(list)
  local s = {}
  for _, v in ipairs(list) do s[v] = true end
  return s
end

local function sorted_keys(s)
  if not s then return nil end
  local out = {}
  for k in pairs(s) do out[#out + 1] = k end
  table.sort(out)
  return array(out)
end

---------------------------------------------------------------------------
-- Outbox and connection (SPEC sections 3.5, 7, 8.1)
---------------------------------------------------------------------------

local max_message = DEFAULT_MAX_MESSAGE
local outbox = {}
local outbox_dropped = 0
local last_send = 0

local conn = {
  state = "disconnected", -- disconnected | connecting | connected
  ws = nil,
  attempt = 0,
  connect_started = 0,
}
local timers = { housekeeping = nil, flush = nil, reconnect = nil }

local schedule_reconnect

local function drop_connection(reason)
  local ws = conn.ws
  conn.ws, conn.state = nil, "disconnected"
  if ws then pcall(ws.close) end
  print(("Disconnected: %s"):format(tostring(reason)))
  schedule_reconnect()
end

local function enqueue(s)
  if #outbox >= OUTBOX_LIMIT then
    table.remove(outbox, 1)
    outbox_dropped = outbox_dropped + 1
  end
  outbox[#outbox + 1] = s
end

-- Sends queued messages in order. A failed send leaves the rest queued, in order.
local function drain()
  while conn.state == "connected" and #outbox > 0 do
    local ok, err = pcall(conn.ws.send, outbox[1])
    if not ok then
      drop_connection("send failed: " .. tostring(err))
      return
    end
    table.remove(outbox, 1)
    last_send = now_ms()
  end
end

-- Encodes a message, splits it into chunks if it exceeds max_message, queues it and drains the outbox.
local function send(msg)
  local s = encode(msg)
  if #s <= max_message then
    enqueue(s)
  else
    local size = math.floor((max_message - 256) / 2)
    local total = math.ceil(#s / size)
    local cid = msg.id
    if type(cid) ~= "string" then
      cid = ("c_%d_%d_%d"):format(COMPUTER_ID, now_ms(), math.random(0, 999999))
    end
    for i = 1, total do
      enqueue(encode({
        type = "chunk", chunk_of = cid, seq = i, total = total, data = s:sub((i - 1) * size + 1, i * size),
      }))
    end
  end
  drain()
end

local function reconnect_delay()
  if conn.attempt <= RECONNECT_QUICK_TRIES then return 1 end
  local base = math.min(3 * 2 ^ math.min(conn.attempt - RECONNECT_QUICK_TRIES, 6), 30)
  return math.max(0.5, base * (0.8 + math.random() * 0.4))
end

schedule_reconnect = function()
  if timers.reconnect then return end
  timers.reconnect = os.startTimer(reconnect_delay())
end

local function connect()
  conn.attempt = conn.attempt + 1
  if not http or not http.websocketAsync then
    print("No websocket support: enable http in the CC: Tweaked config.")
    schedule_reconnect()
    return
  end
  conn.state = "connecting"
  conn.connect_started = now_ms()
  print(("Connecting to %s (attempt %d)"):format(URL, conn.attempt))
  local ok, res, err = pcall(http.websocketAsync, { url = URL, headers = HEADERS, timeout = CONNECT_TIMEOUT_S })
  if not ok then
    -- CC: Tweaked before 1.105 only takes (url, headers).
    ok, res, err = pcall(http.websocketAsync, URL, HEADERS)
  end
  if not ok or res == false then
    conn.state = "disconnected"
    print(("Connection failed: %s"):format(tostring(ok and err or res)))
    schedule_reconnect()
  end
end

---------------------------------------------------------------------------
-- Events (SPEC section 8.3)
---------------------------------------------------------------------------

local DEFAULT_DENY = {
  "timer", "alarm", "task_complete", "turtle_response", "terminate",
  "websocket_success", "websocket_failure", "websocket_message", "websocket_closed",
  "http_success", "http_failure", "http_check",
}
local event_cfg = { enabled = true, allow = nil, deny = set_of(DEFAULT_DENY) }
local event_buffer, events_dropped = {}, 0

local function buffer_event(entry)
  if #event_buffer >= EVENT_BUFFER_LIMIT then
    table.remove(event_buffer, 1)
    events_dropped = events_dropped + 1
  end
  event_buffer[#event_buffer + 1] = entry
  if not timers.flush then timers.flush = os.startTimer(EVENT_FLUSH_S) end
end

local function push_event(name, ev_args)
  local last = event_buffer[#event_buffer]
  if ev_args.n == 0 and last and last.name == name and last.args.n == 0 and not last.custom then
    last.count = last.count + 1
    return
  end
  buffer_event({ name = name, args = array(ev_args), t = now_ms(), count = 1 })
end

local function push_custom(name, ev_args)
  buffer_event({ name = name, args = array(ev_args), t = now_ms(), count = 1, custom = true })
end

-- taas_pose replaces any buffered taas_pose: at most one, the newest, is buffered.
local function push_pose_event(p)
  for i = #event_buffer, 1, -1 do
    if event_buffer[i].name == "taas_pose" and event_buffer[i].custom then table.remove(event_buffer, i) end
  end
  push_custom("taas_pose", { p, n = 1 })
end

local function flush_events()
  if #event_buffer == 0 and events_dropped == 0 then return end
  send({
    type = "events", events = array(event_buffer),
    dropped = events_dropped > 0 and events_dropped or nil,
  })
  event_buffer, events_dropped = {}, 0
end

local function forwardable(name)
  if not event_cfg.enabled then return false end
  if event_cfg.allow then return event_cfg.allow[name] == true end
  return not event_cfg.deny[name]
end

---------------------------------------------------------------------------
-- Pose (SPEC section 11)
---------------------------------------------------------------------------

local pose = nil -- { x, y, z, heading, source, fix_source, moves_since_fix, uncertain, heading_uncertain, t }

local HEADING_DELTA = { [0] = { 0, -1 }, [1] = { 1, 0 }, [2] = { 0, 1 }, [3] = { -1, 0 } }
local HEADING_NAMES = { n = 0, north = 0, e = 1, east = 1, s = 2, south = 2, w = 3, west = 3 }

local function copy_pose(p)
  if not p then return nil end
  return {
    x = p.x, y = p.y, z = p.z, heading = p.heading, source = p.source, fix_source = p.fix_source,
    moves_since_fix = p.moves_since_fix, uncertain = p.uncertain, heading_uncertain = p.heading_uncertain, t = p.t,
  }
end

local function journal_write(pending)
  if not fs then return end
  local data = { pose = pose, pending = pending }
  if pose then data.uncertain, data.heading_uncertain = pose.uncertain, pose.heading_uncertain end
  local ok, text = pcall(textutils.serialize, data, { compact = true })
  if not ok then text = textutils.serialize(data) end
  if not fs.exists("/.taas") then fs.makeDir("/.taas") end
  local f = fs.open(JOURNAL_TMP, "w")
  if not f then return end
  f.write(text)
  f.close()
  if fs.exists(JOURNAL) then fs.delete(JOURNAL) end
  fs.move(JOURNAL_TMP, JOURNAL)
end

local function journal_read()
  if not fs then return nil end
  local path = JOURNAL
  if not fs.exists(path) then
    if not fs.exists(JOURNAL_TMP) then return nil end
    path = JOURNAL_TMP
  end
  local f = fs.open(path, "r")
  if not f then return nil end
  local text = f.readAll()
  f.close()
  local data = textutils.unserialize(text or "")
  if type(data) ~= "table" then return nil end
  return data
end

local function pose_changed()
  pose.t = now_ms()
  push_pose_event(copy_pose(pose))
end

local function make_pose(x, y, z, heading, source)
  return {
    x = x, y = y, z = z, heading = heading, source = source, fix_source = source,
    moves_since_fix = 0, uncertain = false, heading_uncertain = false, t = now_ms(),
  }
end

local function apply_op(p, op)
  if op == "turnLeft" then
    p.heading = (p.heading + 3) % 4
  elseif op == "turnRight" then
    p.heading = (p.heading + 1) % 4
  elseif op == "up" then
    p.y = p.y + 1
  elseif op == "down" then
    p.y = p.y - 1
  else
    local d = HEADING_DELTA[p.heading]
    local sign = op == "back" and -1 or 1
    p.x, p.z = p.x + sign * d[1], p.z + sign * d[2]
  end
end

local function tracked(op)
  local native = native_turtle[op]
  return function(...)
    if not pose then return native(...) end
    journal_write({ op = op, fuel_before = native_turtle.getFuelLevel() })
    local res = table.pack(native(...))
    if pose then
      if res[1] then
        apply_op(pose, op)
        pose.moves_since_fix = pose.moves_since_fix + 1
        pose.source = "dead_reckoning"
        pose_changed()
      end
      journal_write(nil)
    end
    return table.unpack(res, 1, res.n)
  end
end

local tracked_turtle = nil
if native_turtle then
  tracked_turtle = setmetatable({}, { __index = native_turtle })
  for _, op in ipairs({ "forward", "back", "up", "down", "turnLeft", "turnRight" }) do
    tracked_turtle[op] = tracked(op)
  end
end

-- Journal recovery (startup step 1): resolving a move or turn that was in flight at reboot.
local function recover_from_journal()
  local data = journal_read()
  if not data or type(data.pose) ~= "table" then return nil end
  local p = copy_pose(data.pose)
  if type(p.x) ~= "number" or type(p.heading) ~= "number" then return nil end
  p.moves_since_fix = p.moves_since_fix or 0
  p.uncertain = p.uncertain == true
  p.heading_uncertain = p.heading_uncertain == true
  p.fix_source = p.fix_source or "manual"
  local pending = data.pending
  if type(pending) == "table" then
    if pending.op == "turnLeft" or pending.op == "turnRight" then
      p.heading_uncertain = true
    else
      local fuel_now = native_turtle and native_turtle.getFuelLevel()
      local before = pending.fuel_before
      if type(before) == "number" and type(fuel_now) == "number" and fuel_now == before - 1 then
        apply_op(p, pending.op)
        p.moves_since_fix = p.moves_since_fix + 1
        p.source = "dead_reckoning"
      elseif type(before) == "number" and type(fuel_now) == "number" and fuel_now == before then
        -- the move didn't happen
      else
        p.uncertain = true
      end
    end
  end
  p.t = now_ms()
  return p
end

-- GPS position fix (rounded to block coordinates), or nil.
local function gps_position()
  if not gps or not gps.locate then return nil end
  local ok, x, y, z = pcall(gps.locate, 2)
  if not ok or not x then return nil end
  return math.floor(x + 0.5), math.floor(y + 0.5), math.floor(z + 0.5)
end

local function heading_of(dx, dz)
  if dx == 0 and dz == -1 then return 0 end
  if dx == 1 and dz == 0 then return 1 end
  if dx == 0 and dz == 1 then return 2 end
  if dx == -1 and dz == 0 then return 3 end
  return nil
end

-- Position from GPS and heading from one native step and a second fix. Never digs; ends in the start cell.
-- Returns x, y, z, heading (heading nil if no direction was free), or nil if there is no GPS fix.
local function gps_procedure()
  local x, y, z = gps_position()
  if not x then return nil end
  if not native_turtle then return x, y, z, nil end
  local function probe(move, undo, sign)
    if not native_turtle[move]() then return nil end
    local x2, _, z2 = gps_position()
    native_turtle[undo]()
    if not x2 then return nil end
    return heading_of(sign * (x2 - x), sign * (z2 - z))
  end
  local h = probe("forward", "back", 1) or probe("back", "forward", -1)
  if h == nil then
    for turns = 1, 3 do
      native_turtle.turnRight()
      local h2 = probe("forward", "back", 1)
      if h2 ~= nil then
        for _ = 1, turns do native_turtle.turnLeft() end
        h = (h2 - turns) % 4
        break
      end
      if turns == 3 then native_turtle.turnRight() end
    end
  end
  return x, y, z, h
end

-- taas.gps_fix(): re-fix position and heading (SPEC 11.6). Returns the new pose, or nil and a reason.
local function gps_fix()
  local x, y, z, h = gps_procedure()
  if not x then return nil, "no GPS fix" end
  if h == nil then
    if pose and not pose.heading_uncertain then
      h = pose.heading
    else
      return nil, "heading unknown: no free direction to step in"
    end
  end
  local before = copy_pose(pose)
  pose = make_pose(x, y, z, h, "gps")
  journal_write(nil)
  pose_changed()
  if before and (before.x ~= x or before.y ~= y or before.z ~= z or before.heading ~= h) then
    push_custom("taas_pose_correction", { { from = before, to = copy_pose(pose) }, n = 1 })
  end
  return copy_pose(pose)
end

---------------------------------------------------------------------------
-- Command environment (SPEC section 10)
---------------------------------------------------------------------------

local function inventory(detailed)
  detailed = detailed ~= false
  local out, tasks = {}, {}
  for slot = 1, 16 do
    if native_turtle.getItemCount(slot) > 0 then
      tasks[#tasks + 1] = function()
        local ok, d = pcall(native_turtle.getItemDetail, slot, detailed)
        if ok then out[slot] = d end
      end
    end
  end
  if #tasks > 0 then parallel.waitForAll(table.unpack(tasks)) end
  return array(out, 16)
end

local TAAS = {
  id = COMPUTER_ID,
  boot = BOOT,
  version = VERSION,
  emit = function(name, ...)
    if type(name) ~= "string" then error("bad argument #1 to 'emit' (string expected)", 2) end
    push_custom(name, table.pack(...))
  end,
  inventory = inventory,
  encode = encode,
  pose = function() return copy_pose(pose) end,
  gps_fix = gps_fix,
}

local ENV

local function reset_env()
  ENV = setmetatable({ taas = TAAS, turtle = tracked_turtle }, { __index = PROGRAM_ENV })
end
reset_env()

local function compile(src, chunkname)
  if type(src) ~= "string" or src == "" then return nil, "empty source" end
  local fn = load("return " .. src, "=" .. chunkname, "t", ENV)
  if fn then return fn end
  local fn2, err = load(src, "=" .. chunkname, "t", ENV)
  if fn2 then return fn2 end
  return nil, err
end

---------------------------------------------------------------------------
-- Workers (SPEC section 5)
---------------------------------------------------------------------------

local workers = {} -- started, unfinished workers in start order
local by_id = {}   -- id -> worker (running and queued)
local queues = {}  -- name -> { busy = worker | nil, pending = { ... } }
local NO_EVENT = { n = 0 }

local finish

local function step(w, ev)
  local res = table.pack(coroutine.resume(w.co, table.unpack(ev, 1, ev.n)))
  if w.done then return end
  if not res[1] then
    local message = tostring(res[2])
    local tb = debug and debug.traceback and debug.traceback(w.co, message) or message
    finish(w, false, { kind = "runtime", message = message }, tb)
  elseif coroutine.status(w.co) == "dead" then
    finish(w, true, pack_from(1, table.unpack(res, 1, res.n)))
  else
    w.filter = res[2]
  end
end

local function start(w)
  w.co = coroutine.create(w.fn)
  w.started = now_ms()
  if w.timeout then w.deadline = w.started + w.timeout * 1000 end
  workers[#workers + 1] = w
  step(w, NO_EVENT)
end

finish = function(w, ok, payload, tb)
  if w.done then return end
  w.done = true
  by_id[w.id] = nil
  w.finished = now_ms()
  flush_events()
  local cb_ok, cb_err = pcall(w.on_done, ok, payload, w, tb)
  if not cb_ok then
    counters.internal_errors = counters.internal_errors + 1
    print(("Reply for %s failed: %s"):format(tostring(w.id), tostring(cb_err)))
  end
  local q = w.queue and queues[w.queue]
  if q and q.busy == w then
    q.busy = nil
    while #q.pending > 0 do
      local nxt = table.remove(q.pending, 1)
      if not nxt.done then
        q.busy = nxt
        start(nxt)
        break
      end
    end
  end
end

-- Returns false if the id is already in use (the caller replies duplicate_id).
local function submit(w)
  if by_id[w.id] then return false end
  by_id[w.id] = w
  if w.queue then
    local q = queues[w.queue]
    if not q then
      q = { pending = {} }
      queues[w.queue] = q
    end
    if q.busy then
      q.pending[#q.pending + 1] = w
      return true
    end
    q.busy = w
  end
  start(w)
  return true
end

local function abort(w, kind)
  w.aborted = kind
  finish(w, false, { kind = kind, message = kind })
end

local function elapsed(w)
  if not w or not w.started then return 0 end
  return (w.finished or now_ms()) - w.started
end

---------------------------------------------------------------------------
-- Handlers (SPEC section 3.3)
---------------------------------------------------------------------------

-- Every result flushes buffered events first, so events always precede the result they caused.
local function reply(id, fields)
  fields.type = "result"
  fields.id = id
  fields.pose = copy_pose(pose) or NULL
  flush_events()
  send(fields)
end

local function reply_ok(id, value)
  reply(id, { ok = true, n = 1, values = array({ value }, 1), ms = 0 })
end

local function reply_error(id, kind, message, extra)
  local fields = extra or {}
  fields.ok = false
  fields.error = { kind = kind, message = tostring(message) }
  fields.ms = fields.ms or 0
  reply(id, fields)
end

local function valid_id(id)
  return type(id) == "string" and #id >= 1 and #id <= 64
end

local function check_common(msg)
  if msg.timeout ~= nil and (type(msg.timeout) ~= "number" or msg.timeout <= 0) then
    return "timeout must be a number > 0"
  end
  if msg.queue ~= nil and (type(msg.queue) ~= "string" or msg.queue == "") then
    return "queue must be a non-empty string"
  end
  return nil
end

local handlers = {}

function handlers.exec(msg)
  local id = msg.id
  local bad = check_common(msg)
  if bad then return reply_error(id, "bad_request", bad) end
  if type(msg.src) ~= "string" or msg.src == "" then return reply_error(id, "bad_request", "src must be a non-empty string") end
  local fn, err = compile(msg.src, id)
  if not fn then return reply_error(id, "compile", err) end
  if by_id[id] then return reply_error(id, "duplicate_id", "a request with this id is running or queued") end
  submit({
    id = id, fn = fn, timeout = msg.timeout, queue = msg.queue,
    on_done = function(ok, payload, w, tb)
      if ok then
        reply(id, { ok = true, n = payload.n, values = array(payload), ms = elapsed(w) })
      else
        reply(id, {
          ok = false, ms = elapsed(w),
          error = { kind = payload.kind, message = payload.message, traceback = tb },
        })
      end
    end,
  })
end

function handlers.batch(msg)
  local id, steps = msg.id, msg.steps
  local bad = check_common(msg)
  if bad then return reply_error(id, "bad_request", bad) end
  if type(steps) ~= "table" or #steps == 0 or #steps > MAX_BATCH_STEPS then
    return reply_error(id, "bad_request", ("steps must be a list of 1..%d strings"):format(MAX_BATCH_STEPS))
  end
  for i = 1, #steps do
    if type(steps[i]) ~= "string" or steps[i] == "" then
      return reply_error(id, "bad_request", ("step %d is not a non-empty string"):format(i))
    end
  end
  if by_id[id] then return reply_error(id, "duplicate_id", "a request with this id is running or queued") end
  local fns = {}
  for i = 1, #steps do
    local fn, err = compile(steps[i], ("%s#%d"):format(id, i))
    if not fn then
      return reply(id, { ok = false, ms = 0, error = { kind = "compile", message = tostring(err), step = i } })
    end
    fns[i] = fn
  end
  local stop_on_error = msg.stop_on_error ~= false
  local stop_on_false = msg.stop_on_false == true
  local results = {}
  submit({
    id = id, timeout = msg.timeout, queue = msg.queue,
    fn = function()
      for i = 1, #fns do
        local r = table.pack(pcall(fns[i]))
        if r[1] then
          local vals = pack_from(1, table.unpack(r, 1, r.n))
          results[i] = { ok = true, n = vals.n, values = array(vals) }
          if stop_on_false and r[2] == false then break end
        else
          results[i] = { ok = false, error = { kind = "runtime", message = tostring(r[2]) } }
          if stop_on_error then break end
        end
      end
    end,
    on_done = function(ok, payload, w, tb)
      local fields = {
        ok = ok, ms = elapsed(w), completed = #results, total = #fns, steps = array(results, #results),
      }
      if ok then
        fields.n, fields.values = 0, array({}, 0)
      else
        fields.error = { kind = payload.kind, message = payload.message, traceback = tb }
      end
      reply(id, fields)
    end,
  })
end

function handlers.abort(msg)
  local has_target, has_all = msg.target ~= nil, msg.all == true
  if has_target == has_all then
    if valid_id(msg.id) then return reply_error(msg.id, "bad_request", "give exactly one of `target` or `all: true`") end
    counters.bad_messages = counters.bad_messages + 1
    return
  end
  local hit = {}
  if has_all then
    for _, w in pairs(by_id) do hit[#hit + 1] = w end
    table.sort(hit, function(a, b) return tostring(a.id) < tostring(b.id) end)
  elseif by_id[msg.target] then
    hit[1] = by_id[msg.target]
  end
  local ids = {}
  for _, w in ipairs(hit) do
    ids[#ids + 1] = w.id
    abort(w, "aborted")
  end
  if valid_id(msg.id) then
    reply(msg.id, {
      ok = true, n = 1, values = array({ array(ids) }, 1), ms = 0,
      note = #ids > 0 and "a turtle action already in flight (one move or dig) still completes in game" or nil,
    })
  end
end

local function effective_config()
  return {
    events = {
      enabled = event_cfg.enabled, allow = sorted_keys(event_cfg.allow) or NULL, deny = sorted_keys(event_cfg.deny),
    },
    max_message = max_message,
  }
end

function handlers.config(msg)
  local e = msg.events
  if e ~= nil and type(e) ~= "table" then return reply_error(msg.id, "bad_request", "events must be an object") end
  if msg.max_message ~= nil and (type(msg.max_message) ~= "number" or msg.max_message < 4096) then
    return reply_error(msg.id, "bad_request", "max_message must be a number >= 4096")
  end
  if e then
    if e.enabled ~= nil then event_cfg.enabled = e.enabled == true end
    if e.allow == false then
      event_cfg.allow = nil
    elseif type(e.allow) == "table" then
      event_cfg.allow = set_of(e.allow)
    end
    if type(e.deny) == "table" then event_cfg.deny = set_of(e.deny) end
  end
  if msg.max_message then max_message = math.floor(msg.max_message) end
  if valid_id(msg.id) then reply_ok(msg.id, effective_config()) end
end

local function status_value()
  local running, queued = {}, {}
  for _, w in ipairs(workers) do
    if not w.done then
      running[#running + 1] = { id = w.id, queue = w.queue, ms = elapsed(w), waiting_for = w.filter }
    end
  end
  local names = {}
  for name in pairs(queues) do names[#names + 1] = name end
  table.sort(names)
  for _, name in ipairs(names) do
    for _, w in ipairs(queues[name].pending) do
      if not w.done then queued[#queued + 1] = { id = w.id, queue = name } end
    end
  end
  local cfg = effective_config()
  return {
    firmware = VERSION, protocol = PROTOCOL, boot = BOOT, uptime_ms = now_ms() - boot_ms,
    label = os.getComputerLabel() or NULL,
    fuel = native_turtle and native_turtle.getFuelLevel() or nil,
    fuel_limit = native_turtle and native_turtle.getFuelLimit() or nil,
    running = array(running), queued = array(queued),
    outbox = #outbox, outbox_dropped = outbox_dropped,
    events_buffered = #event_buffer, events_dropped = events_dropped,
    bad_messages = counters.bad_messages, internal_errors = counters.internal_errors,
    max_message = max_message, events = cfg.events,
  }
end

function handlers.status(msg)
  reply_ok(msg.id, status_value())
end

function handlers.reset_env(msg)
  reset_env()
  if valid_id(msg.id) then reply_ok(msg.id, true) end
end

function handlers.ping(msg)
  reply_ok(msg.id, now_ms())
end

local startup -- the startup coroutine (GPS, then the manual prompt), if still running

local function is_int(v)
  return type(v) == "number" and v == math.floor(v) and v == v and v ~= math.huge and v ~= -math.huge
end

function handlers.set_pose(msg)
  if not (is_int(msg.x) and is_int(msg.y) and is_int(msg.z) and is_int(msg.heading) and msg.heading >= 0 and msg.heading <= 3) then
    if valid_id(msg.id) then return reply_error(msg.id, "bad_request", "x, y, z must be integers and heading 0..3") end
    counters.bad_messages = counters.bad_messages + 1
    return
  end
  pose = make_pose(msg.x, msg.y, msg.z, msg.heading, "server")
  journal_write(nil)
  pose_changed()
  if startup then
    startup = nil
    print("")
    print("Pose set by the server.")
  end
  if valid_id(msg.id) then reply_ok(msg.id, copy_pose(pose)) end
end

local NEEDS_ID = { exec = true, batch = true, status = true, ping = true }

local handle_message

-- Incoming chunk assemblies: chunk_of -> { total, parts, received, bytes, started }
local assemblies = {}

local function drop_assembly(cid, reason)
  assemblies[cid] = nil
  if valid_id(cid) and cid:sub(1, 2) ~= "c_" then
    reply_error(cid, "bad_request", reason)
  else
    counters.bad_messages = counters.bad_messages + 1
  end
end

function handlers.chunk(msg)
  local cid, seq, total, data = msg.chunk_of, msg.seq, msg.total, msg.data
  if type(cid) ~= "string" or not is_int(seq) or not is_int(total) or type(data) ~= "string"
      or total < 1 or seq < 1 or seq > total then
    counters.bad_messages = counters.bad_messages + 1
    return
  end
  local a = assemblies[cid]
  if not a then
    a = { total = total, parts = {}, received = 0, bytes = 0, started = now_ms() }
    assemblies[cid] = a
  end
  if a.total ~= total then return drop_assembly(cid, "chunk total changed") end
  if not a.parts[seq] then
    a.parts[seq] = data
    a.received = a.received + 1
    a.bytes = a.bytes + #data
  end
  if a.bytes > MAX_ASSEMBLED_BYTES then return drop_assembly(cid, "chunked message too large") end
  if a.received == a.total then
    assemblies[cid] = nil
    handle_message(table.concat(a.parts, "", 1, a.total))
  end
end

handle_message = function(raw)
  local ok, msg = pcall(textutils.unserializeJSON, raw)
  if not ok or type(msg) ~= "table" then
    counters.bad_messages = counters.bad_messages + 1
    return
  end
  local kind = msg.type
  local handler = type(kind) == "string" and handlers[kind] or nil
  if not handler then
    if valid_id(msg.id) then return reply_error(msg.id, "bad_request", "unknown message type: " .. tostring(kind)) end
    counters.bad_messages = counters.bad_messages + 1
    return
  end
  if NEEDS_ID[kind] and not valid_id(msg.id) then
    counters.bad_messages = counters.bad_messages + 1
    return
  end
  local hok, err = pcall(handler, msg)
  if not hok then
    counters.internal_errors = counters.internal_errors + 1
    print(("Handler %s failed: %s"):format(kind, tostring(err)))
    if valid_id(msg.id) then reply_error(msg.id, "internal", err) end
  end
end

---------------------------------------------------------------------------
-- Housekeeping and connection events (SPEC sections 8.1, 8.2)
---------------------------------------------------------------------------

local function send_hello(handle)
  local running, queued = {}, {}
  for _, w in ipairs(workers) do
    if not w.done then running[#running + 1] = w.id end
  end
  for _, q in pairs(queues) do
    for _, w in ipairs(q.pending) do
      if not w.done then queued[#queued + 1] = w.id end
    end
  end
  local hello = encode({
    type = "hello", computer_id = COMPUTER_ID, boot = BOOT, firmware = VERSION, protocol = PROTOCOL,
    label = os.getComputerLabel() or NULL, pose = copy_pose(pose) or NULL, running = array(running), queued = array(queued),
    max_message = max_message, outbox_dropped = outbox_dropped,
  })
  local ok, err = pcall(handle.send, hello)
  if ok then
    outbox_dropped = 0
    last_send = now_ms()
  end
  return ok, err
end

local function on_connected(handle)
  conn.ws, conn.state, conn.attempt = handle, "connected", 0
  print("Connected.")
  local ok, err = send_hello(handle)
  if not ok then return drop_connection("hello failed: " .. tostring(err)) end
  drain()
end

local function housekeeping()
  local now = now_ms()
  local expired = {}
  for _, w in ipairs(workers) do
    if not w.done and w.deadline and now >= w.deadline then expired[#expired + 1] = w end
  end
  for _, w in ipairs(expired) do abort(w, "timeout") end
  for cid, a in pairs(assemblies) do
    if now - a.started > CHUNK_ASSEMBLY_TIMEOUT_MS then drop_assembly(cid, "chunk assembly timed out") end
  end
  if conn.state == "connecting" and now - conn.connect_started > (CONNECT_TIMEOUT_S + 15) * 1000 then
    conn.state = "disconnected"
    print("Connection attempt timed out.")
    schedule_reconnect()
  end
  if conn.state == "connected" and now - last_send >= HEARTBEAT_MS then
    local running = 0
    for _, w in ipairs(workers) do
      if not w.done then running = running + 1 end
    end
    send({
      type = "heartbeat", t = now, fuel = native_turtle and native_turtle.getFuelLevel() or nil,
      running = running, pose = copy_pose(pose) or NULL,
    })
  end
end

-- Handles the firmware's own events. Returns true if `ev` was internal.
local function handle_internal(ev)
  local name = ev[1]
  if name == "timer" then
    if ev[2] == timers.housekeeping then
      timers.housekeeping = os.startTimer(HOUSEKEEPING_S)
      housekeeping()
      return true
    elseif ev[2] == timers.flush then
      timers.flush = nil
      flush_events()
      return true
    elseif ev[2] == timers.reconnect then
      timers.reconnect = nil
      connect()
      return true
    end
    return false
  end
  if ev[2] ~= URL then return false end
  if name == "websocket_message" then
    if conn.state == "connected" then handle_message(ev[3]) end
    return true
  elseif name == "websocket_success" then
    if conn.state == "connecting" then on_connected(ev[3]) else pcall(ev[3].close) end
    return true
  elseif name == "websocket_failure" then
    if conn.state == "connecting" then
      conn.state = "disconnected"
      print(("Connection failed: %s"):format(tostring(ev[3])))
      schedule_reconnect()
    end
    return true
  elseif name == "websocket_closed" then
    if conn.state == "connected" then
      conn.ws, conn.state = nil, "disconnected"
      print(("Connection closed: %s"):format(tostring(ev[3] or "no reason")))
      schedule_reconnect()
    end
    return true
  end
  return false
end

---------------------------------------------------------------------------
-- Startup (SPEC section 11.3)
---------------------------------------------------------------------------

local function prompt_pose(x, y, z)
  while true do
    if x then
      write(("Position %d %d %d from GPS. Heading (n/e/s/w): "):format(x, y, z))
      local line = read()
      local h = HEADING_NAMES[string.lower(line or "")]
      if h then return x, y, z, h end
    else
      write("Pose? x y z heading (n/e/s/w): ")
      local line = read() or ""
      local px, py, pz, ph = line:match("^%s*(-?%d+)%s+(-?%d+)%s+(-?%d+)%s+(%a+)%s*$")
      local h = ph and HEADING_NAMES[string.lower(ph)]
      if px and h then return tonumber(px), tonumber(py), tonumber(pz), h end
    end
    print("Not understood, try again (example: 120 64 -35 n).")
  end
end

local function startup_body()
  local x, y, z, h = gps_procedure()
  if x and h then
    pose = make_pose(x, y, z, h, "gps")
    journal_write(nil)
    pose_changed()
    print(("Pose from GPS: %d %d %d heading %d"):format(x, y, z, h))
    return
  end
  local px, py, pz, ph = prompt_pose(x, y, z)
  pose = make_pose(px, py, pz, ph, "manual")
  journal_write(nil)
  pose_changed()
  print("Pose set.")
end

local function step_startup(ev)
  if not startup or (startup.filter ~= nil and startup.filter ~= ev[1]) then return end
  local ok, filter = coroutine.resume(startup.co, table.unpack(ev, 1, ev.n))
  if not startup then return end -- cancelled by set_pose while running
  if not ok then
    print("Startup failed: " .. tostring(filter))
    startup = nil
  elseif coroutine.status(startup.co) == "dead" then
    startup = nil
  else
    startup.filter = filter
  end
end

---------------------------------------------------------------------------
-- Main loop (SPEC section 4)
---------------------------------------------------------------------------

local function handle_event(ev)
  local snapshot = {}
  for i = 1, #workers do snapshot[i] = workers[i] end
  local startup_before = startup
  if not handle_internal(ev) and forwardable(ev[1]) then
    push_event(ev[1], pack_from(1, table.unpack(ev, 1, ev.n)))
  end
  for i = 1, #snapshot do
    local w = snapshot[i]
    if not w.done and (w.filter == nil or w.filter == ev[1]) then step(w, ev) end
  end
  if startup and startup == startup_before then step_startup(ev) end
  local alive = {}
  for i = 1, #workers do
    if not workers[i].done then alive[#alive + 1] = workers[i] end
  end
  workers = alive
end

local function shutdown()
  flush_events()
  local all = {}
  for _, w in pairs(by_id) do all[#all + 1] = w end
  for _, w in ipairs(all) do abort(w, "aborted") end
  if conn.ws then pcall(conn.ws.close) end
  conn.ws, conn.state = nil, "disconnected"
  print("Terminated.")
end

local function main()
  print(("Kinsky Turtle firmware %s, computer %d"):format(VERSION, COMPUTER_ID))
  if native_turtle then
    pose = recover_from_journal()
    if pose then
      journal_write(nil)
      print(("Pose from journal: %d %d %d heading %d%s"):format(
        pose.x, pose.y, pose.z, pose.heading, (pose.uncertain or pose.heading_uncertain) and " (uncertain)" or ""))
    else
      startup = { co = coroutine.create(startup_body), filter = nil }
    end
  end
  timers.housekeeping = os.startTimer(HOUSEKEEPING_S)
  connect()
  if startup then step_startup(NO_EVENT) end
  while true do
    local ev = table.pack(os.pullEventRaw())
    if ev[1] == "terminate" then
      shutdown()
      return
    end
    local ok, err = pcall(handle_event, ev)
    if not ok then
      counters.internal_errors = counters.internal_errors + 1
      print("Internal error: " .. tostring(err))
    end
  end
end

main()
