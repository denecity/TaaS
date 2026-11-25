-- A small CC: Tweaked emulator for testing the turtle firmware under Lua 5.2 (lupa).
--
-- It provides what the firmware and the vendored ROM files (textutils, parallel) touch: os (timers, events,
-- epoch), fs (in memory, persistent across reboots), settings, http.websocketAsync with a scripted server end,
-- gps, a turtle in a tiny block world, term/print/read. Time is virtual: it jumps to the next scheduled callback
-- whenever no event is queued. One game tick is 50 ms.

local H = {}

local TICK = 50

H.rom = {}              -- "rom/..." -> source, filled from Python
H.disk = {}             -- path (no leading slash) -> contents; survives reboots
H.dirs = {}
H.settings = {}
H.output = {}           -- printed lines
H.partial = ""          -- text written without a newline yet
H.sent = {}             -- every message the firmware sent over any websocket, in order
H.connects = {}         -- websocketAsync calls: {url, headers, legacy, t}
H.ws_mode = "auto"      -- auto | fail | hang
H.ws_legacy = false     -- emulate CC before 1.105 (table form throws)
H.max_ws_message = 131072
H.gps = false
H.label = nil
H.computer_id = 7
H.now = 1700000000000
H.exited = false
H.crash = nil

H.world = {
  x = 0, y = 64, z = 0, heading = 0,
  fuel = 1000, fuel_limit = 100000,
  blocks = {},          -- "x,y,z" -> block name
  slots = {},           -- slot -> {name, count}
  moves = 0,
  busy_until = 0,
  selected = 1,
  equipment = {},       -- left/right -> item name
}

-- Peripherals by name: { type = "geo_scanner", methods = { scanBlocks = function(r) ... end } }
H.peripherals = {}

local seq = 0
local callbacks = {}
local events = {}
local G, co, filter
local socket = nil      -- the current server-side socket record

