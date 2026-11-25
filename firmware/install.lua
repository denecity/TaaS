-- TaaS turtle installer.
--
-- Served by TaaS at /firmware/install.lua with the server's address filled in, so on a turtle:
--   wget run https://<your-taas-host>/firmware/install.lua [token]
-- Run from a plain copy, pass the address yourself:
--   install https://<your-taas-host> [token]
--
-- It downloads the firmware, makes it the startup program, stores the websocket URL (and the optional token) in
-- settings, and reboots.

local PUBLIC_URL = "{{PUBLIC_URL}}"
local WS_URL = "{{WS_URL}}"

local args = { ... }

if PUBLIC_URL:find("{{", 1, true) then
  PUBLIC_URL = table.remove(args, 1)
  if not PUBLIC_URL then
    printError("Usage: install <taas url> [token]")
    return
  end
  PUBLIC_URL = PUBLIC_URL:gsub("/+$", "")
  WS_URL = PUBLIC_URL:gsub("^http", "ws") .. "/ws/turtle"
end
local token = args[1]

if not turtle then
  printError("This is not a turtle. TaaS only runs on turtles.")
  return
end
if not http then
  printError("HTTP is disabled. Enable it in the CC: Tweaked server config.")
  return
end

local function download(url)
  local res, err = http.get(url, nil, true)
  if not res then error(("Download of %s failed: %s"):format(url, tostring(err)), 0) end
  local body = res.readAll()
  res.close()
  return body
end

print("Downloading firmware from " .. PUBLIC_URL)
local firmware = download(PUBLIC_URL .. "/firmware/kinsky_turtle.lua")
local ok_compile, compile_err = load(firmware, "kinsky_turtle", "t", {})
if not ok_compile then error("Downloaded firmware does not compile: " .. tostring(compile_err), 0) end

local function write_file(path, text)
  local f = assert(fs.open(path, "wb"))
  f.write(text)
  f.close()
end

write_file("/kinsky_turtle.lua", firmware)
write_file("/startup.lua", 'shell.run("/kinsky_turtle.lua")\n')

settings.set("taas.url", WS_URL)
if token and token ~= "" then settings.set("taas.token", token) end
settings.save()

if not os.getComputerLabel() then os.setComputerLabel(tostring(os.getComputerID())) end

print("Installed. Websocket: " .. WS_URL)
print("Rebooting in 2 seconds...")
sleep(2)
os.reboot()
