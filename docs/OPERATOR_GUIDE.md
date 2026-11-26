# Operator guide

How to install TaaS 2, feed it a mod pack, connect turtles and get work done. For what the system is and why, see [ARCHITECTURE.md](ARCHITECTURE.md).

## 1. Install

You need:
- [uv](https://docs.astral.sh/uv/getting-started/installation/) (it installs the right Python, 3.12)
- [Node 24](https://nodejs.org/) with npm
- a POSIX shell for `taas.sh`: any Linux or macOS shell, or Git Bash on Windows
- optional: Google Chrome (only for the frontend end-to-end test), `cloudflared` (only for a tunnel)

```sh
git clone <this repo> taas && cd taas
./taas.sh setup      # uv sync, npm ci, creates data/ and taas.toml
./taas.sh start      # builds the frontend if needed, starts the server in the background
```

Open `http://localhost:8000`. `./taas.sh` with no arguments opens a numbered menu with every command:

| Command | What it does |
|---|---|
| `setup` | Install dependencies, create `data/` and `taas.toml` |
| `dev` | Backend with auto-reload plus the Vite dev server (`:5173`) |
| `start` / `stop` / `restart` | Run the server in the background (pid in `data/`) |
| `status` | Process state, turtles online, active content snapshot |
| `logs` | Follow `data/logs/taas.jsonl`, coloured |
| `test` | pytest, extra arguments passed through |
| `check` | Every quality gate (`check --e2e` adds the Playwright smoke test) |
| `import` | Import mod-pack content from the client folder |
| `sim` | The simulator scenarios: `all`, `list`, a group (`mining`, `building`, `coordination`, `production`, `llm`) or part of a scenario name |
| `tunnel` | Start or stop `cloudflared` with `tunnel.yml` |
| `firmware` | Print the turtle install command |

## 2. Configure

`taas.toml` (copied from [`taas.toml.example`](../taas.toml.example)) holds the settings read at startup. Every key can also come from the environment: `TAAS_<SECTION>__<KEY>`, for example `TAAS_SERVER__PORT=9000`.

The one you must check is **`server.public_url`**: the address turtles use to reach the server. The firmware installer writes `<public_url>/ws/turtle` into each turtle (`http` becomes `ws`, `https` becomes `wss`).
- Same machine as the Minecraft server, or LAN: `http://<this machine's LAN IP>:8000`.
- Remote Minecraft server: expose TaaS through a tunnel. Put a `cloudflared` config in `tunnel.yml` at the repo root (ingress to `http://localhost:8000`; one port serves the UI, the API and both websockets), run `./taas.sh tunnel`, and set `public_url` to the tunnel's `https://` address.

ComputerCraft blocks HTTP to private addresses by default. For a LAN address, allow it in the server's `computercraft-server.toml` (`[[http.rules]]`).

Runtime settings (OpenRouter key and model, LLM step budget, simulation defaults) are edited on the **Settings** screen and stored in the database; they win over `taas.toml`.

There is no login. Run TaaS on a trusted network, or put it behind something that authenticates.

## 3. Mod-pack content

TaaS knows a pack's items, blocks, recipes, tags, loot, textures and quests by reading the client files.

1. Copy `mods/`, `config/`, `kubejs/` (and `defaultconfigs/`, `resourcepacks/` if the pack has them) from your instance into `client/`, or point `content.client_path` at the instance folder. Details: [`client/README.md`](../client/README.md). Nothing in `client/` is ever committed.
2. Run `./taas.sh import`, or **Settings → Content → Import client folder**. The first import downloads the official vanilla client jar for the pack's Minecraft version into `data/cache/` (vanilla models and textures come from it). A large pack takes a few minutes.
3. Read the import report (Settings): unknown recipe types, recipes that failed to parse, missing models. Unknown recipe types are listed but not planned with until a plugin handles them.

Every import is a **snapshot**. Switching the active snapshot (Settings) swaps content without a restart; the UI re-textures itself.

**Scripted packs (KubeJS):** recipes changed by scripts are only visible at runtime. Copy [`exporters/kubejs/taas_export.js`](../exporters/kubejs/taas_export.js) into the pack's `kubejs/server_scripts/`, load a world (or run `/taas_export`), copy the resulting `taas-export/` folder into `client/`, and import again. The exporter is not yet verified in game (IN_GAME_CHECKLIST C1).

## 4. Turtles

### Install the firmware
Run `./taas.sh firmware` (or open **Settings**) for the command, then on each turtle:

```
wget run http://<public_url>/firmware/install.lua
```

The installer downloads the firmware, writes the server address and sets it to start on boot. The turtle connects and appears on the **Fleet** screen under *Unassigned*.

Turtles need fuel, a pickaxe for digging, and a crafting table for crafting. A wireless or ender modem enables GPS. An Advanced Peripherals Geo Scanner enables `scan_first` mining. Capabilities are detected on connect.

### Pose
The server must know where each turtle is and which way it faces.
- **GPS:** with a modem and GPS hosts in range, the turtle fixes its position itself (and its heading by moving one block).
- **Manual:** Fleet → turtle → *Set pose*: x, y, z and heading (F3 screen: the block the turtle stands in, and the direction its front faces).

After that the firmware tracks every move. A turtle whose pose is unknown or uncertain (after a reboot mid-move) gets a health flag and is given no tasks until the pose is fixed.

### Swarms
A swarm is a group of turtles with its own goals, storage and policies. Create one on **Fleet → Swarm**, then drag turtles into its column. In the swarm's menu:
- **Edit and policies:** refuel thresholds, when to unload, junk dropping, dig policy (`never`, `if_needed`, `always`), retry attempts, and the LLM switches (below).
- **Containers:** register the chests the swarm uses. **storage** chests receive unloads, supply materials and are counted as stock; **fuel** chests are where `refuel` takes fuel. Give the position of the chest itself; the side is the face a turtle must use (`any`: whichever free cell is closest).

Every mining or production goal needs at least one storage chest.

## 5. Getting work done

Work is a **goal** that expands into a **task graph**. Goals start as **drafts**: you review the graph on the **Staging** screen, edit it if needed, and **Commit**. Only committed work is scheduled. Pause, resume and cancel work at goal level; retry, cancel and reassign at task level. The history dialog shows every version of a graph, and *Simulate* runs a dry run of the draft on a simulated world (the `sim.default_world` setting; `copy` copies the known world around the goal) and reports time, fuel and failures.

| I want to... | Do this |
|---|---|
| Mine out an area | **World** → *Select box* tool → click two corners (or type them) → *Create mine_region goal*. |
| Get items | **Items** → search (`@mod` filters by mod, `#tag` by tag) → item → *Obtain* tab → *Create goal*. The plan shows what is mined, crafted and smelted, and which machines are needed; the goal does it. |
| Build something | **Blueprints** → upload a `.schem`, `.nbt` or `.litematic` → map unknown blocks → *Place in World* → move, rotate and mirror the ghost → *Check placement* → *Plan the build*. The goal gathers materials, then builds bottom up. |
| Add a machine | **Machines** → *Build a machine* (a single-block machine is placed from storage; a multiblock is built from its structure blueprint), or *Register* one that is already there. |
| Follow quests | **Progression** → pick a chapter → a node → *Pursue* (a `pursue_node` goal: it obtains the items the quest asks for; other quest tasks stay with you). |
| Anything else | **Staging** → *Goal* → `custom`, and add tasks from the skill list by hand. |

What turtles may dig is decided by **block categories** (Registry screen): `protected`, `dangerous` and `container` blocks are never dug or walked through, `junk` is dropped while mining if the swarm's `drop_junk` policy is on, and `valuable`, `fuel` and `falling` mark ores, fuels and gravel-like blocks for the skills that care. Categories come from the active profile in `profiles/` (rules by name, tag or pattern); overrides set in the Registry screen are saved next to the profile. New blocks turtles find land in the *unknown* queue.

## 6. Watching it

- **Fleet:** live status, fuel, inventory, current task with progress, health flags. Turtle detail has the command log and a raw `exec` console (Lua, runs on the turtle).
- **World:** everything turtles have seen, in 3D, textured from the active snapshot, with turtles, reservations, task hints, machines and blueprint ghosts as layers.
- **Console:** logs filtered by level, turtle or task; LLM chat; simulation runs.
- `./taas.sh logs` and `./taas.sh status` from a terminal.

Tasks survive restarts: a skill checkpoints as it goes and resumes from its checkpoint after the server or a turtle restarts.

## 7. LLM features (optional)

Add an [OpenRouter](https://openrouter.ai/) API key on **Settings** and pick a model. Then:
- **Console → Chat:** ask about the fleet, the world or the pack. In *plan* mode the model drafts goals and graph edits; they arrive as drafts in Staging like any other.
- **Repair proposals:** when a task blocks, the model proposes a graph patch (Console lists them; apply or reject). The swarm policy `llm_repair_apply` applies them right away.
- **`llm_drive`:** a skill in which the model moves one turtle step by step. Allowed only where the swarm policy `llm_drive` is on, and limited by the step budget.

TaaS also serves an MCP endpoint at `/mcp` (streamable HTTP), so an MCP client (Claude Desktop, Claude Code, ...) can use the same tools.

## 8. Simulation

- **Simulated swarm:** Fleet → *Simulated swarm* starts turtles inside the server, in their own generated world (`taas:sim_N`), with a storage chest. Use it to try goals without a Minecraft server.
- **Dry run:** Staging → *Simulate* on any draft.
- **Scenarios:** `./taas.sh sim all` runs the whole-system scenarios (mining, building, coordination, production, LLM driving) headless.

## 9. Data and upgrades

Everything lives in `data/`: the SQLite database (`taas.sqlite`), content snapshots, the asset cache and logs. Back up `data/taas.sqlite` (with the server stopped) to keep the fleet, goals and world model. Migrations run on startup. After pulling a new version, run `./taas.sh setup` and `./taas.sh restart`.

## 10. Troubleshooting

| Symptom | Look at |
|---|---|
| Turtle never shows up | `public_url` (and the CC HTTP rules for LAN addresses); the turtle's screen shows the connection state. |
| Turtle online but gets no tasks | Health flags on its card: unknown pose, low fuel, stuck. Is it in a swarm? Is the goal committed? |
| Task blocked | Task inspector in Staging: the error and the last checkpoint. Retry, reassign, or edit the graph. |
| Items show initials instead of icons | No content snapshot, or the model or texture is missing (import report). |
| Content looks wrong | The import report; for scripted packs, the KubeJS export. |