local function schedule(delay_ms, fn)
  seq = seq + 1
  local item = { due = H.now + math.max(0, delay_ms), seq = seq, fn = fn }
  callbacks[#callbacks + 1] = item
  return item
end
H.schedule = schedule

local function queue_event(...)
  events[#events + 1] = table.pack(...)
end
H.queue_event = queue_event

local function ticks(seconds)
  return math.max(1, math.ceil(seconds * 20 - 1e-9)) * TICK
end

local function next_tick_delay()
  return (math.floor(H.now / TICK) + 1) * TICK - H.now
end

---------------------------------------------------------------------------
-- The block world
---------------------------------------------------------------------------

local W = H.world
local DELTA = { [0] = { 0, -1 }, [1] = { 1, 0 }, [2] = { 0, 1 }, [3] = { -1, 0 } }

local function key(x, y, z) return x .. "," .. y .. "," .. z end

function H.set_block(x, y, z, name) W.blocks[key(x, y, z)] = name end

local function target(dir)
  if dir == "up" then return W.x, W.y + 1, W.z end
  if dir == "down" then return W.x, W.y - 1, W.z end
  local d = DELTA[W.heading]
  if dir == "back" then return W.x - d[1], W.y, W.z - d[2] end
  return W.x + d[1], W.y, W.z + d[2]
end

local function add_item(name)
  for slot = 1, 16 do
    local s = W.slots[slot]
    if s and s.name == name and s.count < 64 then
      s.count = s.count + 1
      return true
    end
  end
  for slot = 1, 16 do
    if not W.slots[slot] then
      W.slots[slot] = { name = name, count = 1 }
      return true
    end
  end
  return false
end

local cmd_seq = 0
-- Runs a turtle command like CC does: queued on the main thread, answered with a turtle_response event.
local function action(duration, fn)
  cmd_seq = cmd_seq + 1
  local id = cmd_seq
  local start = math.max(H.now, W.busy_until)
  W.busy_until = start + duration
  schedule(W.busy_until - H.now, function()
    local ok, err = fn()
    queue_event("turtle_response", id, ok, err)
  end)
  while true do
    local ev = table.pack(G.os.pullEvent("turtle_response"))
    if ev[2] == id then
      if ev[3] then return true end
      return false, ev[4]
    end
  end
end

local function move(dir)
  return action(8 * TICK, function()
    if W.fuel ~= "unlimited" and W.fuel < 1 then return false, "Out of fuel" end
    local x, y, z = target(dir)
    if W.blocks[key(x, y, z)] then return false, "Movement obstructed" end
    W.x, W.y, W.z = x, y, z
    if W.fuel ~= "unlimited" then W.fuel = W.fuel - 1 end
    W.moves = W.moves + 1
    return true
  end)
end

local function turn(delta)
  return action(8 * TICK, function()
    W.heading = (W.heading + delta) % 4
    return true
  end)
end

local function dig(dir)
  return action(TICK, function()
    local x, y, z = target(dir)
    local name = W.blocks[key(x, y, z)]
    if not name then return false, "Nothing to dig here" end
    W.blocks[key(x, y, z)] = nil
    add_item(name)
    queue_event("turtle_inventory")
    return true
  end)
end

local FUEL_VALUES = { ["minecraft:coal"] = 80, ["minecraft:charcoal"] = 80, ["minecraft:coal_block"] = 800 }

local function place(dir)
  return action(TICK, function()
    local s = W.slots[W.selected]
    if not s then return false, "No items to place" end
    local x, y, z = target(dir)
    if W.blocks[key(x, y, z)] then return false, "Cannot place block here" end
    W.blocks[key(x, y, z)] = s.name
    s.count = s.count - 1
    if s.count == 0 then W.slots[W.selected] = nil end
    queue_event("turtle_inventory")
    return true
  end)
end

local function inspect(dir)
  local x, y, z = target(dir)
  local name = W.blocks[key(x, y, z)]
  if not name then return false, "No block to inspect" end
  return true, { name = name, state = {}, tags = { ["minecraft:mineable/pickaxe"] = true } }
end

local function make_turtle()
  local t = {}
  t.place = function() return place("forward") end
  t.placeUp = function() return place("up") end
  t.placeDown = function() return place("down") end
  t.inspect = function() return inspect("forward") end
  t.inspectUp = function() return inspect("up") end
  t.inspectDown = function() return inspect("down") end
  t.detectUp = function() local x, y, z = target("up") return W.blocks[key(x, y, z)] ~= nil end
  t.detectDown = function() local x, y, z = target("down") return W.blocks[key(x, y, z)] ~= nil end
  t.select = function(slot)
    if type(slot) ~= "number" or slot < 1 or slot > 16 then error("Slot out of range", 2) end
    W.selected = slot
    return true
  end
  t.getSelectedSlot = function() return W.selected end
  t.getItemSpace = function(slot)
    local s = W.slots[slot or W.selected]
    return s and (64 - s.count) or 64
  end
  t.transferTo = function(to, count)
    local from = W.slots[W.selected]
    if not from then return false end
    local n = math.min(count or from.count, from.count)
    local dst = W.slots[to]
    if dst and dst.name ~= from.name then return false end
    if not dst then dst = { name = from.name, count = 0 } W.slots[to] = dst end
    n = math.min(n, 64 - dst.count)
    dst.count, from.count = dst.count + n, from.count - n
    if from.count == 0 then W.slots[W.selected] = nil end
    return true
  end
  t.drop = function(count)
    return action(TICK, function()
      local s = W.slots[W.selected]
      if not s then return false, "No items to drop" end
      local n = math.min(count or s.count, s.count)
      s.count = s.count - n
      if s.count == 0 then W.slots[W.selected] = nil end
      queue_event("turtle_inventory")
      return true
    end)
  end
  t.refuel = function(count)
    local s = W.slots[W.selected]
    if not s or not FUEL_VALUES[s.name] then return false, "Items not combustible" end
    local n = math.min(count or s.count, s.count)
    if W.fuel ~= "unlimited" then W.fuel = W.fuel + n * FUEL_VALUES[s.name] end
    s.count = s.count - n
    if s.count == 0 then W.slots[W.selected] = nil end
    return true
  end
  t.getEquippedLeft = function()
    local n = W.equipment.left
    return n and { name = n, count = 1 } or nil
  end
  t.getEquippedRight = function()
    local n = W.equipment.right
    return n and { name = n, count = 1 } or nil
  end
  t.forward = function() return move("forward") end
  t.back = function() return move("back") end
  t.up = function() return move("up") end
  t.down = function() return move("down") end
  t.turnLeft = function() return turn(3) end
  t.turnRight = function() return turn(1) end
  t.dig = function() return dig("forward") end
  t.digUp = function() return dig("up") end
  t.digDown = function() return dig("down") end
  t.detect = function() local x, y, z = target("forward") return W.blocks[key(x, y, z)] ~= nil end
  t.getFuelLevel = function() return W.fuel end
  t.getFuelLimit = function() return W.fuel_limit end
  t.getItemCount = function(slot)
    local s = W.slots[slot or W.selected]
    return s and s.count or 0
  end
  t.getItemDetail = function(slot, detailed)
    local function detail()
      local s = W.slots[slot or W.selected]
      if not s then return nil end
      local d = { name = s.name, count = s.count }
      if detailed then d.displayName, d.maxCount, d.tags = s.name, 64, {} end
      return d
    end
    if not detailed then return detail() end
    -- Detailed item info is a main-thread task: it completes at the next tick (P10).
    cmd_seq = cmd_seq + 1
    local id = cmd_seq
    schedule(next_tick_delay(), function() queue_event("task_complete", id, true, detail()) end)
    while true do
      local ev = table.pack(G.os.pullEvent("task_complete"))
      if ev[2] == id then return ev[4] end
    end
  end
  return t
end

---------------------------------------------------------------------------
-- Filesystem
---------------------------------------------------------------------------

local function norm(path)
  path = tostring(path):gsub("\\", "/"):gsub("^/+", ""):gsub("/+$", "")
  return path
end

local function make_fs()
  local fs = {}
  function fs.exists(p)
    p = norm(p)
    return p == "" or H.disk[p] ~= nil or H.dirs[p] ~= nil or H.rom[p] ~= nil
  end
  function fs.isDir(p) p = norm(p) return p == "" or H.dirs[p] ~= nil end
  function fs.makeDir(p) H.dirs[norm(p)] = true end
  function fs.delete(p) p = norm(p) H.disk[p] = nil H.dirs[p] = nil end
  function fs.move(a, b)
    a, b = norm(a), norm(b)
    if H.disk[b] ~= nil then error("/" .. b .. ": File exists", 2) end
    if H.disk[a] == nil then error("/" .. a .. ": No such file", 2) end
    H.disk[b], H.disk[a] = H.disk[a], nil
  end
  function fs.open(p, mode)
    p = norm(p)
    if mode == "r" or mode == "rb" then
      local text = H.disk[p] or H.rom[p]
      if text == nil then return nil, "/" .. p .. ": No such file" end
      local pos = 1
      return {
        readAll = function() local r = text:sub(pos) pos = #text + 1 return r end,
        readLine = function()
          if pos > #text then return nil end
          local e = text:find("\n", pos, true) or (#text + 1)
          local line = text:sub(pos, e - 1)
          pos = e + 1
          return line
        end,
        close = function() end,
      }
    elseif mode == "w" or mode == "wb" or mode == "a" then
      local buf = { mode == "a" and (H.disk[p] or "") or "" }
      return {
        write = function(s) buf[#buf + 1] = tostring(s) end,
        writeLine = function(s) buf[#buf + 1] = tostring(s) .. "\n" end,
        flush = function() H.disk[p] = table.concat(buf) end,
        close = function() H.disk[p] = table.concat(buf) end,
      }
    end
    error("unsupported mode " .. tostring(mode), 2)
  end
  return fs
end

---------------------------------------------------------------------------
-- Websocket (server end scripted from Python)
---------------------------------------------------------------------------

local function websocket_async(a, headers)
  local legacy = type(a) ~= "table"
  if H.ws_legacy and not legacy then error("bad argument #1 (string expected, got table)", 2) end
  local url = legacy and a or a.url
  H.connects[#H.connects + 1] = { url = url, headers = legacy and headers or a.headers, legacy = legacy, t = H.now }
  local mode = H.ws_mode
  if mode == "hang" then return true end
  schedule(TICK, function()
    if mode == "fail" then
      queue_event("websocket_failure", url, "Connection refused")
      return
    end
    local sock = { open = true, url = url }
    local handle = {
      send = function(msg)
        if not sock.open then error("attempt to use a closed file", 2) end
        if #msg > H.max_ws_message then error("Message is too large", 2) end
        H.sent[#H.sent + 1] = msg
        if H.on_send then H.on_send(msg) end
      end,
      close = function()
        if sock.open and H.on_firmware_close then H.on_firmware_close() end
        sock.open = false
      end,
      receive = function() error("receive is not supported by the harness", 2) end,
    }
    sock.handle = handle
    socket = sock
    if H.on_connect then H.on_connect(url) end
    queue_event("websocket_success", url, handle)
  end)
  return true
end

function H.server_send(msg)
  if not socket or not socket.open then error("no open socket") end
  queue_event("websocket_message", socket.url, msg, false)
end

function H.server_close()
  if not socket or not socket.open then return end
  socket.open = false
  queue_event("websocket_closed", socket.url, "Server closed", 1000)
end

-- The connection breaks without a close event: the firmware only notices when a send throws.
function H.server_drop()
  if socket then socket.open = false end
end

function H.socket_open() return socket ~= nil and socket.open end

---------------------------------------------------------------------------
-- The global environment
---------------------------------------------------------------------------

local function make_env()
  local env = {}
  for _, k in ipairs({
    "assert", "error", "getmetatable", "ipairs", "next", "pairs", "pcall", "rawequal", "rawget", "rawlen",
    "rawset", "select", "setmetatable", "tonumber", "tostring", "type", "xpcall", "string", "table", "math",
    "coroutine", "debug", "bit32", "_VERSION",
  }) do env[k] = _G[k] end
  env._G = env
  env._HOST = "ComputerCraft 1.116.0 (test harness)"
  env.load = function(x, name, mode, e) return load(x, name, mode, e or env) end

  local os_ = {}
  os_.epoch = function() return H.now end
  os_.clock = function() return H.now / 1000 end
  os_.time = function() return 0 end
  os_.day = function() return 0 end
  os_.version = function() return "CraftOS 1.9" end
  os_.getComputerID = function() return H.computer_id end
  os_.computerID = os_.getComputerID
  os_.getComputerLabel = function() return H.label end
  os_.computerLabel = os_.getComputerLabel
  os_.setComputerLabel = function(l) H.label = l end
  local timer_seq, live_timers = 0, {}
  os_.startTimer = function(s)
    timer_seq = timer_seq + 1
    local id = timer_seq
    live_timers[id] = schedule(ticks(s), function()
      if live_timers[id] then
        live_timers[id] = nil
        queue_event("timer", id)
      end
    end)
    return id
  end
  os_.cancelTimer = function(id) live_timers[id] = nil end
  os_.queueEvent = function(...) queue_event(...) end
  os_.pullEventRaw = function(f) return coroutine.yield(f) end
  os_.pullEvent = function(f)
    local ev = table.pack(coroutine.yield(f))
    if ev[1] == "terminate" then error("Terminated", 0) end
    return table.unpack(ev, 1, ev.n)
  end
  os_.sleep = function(s)
    local id = os_.startTimer(s or 0)
    repeat local _, p = os_.pullEvent("timer") until p == id
  end
  env.os = os_
  env.sleep = os_.sleep

  env.print = function(...)
    local parts = {}
    for i = 1, select("#", ...) do parts[i] = tostring((select(i, ...))) end
    H.output[#H.output + 1] = H.partial .. table.concat(parts, " ")
    H.partial = ""
    return 1
  end
  env.write = function(s) H.partial = H.partial .. tostring(s) return 1 end
  env.keys = { enter = 257 }
  env.read = function()
    local line = ""
    while true do
      local ev = table.pack(os_.pullEvent())
      if ev[1] == "char" or ev[1] == "paste" then
        line = line .. ev[2]
      elseif ev[1] == "key" and ev[2] == env.keys.enter then
        env.print(line)
        return line
      end
    end
  end
  env.term = {
    getSize = function() return 39, 13 end,
    getCursorPos = function() return 1, 1 end,
    setCursorPos = function() end,
    write = env.write,
    clear = function() end,
    clearLine = function() end,
    isColour = function() return false end,
    getTextColour = function() return 1 end,
    setTextColour = function() end,
  }
  env.term.current = function() return env.term end
  env.term.redirect = function(t) return t end

  env.fs = make_fs()
  env.loadfile = function(path, mode, e)
    local f, err = env.fs.open(path, "r")
    if not f then return nil, err end
    local text = f.readAll()
    f.close()
    return load(text, "@/" .. norm(path), mode, e or env)
  end
  env.dofile = function(path)
    local fn = assert(env.loadfile(path, nil, env))
    return fn()
  end

  env.settings = { get = function(k, d) local v = H.settings[k] if v == nil then return d end return v end }
  env.http = { websocketAsync = websocket_async }
  env.gps = {
    locate = function()
      if not H.gps then return nil end
      local id = os_.startTimer(0.05)
      repeat local _, p = os_.pullEvent("timer") until p == id
      return W.x + 1e-7, W.y - 1e-7, W.z + 1e-7
    end,
  }
  env.peripheral = {
    getNames = function()
      local names = {}
      for n in pairs(H.peripherals) do names[#names + 1] = n end
      table.sort(names)
      return names
    end,
    isPresent = function(n) return H.peripherals[n] ~= nil end,
    getType = function(n) local p = H.peripherals[n] return p and p.type end,
    getMethods = function(n)
      local p = H.peripherals[n]
      if not p then return nil end
      local m = {}
      for k in pairs(p.methods) do m[#m + 1] = k end
      table.sort(m)
      return m
    end,
    call = function(n, method, ...)
      local p = H.peripherals[n]
      if not p then error("No peripheral attached", 2) end
      local f = p.methods[method]
      if not f then error("No such method " .. tostring(method), 2) end
      return f(...)
    end,
    wrap = function() return nil end,
    find = function() return nil end,
  }
  env.turtle = make_turtle()

  local function load_api(path)
    local api_env = setmetatable({}, { __index = env })
    assert(env.loadfile(path, nil, api_env))()
    local api = {}
    for k, v in pairs(api_env) do api[k] = v end
    return api
  end
  env.textutils = load_api("rom/apis/textutils.lua")
  env.parallel = load_api("rom/apis/parallel.lua")
  return env
end

---------------------------------------------------------------------------
-- Running the firmware
---------------------------------------------------------------------------

local function resume(...)
  local res = table.pack(coroutine.resume(co, ...))
  if not res[1] then
    H.crash = tostring(res[2]) .. "\n" .. debug.traceback(co)
    H.exited = true
  elseif coroutine.status(co) == "dead" then
    H.exited = true
  else
    filter = res[2]
  end
end

-- Starts (or restarts, like a reboot) the firmware. Disk, settings, label and world persist.
function H.boot(source, ...)
  if socket then socket.open = false end
  socket = nil
  callbacks, events = {}, {}
  W.busy_until = 0
  H.exited, H.crash, filter = false, nil, nil
  G = make_env()
  H.G = G
  local program_env = setmetatable({ shell = {}, arg = { ... } }, { __index = G })
  local fn = assert(load(source, "@kinsky_turtle.lua", "t", program_env))
  co = coroutine.create(fn)
  resume(...)
end

local function deliver(ev)
  if H.exited then return end
  if filter == nil or filter == ev[1] or ev[1] == "terminate" then
    resume(table.unpack(ev, 1, ev.n))
  end
end

-- Processes one event or one scheduled callback. Returns false when nothing is left to do.
function H.step()
  if H.exited then return false end
  if #events > 0 then
    deliver(table.remove(events, 1))
    return true
  end
  local best
  for i = #callbacks, 1, -1 do
    local c = callbacks[i]
    if not best or c.due < callbacks[best].due or (c.due == callbacks[best].due and c.seq < callbacks[best].seq) then
      best = i
    end
  end
  if not best then return false end
  local c = table.remove(callbacks, best)
  if c.due > H.now then H.now = c.due end
  c.fn()
  return true
end

-- Runs everything due up to `t`, then sets the clock to `t`.
function H.run_to(t)
  while not H.exited do
    if #events > 0 then
      deliver(table.remove(events, 1))
    else
      local best
      for i = 1, #callbacks do
        if not best or callbacks[i].due < callbacks[best].due
            or (callbacks[i].due == callbacks[best].due and callbacks[i].seq < callbacks[best].seq) then
          best = i
        end
      end
      if not best or callbacks[best].due > t then break end
      local c = table.remove(callbacks, best)
      if c.due > H.now then H.now = c.due end
      c.fn()
    end
  end
  if t > H.now then H.now = t end
end

-- Time of the next scheduled callback, or nil. Queued events count as due now.
function H.next_due()
  if #events > 0 then return H.now end
  local best
  for i = 1, #callbacks do
    if not best or callbacks[i].due < best then best = callbacks[i].due end
  end
  return best
end

function H.type_line(s)
  queue_event("paste", s)
  queue_event("key", 257, false)
end

function H.output_text() return table.concat(H.output, "\n") .. "\n" .. H.partial end

function H.write_file(path, text) H.disk[norm(path)] = text end
function H.read_file(path) return H.disk[norm(path)] end

return H
