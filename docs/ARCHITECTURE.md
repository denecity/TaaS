# TaaS 2: architecture

Status: draft for review. It describes the target system. The v1 code in `TaaS_Legacy/` is a proof of concept. TaaS 2 is a complete rewrite at the repo root, built in one pass (section 18). `TaaS_Legacy/` is deleted once the rewrite is done.

Companion documents:
- [`firmware/SPEC.md`](../firmware/SPEC.md): turtle firmware v2 and the wire protocol.
- [`firmware/spec/`](../firmware/spec/README.md): CC: Tweaked and Advanced Peripherals reference docs.

---

## 1. Scope and assumptions

| Topic | Decision |
|---|---|
| Deployment | One TaaS instance per Minecraft server. Several independent **swarms** run inside it. |
| Users | Single operator. **No authentication.** Exposure to the internet is the operator's responsibility. |
| Scale | Tens of turtles, not thousands. Python is fast enough, and no distributed design is needed. |
| Game versions | Minecraft 1.21+ (including the 26.x line), current CC: Tweaked, current Advanced Peripherals. |
| Mod packs | Must work with arbitrary mod packs. Block and item knowledge is data, not code (section 11). |
| Backend | Python 3.12, managed with `uv`. FastAPI, asyncio, Pydantic v2, SQLite. One process serves everything on one port. |
| Operations | `./taas.sh` at the repo root: terminal menu and subcommands (setup, dev, start, stop, status, logs, tests, import, ...). |
| Mod-pack content | Read from the client files in `client/` (or a configured instance path), plus an optional runtime export for scripted packs (section 20). |
| Frontend | React + TypeScript + Vite, three.js through react-three-fiber, React Flow for graphs. |
| LLM | An MCP server for external agents, and OpenRouter (API key) for the built-in chat. |
| Positioning | GPS when it exists, otherwise a manual start position. The firmware owns the pose (section 10). |

Non-goals for now: procedural or algorithmic structure generation, authentication, several Minecraft servers per instance, storage-bridge logistics (AE2/RS), and Smart Glasses overlays. The last two are planned for and must not be designed out (section 16).

---

## 2. Core concepts

| Term | Meaning |
|---|---|
| **Turtle** | One CC turtle running firmware v2. Identified by its computer id. |
| **Swarm** | A named group of turtles with its own goals, task graphs and defaults (home, storage, fuel point, priority). Every turtle belongs to at most one swarm. |
| **Goal** | Something the operator wants, e.g. "mine region R" or "build blueprint B at P". A goal is expanded into a task graph. |
| **Task graph** | A DAG of **tasks** with dependencies. It is data: shown in the staging screen, editable by hand or by an LLM. |
| **Task** | One unit of work for **one** turtle, typically minutes long. The unit of assignment, abort, retry and display. Each task runs exactly one skill with parameters. |
| **Skill** | Python code that carries out a task step by step (loops, conditions, retries). Registered with a typed parameter schema. |
| **Driver** | The `TurtleAPI` a skill uses. Two implementations: **RealDriver** (firmware over websocket) and **SimDriver** (simulator). Skills can't tell them apart. |
| **World model** | The server's voxel map of everything turtles have observed, shared by all swarms. |
| **Reservation** | A claim by one turtle on specific blocks for a time window, so turtles don't collide or dig into each other's work. |
| **Block registry** | Every block and item the system has seen, with tags and classification. It is extended automatically. |
| **Mod-pack profile** | A data file that classifies blocks and items (valuable, junk, dangerous, fuel, protected, ...). |
| **Blueprint** | A grid of block states imported from a schematic file, which can be placed in the world as a build goal. |
| **Pose** | Position, heading and a confidence level. Owned by the firmware and mirrored by the server. |

**Task vs. skill, in one line:** the task graph decides *what* happens, *in which order* and *by whom*. A skill decides *how* a single task is done. Anything that needs to be assigned, aborted, retried or shown as a unit is a task. Everything finer than that lives inside a skill.

---

## 3. System overview

```
 ┌──────────── Minecraft server ────────────┐
 │  turtles (firmware v2)   base station     │
 └──────┬───────────────────────┬────────────┘
        │ websocket (protocol v2) │
 ┌──────▼───────────────────────▼──────────────────────────────────────────────┐
 │ gateway ──► fleet ──► drivers (Real | Sim) ◄── skills ◄── executor          │
 │    │          │                                   │          ▲               │
 │    │ events   ▼                                   ▼          │               │
 │    └──────► world model ◄── reservations ◄── pathing   scheduler (per swarm)│
 │                 ▲                                            ▲               │
 │            block registry / mod-pack profile          task graphs ◄── goals │
 │                                                              ▲               │
 │ blueprints ──────────────────────────────────────────────────┘               │
 │ event bus ─► persistence (SQLite) ─► api (REST + WS) ─► mcp / llm           │
 └────────────────────────────────────────┬────────────────────────────────────┘
                                          │ REST + WS
                               React frontend (fleet, staging, 3D world, blueprints, registry, console)
```

All server modules run in one asyncio process. Modules talk to each other through direct calls for queries and commands, and through the **event bus** for anything others should react to (section 13.1).

---

## 4. Repository layout

The repo root is the TaaS 2 code base. Next to it are `client/` (copied Minecraft client files, not committed) and, until the rewrite is done, `TaaS_Legacy/` (the v1 proof of concept, read-only).

The full file layout, including the module list, is in [IMPLEMENTATION_PLAN.md section 2](IMPLEMENTATION_PLAN.md#2-repository-layout). The backend is the Python package `src/taas/`, with one sub-package per module described in section 5.

---

## 5. Module responsibilities

### 5.1 gateway
- Accepts firmware websocket connections and speaks protocol v2 (`firmware/SPEC.md` section 3).
- Reassembles incoming `chunk` messages and splits outgoing ones.
- Correlates requests to results through futures keyed by request id.
- Detects reboots: a new `boot` id fails every pending request for that turtle.
- Publishes `turtle.connected`, `turtle.disconnected`, `turtle.events`, `turtle.pose` and `turtle.heartbeat` on the bus.
- Knows nothing about skills or tasks.

### 5.2 fleet
- `TurtleRecord` per turtle (section 6.1): identity, swarm, pose, fuel, inventory, equipment, status and health.
- Derives **capabilities** from equipped upgrades (`getEquippedLeft/Right`) and the inventory: `can_dig`, `geo_scan`, `chunk_loading`, `warp`, `gps`, ...
- Health checks: fuel below threshold, inventory nearly full, tool missing, pose confidence too low, stuck (no progress for N seconds), disconnected. Each produces a health flag that the scheduler and the UI read.

### 5.3 drivers
- `TurtleAPI` (section 8) is the only way skills touch a turtle.
- `RealDriver` translates calls into `exec` and `batch` requests through the gateway.
- `SimDriver` calls the simulator.
- Both feed observations into the world model the same way, so the model never depends on which driver is running.

### 5.4 world
- Voxel store, observation ingestion, block registry, mod-pack profiles (sections 11 and 12).

### 5.5 coord
- Reservations, pathfinding over the world model, deadlock detection (section 9).

### 5.6 tasks
- Task graph model, goal expanders (goal → graph), the scheduler per swarm, and the executor that runs a skill for an assigned task (section 7).

### 5.7 skills
- Skill registry and the `SkillContext`. Built-in skills: move to, mine region, mine vein, unload, refuel, fetch items, build layer, scan area, calibrate pose (section 8).

### 5.8 swarms
- The swarm model, membership, defaults and priorities (section 6.2).

### 5.9 blueprints
- Import (`.schem`, `.nbt`, later `.litematic`), transforms, placeability analysis, bill of materials, build planning into a task graph (section 14).

### 5.10 sim
- Simulated world and turtle emulation behind the same `TurtleAPI`, plus a scenario runner for tests (section 15).

### 5.11 api, llm
- REST and websocket API for the frontend.
- MCP server exposing the same operations.
- OpenRouter-backed chat with planner and repair roles (section 16).

### 5.12 content, progression, processes, plugins
- `content`: imports mod-pack content (items, blocks, states, tags, recipes, loot, textures, models) into versioned snapshots, and answers item, recipe and asset queries.
- `progression`: advancements and quest books as a read-only graph, with progress tracked per swarm.
- `processes`: machine types, process types, machine instances, stock, and the production planner (item → recipe → machine → tasks).
- `plugins`: the mechanism every mod-specific piece goes through, including vanilla, CC: Tweaked and Advanced Peripherals support.

All four are described in section 20 and specified in IMPLEMENTATION_PLAN sections 4–6.

---

## 6. Data model

Notation is Pydantic-like. Every model is versioned with `schema_version` where it is persisted.

### 6.1 Turtle

```python
class Pose(BaseModel):
    x: int; y: int; z: int
    heading: Literal[0, 1, 2, 3]              # 0=north(-z) 1=east(+x) 2=south(+z) 3=west(-x)
    source: Literal["gps", "manual", "server", "dead_reckoning"]
    fix_source: Literal["gps", "manual", "server"]   # how the last absolute fix was obtained
    moves_since_fix: int                      # tracked moves/turns since that fix
    uncertain: bool                           # a move in flight at reboot could not be resolved
    heading_uncertain: bool                   # a turn in flight at reboot could not be resolved
    t: int                                    # ms timestamp
# TurtleRecord.pose is None while the firmware reports the pose as unknown.

class TurtleRecord(BaseModel):
    id: int                                   # computer id
    label: str | None
    swarm_id: str | None
    online: bool
    boot: str | None                          # firmware boot id of the current connection
    firmware: str | None
    pose: Pose | None
    fuel: int | Literal["unlimited"]
    fuel_limit: int | Literal["unlimited"]
    inventory: list[ItemStack | None]         # 16 slots
    equipment: dict[Literal["left", "right"], str | None]
    capabilities: set[str]
    status: Literal["idle", "busy", "blocked", "offline", "maintenance"]
    current_task_id: str | None
    health: list[HealthFlag]
```

### 6.2 Swarm

```python
class Swarm(BaseModel):
    id: str; name: str
    priority: int                             # higher wins reservation conflicts
    color: str                                # UI
    home: Pose | None                         # parking spot
    storage: list[str]                        # container ids to unload into, in preference order
    fuel_sources: list[str]                   # container ids
    policies: SwarmPolicies                   # refuel threshold, unload threshold, max concurrent tasks, ...
```

Containers (chests and similar) are `ContainerRef(pos, side, owner_swarm_id | None)`. A container with `owner_swarm_id = None` is shared.

### 6.3 Goal, task graph, task

```python
class Goal(BaseModel):
    id: str; swarm_id: str
    kind: str                                 # "mine_region", "build_blueprint", "custom", ...
    params: dict                              # validated by the goal expander's schema
    status: Literal["draft", "planned", "running", "paused", "done", "failed", "cancelled"]
    graph_id: str

class TaskGraph(BaseModel):
    id: str; goal_id: str; swarm_id: str
    version: int                              # +1 on every structural edit
    tasks: dict[str, Task]

class Task(BaseModel):
    id: str
    title: str
    skill: str                                # registered skill name
    params: dict                              # validated against the skill's schema
    depends_on: list[str]                     # task ids, all must be "done"
    requirements: Requirements                # capabilities, min fuel, free slots, items
    preferred_turtle: int | None
    required_turtle: int | None               # only this turtle may run it (maintenance tasks)
    same_turtle_as: str | None                # run on the turtle that ran this other task (unload after a slice)
    priority: int                             # higher first; maintenance tasks are on top
    status: TaskStatus
    assigned_turtle: int | None
    last_turtle: int | None                   # the turtle that ran it last
    attempts: int; max_attempts: int          # default 3 (swarm policy)
    progress: float | None                    # 0..1, reported by the skill
    checkpoint: dict | None                   # skill-defined resume state (sections 7.4, 8.2)
    result: dict | None
    error: TaskError | None
    created_by: Literal["expander", "operator", "llm", "skill", "scheduler"]
    position_hint: Vec3 | None                # used for nearest-turtle matching and the 3D view

TaskStatus = Literal["pending", "ready", "assigned", "running", "paused",
                     "done", "failed", "cancelled", "blocked"]
```

### 6.4 World and registry

```python
class BlockObservation(BaseModel):
    pos: Vec3
    block: str | None                         # registry name, None = air
    state: dict[str, str] | None              # block state properties, if known
    source: Literal["inspect", "geo_scan", "inferred", "placed", "blueprint_plan"]
    t: int
    turtle_id: int | None

class RegistryEntry(BaseModel):
    name: str                                 # "minecraft:iron_ore", "create:zinc_ore", ...
    kind: Literal["block", "item"]
    tags: set[str]
    display_name: str | None
    category: str | None                      # assigned by profile rules or the operator
    first_seen: int
    places_as: str | None                     # item → block it places (for building)
    placed_by: str | None                     # block → item needed to place it
```

---

## 7. Task graphs, scheduling, execution

### 7.1 From goal to graph
- A **goal expander** is registered per goal kind. It takes the goal parameters and the current world model and produces a task graph.
- Examples:
  - `mine_region` → scan tasks + one dig task per slice + unload tasks.
  - `build_blueprint` → section 14.
- The graph is saved as `draft` and shown in the staging screen. Nothing runs until the operator (or an LLM through the API) **commits** it.
- The operator can edit a draft or a running graph: add, remove or reorder tasks, change parameters, reassign turtles. Each structural edit bumps `version`. The scheduler always works on the latest version. Running tasks that were removed are aborted.

### 7.2 Task states

```
pending ──deps done──► ready ──scheduler──► assigned ──executor starts──► running ──► done
   ▲                     ▲                                               │  │  │
   │                     └────── retry (attempts < max) ◄── failed ◄─────┘  │  └─► paused ─► ready
   └── deps reopened                                    blocked ◄───────────┘ (needs operator/LLM)
cancelled: from any state, by operator
```

- `blocked` means the skill raised a `NeedsHelp` error, e.g. a missing item it can't fetch, or no path.
- `running → ready` without using up an attempt: the skill stopped for maintenance (`MaintenanceNeeded`) or the turtle went offline. A retry after a failure also goes back to `ready`.
- A blocked task shows up highlighted in the staging screen, and can trigger the LLM repair loop (section 16.2).

### 7.3 Scheduler (one per swarm)
The scheduler is event-driven. It wakes on task status changes, turtle status changes and graph edits, plus a 2 s safety tick. On each wake:

1. Mark `pending` tasks whose dependencies are all `done` as `ready`.
2. Collect the swarm's idle, healthy, online turtles.
3. **Maintenance first:** a turtle below the swarm's `refuel_below` fuel or at/below `unload_free_slots` free slots, or whose last skill stopped with `MaintenanceNeeded`, gets an automatic maintenance task (`refuel`, `unload`) before any other work. Maintenance tasks live in a standing per-swarm goal of kind `maintenance`, have `required_turtle` set and the highest priority. A turtle has at most one open maintenance task; a blocked one waits for the operator. This is swarm policy: skills only check capacity between steps (`ensure_capacity`) and stop for maintenance.
4. **Match** ready tasks to turtles. Order tasks by graph depth (critical path first), then creation time. For each task, choose the eligible turtle with the lowest cost:
   - Eligible means: `required_turtle` / `same_turtle_as` match, capabilities ⊇ `requirements.capabilities`, fuel ≥ `min_fuel` + travel estimate, enough free slots, and the required items in inventory (or fetchable).
   - Cost = path length estimate from the turtle's pose to `position_hint` + a penalty for low pose confidence.
5. Set the task to `assigned` and hand it to the executor.

There is no preemption in v2.0. A higher-priority swarm wins **reservation conflicts** (section 9), not whole turtles. Moving turtles between swarms is an explicit operator action.

### 7.4 Executor
- Runs one skill per assigned task as an asyncio task, with a `SkillContext` bound to the turtle's driver.
- Translates skill outcomes:
  - return → `done` + `result`
  - `NeedsHelp` → `blocked`
  - `MaintenanceNeeded` → `ready` (no attempt used); the scheduler gives the turtle the refuel or unload task it asked for first
  - `TurtleOffline` → `ready` (no attempt used)
  - any other exception → `failed`, then retry if attempts remain
  - cancellation → aborts the in-flight firmware request (`abort {target}`) and sets `paused` or `cancelled`
  - server shutdown → the task stays `running`; on start, `assigned`/`running` tasks go back to `ready` with their checkpoint
- Saves `progress` and `checkpoint` every time the skill reports them, so a retry or a resume after a server restart continues instead of starting over.

---

## 8. Skills and the driver API

### 8.1 Skill definition

```python
@skill(
    name="mine_region",
    params=MineRegionParams,                  # Pydantic model → JSON schema for the UI and LLM
    requires={"can_dig"},
    description="Dig out every block in an axis-aligned box, slice by slice.",
)
async def mine_region(ctx: SkillContext, p: MineRegionParams) -> MineRegionResult:
    ...
```

The registry exports every skill's name, description and parameter JSON schema. The staging screen builds its parameter forms from these schemas, and the LLM gets them as tool descriptions.

### 8.2 SkillContext

| Member | Purpose |
|---|---|
| `ctx.turtle` | `TurtleAPI` (below). The only way to act. |
| `ctx.world` | Read the world model (block at, region query, nearest of category). |
| `ctx.path` | `await ctx.path.go_to(target, dig=policy)`: reserves, plans, walks and re-plans. |
| `ctx.reserve(cells, until)` | Explicit reservations for work areas (section 9). |
| `ctx.progress(fraction, note=None)` | Update the task's progress and the UI. |
| `ctx.checkpoint(state: dict)` | Persist resume state. |
| `ctx.restored` | The last checkpoint, or None. |
| `ctx.spawn(task_spec)` | Add a new task to the same graph, e.g. "mine vein at P". |
| `ctx.need_help(reason, **details)` | Raise `NeedsHelp`. |
| `ctx.log` | Structured logger tagged with task and turtle ids. |
| `ctx.profile` | The active mod-pack profile (block classification). |
| `ctx.swarm` | The swarm's defaults (home, storage, fuel sources). |

Skills may contain state machines. A small helper, `StateMachine(states, initial)`, gives a consistent way to define states, transitions and checkpointing, but skills aren't required to use it.

### 8.3 TurtleAPI (driver interface)
These are async methods mirroring CC turtle functions. Every method returns structured results (`ActionResult(ok, reason)` rather than bare tuples), updates the fleet record and records observations in the world model.

- **Movement:** `forward, back, up, down, turn_left, turn_right, face(heading)`
- **World:** `dig[_up|_down](side=None), place[_up|_down](text=None), detect*, inspect*, compare*, attack*`
- **Inventory:**
  - `select, get_item_count, get_item_space, get_item_detail(slot, detailed)`
  - `inventory(detailed)`: one round trip, uses `taas.inventory`
  - `transfer_to, drop*, suck*, refuel, equip_left/right, get_equipped`
- **Peripherals:** `peripheral(side_or_name) -> PeripheralProxy` (generic `call(method, *args)`), plus typed wrappers for common Advanced Peripherals devices (geo scanner, chunky, end automata, block reader)
- **Escape hatches:**
  - `exec(src, timeout=None)` and `batch(steps, ...)` run raw Lua on the turtle.
  - `SimDriver` implements `exec` only for a small whitelist of expressions. Skills that use raw Lua must declare `sim_supported=False` and are skipped in simulation tests.

**Pipelining:** the RealDriver may send movement and dig steps as one `batch` with `stop_on_false: true`. A skill opts in through `async with ctx.turtle.pipeline(max_steps=8):`. The default is one request per call.

### 8.4 Built-in skills for v2.0
- **Movement:** `move_to`
- **Mining:** `mine_region`, `mine_vein`, `tunnel`, `strip_mine`
- **Logistics:** `unload`, `refuel`, `fetch_items`
- **Building:** `build_layer` (section 14)
- **Scanning:** `scan_area` (geo scanner)
- **Pose:** `calibrate_pose` (GPS, or a known landmark)
- **Other:** `park`

---

## 9. Multiple turtles: coordination

### 9.1 Server as blackboard
Turtles never talk to each other. Every piece of coordination goes through the server, so it is observable, persistent and can be simulated.

### 9.2 Reservations
- The reservation table maps `cell → (turtle_id, swarm_id, kind, until_ms)`, where `kind ∈ {occupy, path, dig, work_area}`.
- **Path reservations:** `ctx.path` reserves the next `K` cells of its route (default 6) before moving, and releases cells once it has passed them.
- **Work areas:** a skill reserves the region it is about to change, e.g. the current slice of a mining task or the current build layer. Other turtles' pathing treats reserved cells as impassable (`dig` and `work_area`) or as waiting points (`path`).
- **Conflicts:** when a reservation is requested for a cell held by another turtle:
  - The holder's swarm has lower priority and only holds a `path` reservation → the holder is asked to re-plan.
  - Otherwise the requester waits (up to `wait_timeout`, default 10 s), then re-plans around the cell.
- **Turtles are obstacles.** A move that fails with "Movement obstructed" where the world model says air is checked against the reservation table and fleet poses. A turtle there → wait or re-plan. Otherwise record an unknown obstacle (a mob, a player, an unobserved block).

### 9.3 Deadlocks
- A wait-for graph links each waiting turtle to the turtle it waits on.
- A cycle is broken by making the lowest-priority turtle (ties: highest id) give up its path reservations and re-plan with the other turtles' cells marked as blocked.
- After a re-plan caused by another turtle, the walker backs off a little longer each time (0.25 s per re-plan, at most 2 s), so the turtle it yielded to gets through instead of both re-planning in lockstep.

### 9.4 Splitting work in parallel
- Goal expanders split work into independent tasks so several turtles can share a chunk without zone locks:
  - mining: vertical slices or layers, with a gap or a dependency between neighbours where falling blocks could interfere
  - building: per-layer tasks, split into sections for large layers
- Only the operation in progress holds reservations, not the whole region.

### 9.5 Pathfinding
- A* over the world model.
- **Costs:**
  - known air: 1
  - unknown: 2
  - diggable block: 1 + dig cost
  - `protected`, `dangerous` or `container` profile categories, and cells others hold (`occupy`, `dig`, `work_area`): impassable
  - cells other turtles only pass through (`path`): +4, so paths avoid them when there is an alternative
  - a turn: +0.5, so paths prefer straight lines
- If no path exists only because other turtles stand in the way, the walker plans through them at a high cost and waits for them at the conflict (a wait that may become a deadlock, broken as in 9.3).
- **Dig policy per call:** `never`, `if_needed`, `always`.
- Paths are re-planned whenever a move fails or the world model changes along the path.

---

## 10. Pose and health

### 10.1 Pose is owned by the firmware
- The firmware wraps every movement function, persists the pose on the turtle's disk (with a fuel-based check against the move in flight), and uses GPS when it is available. It reports the pose with every result, every heartbeat and as a `taas_pose` event.
- Details: `firmware/SPEC.md` section 11.
- The server **mirrors** the pose in `TurtleRecord.pose`. It never computes the pose independently. When the server's expectation (from the skill's planned moves) and the reported pose disagree, the reported pose wins, and the mismatch is logged as a health flag.
- **Setting the pose from the server:** `POST /turtles/{id}/pose` sends `set_pose` (for turtles placed by hand, or after the operator fixes a drift).
- **Calibration:** `calibrate_pose` re-fixes the pose using GPS or a known landmark block. The scheduler inserts it before precision tasks when `moves_since_fix` exceeds the swarm's threshold, or when the pose is unknown or flagged `uncertain` / `heading_uncertain`.

### 10.2 Health flags
- **Kinds:** `low_fuel`, `inventory_full`, `no_tool`, `pose_unknown`, `pose_stale`, `stuck`, `offline`, `firmware_outdated`, `pose_mismatch`.
- Thresholds come from swarm policies. Flags are recomputed whenever a turtle record changes.
- The scheduler reacts as described in 7.3 step 3. Skills see the flags in `ctx` but don't have to handle them.

---

## 11. Mod-pack flexibility

1. **Automatic registry.** Every `inspect`, `getItemDetail`, geo scan and peripheral listing adds unknown names to the registry, with tags and display names. Nothing is hard-coded to vanilla.
2. **Classification by rules.** A mod-pack profile (`profiles/<name>.toml`) maps tags and name patterns to categories. Rules are evaluated in order, first match wins. The operator can override a single entry in the UI. Overrides are saved next to the profile (`profiles/<name>.overrides.toml`) and win over every rule. After the profile chain (nearest first) come its `[fuel]` items, then default rules registered by plugins.

   ```toml
   name = "my-pack"
   extends = "vanilla"

   [[rule]]                       # anything tagged as ore is valuable
   tag = "c:ores"
   category = "valuable"

   [[rule]]
   name = "minecraft:lava"
   category = "dangerous"

   [[rule]]
   pattern = "^create:.*_casing$"
   category = "protected"          # never dig

   [fuel]
   items = ["minecraft:coal", "minecraft:charcoal", "minecraft:lava_bucket"]
   ```

3. **Categories used by the core:** `valuable`, `junk`, `dangerous`, `falling`, `protected`, `fuel`, `container`, `unknown`. Skills and pathing only ever reason about categories. New mods only need profile rules.
4. **Unknown blocks** are listed in the registry screen for classification. Until they are classified, they are treated as `unknown`: diggable when a skill's policy allows it, never counted as `valuable`.
5. **Placement mapping** (`places_as` / `placed_by`) is learned when a turtle places an item and inspects the result, and can be edited by hand. It is needed for building.

---

## 12. World model

### 12.1 Storage
- The world is stored in **sections** of 16×16×16 blocks, keyed by `(dimension, sx, sy, sz)`.
- Each section holds:
  - a palette (block name + state → index),
  - a `uint16` index array of 4096 entries,
  - a parallel `uint8` source array (`unknown`, `blueprint_plan`, `inferred`, `geo_scan`, `placed`, `inspect`),
  - a parallel `int64` array with the time of each cell's observation (needed for the update rules),
  - the last-changed time.
- Sections are saved as compressed blobs in SQLite and cached in memory (LRU).
- The **dimension** comes from the turtle's swarm or pose. It defaults to `minecraft:overworld`, and is part of every coordinate.

### 12.2 Update rules

| Source | Effect |
|---|---|
| `inspect*` | Exact block and state. Overrides everything. |
| successful `dig*` | Cell becomes air (`inferred`). |
| successful move | The cell the turtle left becomes air, and the turtle's new cell is known to be passable. |
| `detect*` false | Cell is air or passable (`inferred`). |
| `place*` | Cell becomes the placed block (`placed`, state unknown until inspected). |
| Geo Scanner `scan(r)` | Names for every non-air block in the radius (`geo_scan`). Cells inside the radius that aren't listed become air. |
| Block Reader | Exact block and data for one cell. |

Newer observations replace older ones, so a `geo_scan` doesn't override a more recent `inspect` of the same cell. For equal times the more trusted source wins (in the order of the source array). A `blueprint_plan` only fills cells nothing real has been seen in.

A `placed` cell whose block name isn't known yet is stored under the item that placed it. When it is inspected later, the registry learns `places_as` / `placed_by`.

### 12.3 Streaming to the frontend
- The frontend subscribes to a region.
- The server sends full sections on subscribe, then per-cell deltas (`world.delta` with a list of `(pos, palette_entry)`), batched every 250 ms.

---

## 13. Persistence, events, API

### 13.1 Event bus
- In-process pub/sub on string topics, with typed payloads.
- Topics:
  - `turtle.*`: connected, disconnected, pose, inventory, health, events
  - `task.*`: status, progress, created, edited
  - `graph.*`, `goal.*`
  - `world.delta`
  - `reservation.*`
  - `log`
  - `settings.updated`, `llm.message` (each chat, planner, repair and drive message as it happens), `llm.proposal`, `sim.run`, `sim.live`, `turtle.removed`
- The websocket hub (`WS /ws`) forwards the topics a client subscribes to (glob patterns), and the world deltas of the one region it subscribes to. A client that falls 1000 messages behind is closed with code 1013 instead of slowing publishers. Persistence subscribes to state changes.
- `GET /api/topics` lists every topic and its payload model. The payload schemas are in the OpenAPI document (`x-topics` maps topic to schema), so the frontend types for events are generated like the REST ones.

### 13.2 SQLite schema (outline)
- **State tables:** `turtles`, `swarms`, `goals`, `graphs`, `tasks` (graph and tasks as JSON with indexed columns for status, swarm and turtle), `world_sections`, `registry`, `blueprints`, `containers`.
- **Logs:** `task_log` (append-only: task id, time, event, data) and `command_log` (append-only: turtle, request id, src, ok, ms; pruned after N days).
- Migrations live in `src/taas/db/migrations/` and run at startup.
- Content snapshots are separate SQLite files, not part of the main database (section 20.1).

### 13.3 REST and websocket API (outline)

All REST routes are under `/api`.

| Area | Endpoints |
|---|---|
| Turtles | `GET /turtles`, `GET`/`DELETE /turtles/{id}` (forget an offline turtle), `POST /turtles/{id}/pose`, `/swarm`, `/exec` (operator console), `/abort`, `/refresh` |
| Swarms and containers | CRUD `/swarms`, `GET /swarms/{id}/stock`, CRUD `/containers` (with their known items) |
| Goals and graphs | `GET`/`POST /goals` (creates a draft graph), `GET`/`DELETE /goals/{id}`, `POST /goals/{id}/commit`, `/pause`, `/resume`, `/cancel`, `GET /graphs/{id}` (with its tasks), `PATCH /graphs/{id}` (structural edits against `base_version`, which bump the version), `GET /graphs/{id}/versions` (the patch history) |
| Tasks | `GET /tasks/{id}`, `GET /tasks/{id}/log`, `POST /tasks/{id}/retry`, `/cancel`, `/pause`, `/resume`, `/assign` |
| Skills and goal kinds | `GET /skills`, `GET /goal-kinds` (names, descriptions, JSON schemas) |
| World | `GET /world/sections?x1=...&z2=...` (base64 section arrays), `GET /world/block?x=&y=&z=`, `GET /world/find?block=` (known cells holding a block), `GET /world/dims`, `GET /world/stats`, `GET /reservations` |
| Registry and profiles | `GET /registry`, `PATCH /registry/{kind}/{name}` (category override), `PUT /registry/placements`, `GET /profiles`, `POST /profiles/active`, `POST /profiles/reload`, `GET /registry/diff` (content vs what turtles observed) |
| Content | `GET /content`, snapshots (list, activate, delete), `POST /content/import`, `GET /content/report`, `/mods`, items (search by name or id, `@mod`, `#tag`; detail, icon), uses, blocks, recipes, recipe types, tags, `GET /content/atlas` + `/content/atlas/{page}` (texture atlas), `POST /content/render` (render descriptors per block) |
| Progression and production | `GET /progression/nodes`, `GET`/`PUT /swarms/{id}/progression`, `GET /machine-types`, `GET /process-types`, CRUD `/machines`, `POST /plan` |
| Blueprints | `GET`/`POST /blueprints` (upload), `GET`/`DELETE /blueprints/{id}`, `GET /blueprints/{id}/blocks`, `PUT /blueprints/{id}/mapping`, `POST /blueprints/{id}/preview` (transform + placeability + BOM), `POST /blueprints/{id}/place` (creates a build goal) |
| Simulation | `GET /sim/worlds`, `GET`/`POST /sim/runs` (dry-run a goal against a copy of the world model), `GET /sim/runs/{id}`, `GET`/`POST /sim/live`, `DELETE /sim/live/{swarm}` (simulated swarms inside the server) |
| LLM | `GET /llm/status`, `POST /llm/chat`, `POST /llm/plan`, `POST /llm/repair/{task}`, `GET /llm/proposals`, `POST /llm/proposals/{id}/apply`, `/reject` |
| System | `GET`/`PATCH /settings` (the API key is never returned), `GET /plugins`, `GET /topics`, `GET /health` |
| Outside `/api` | `WS /ws` (UI hub), `WS /ws/turtle` (firmware), `/mcp` (MCP, streamable HTTP), `GET /firmware/install.lua` (with this server's address filled in), `GET /firmware/kinsky_turtle.lua`, and the built frontend for every other path |

The API is the single contract. The frontend, the MCP server and the built-in LLM chat all use it, and none of them has private backdoors.

---

## 14. Building engine

### 14.1 Import
- **Formats:** Sponge Schematic v2/v3 (`.schem`, WorldEdit), vanilla structure files (`.nbt`) and Litematica (`.litematic`, every region merged into one grid). All are NBT and parsed with `nbtlib`.
- **Result:** a `Blueprint` (size, palette of block + state with air at index 0, a `uint16` index array `[y, z, x]`, optional block-entity data, which is kept but not placed: BACKLOG-13). Index `0xFFFF` means "don't care" (structure voids, cells no region covers): the build leaves those cells alone, while air cells are cleared.
- **Name mapping:** block names are resolved against the active content snapshot (a block, or an item of the same id). Unknown names are reported by the preview and placed as `impossible` until the operator maps them (`BlueprintMeta.mapping`, source name → pack name), for example when a schematic comes from another mod pack.

### 14.2 Transform and preview
- **Transform:** translate to an anchor pose, rotate by 90° steps around Y, mirror. Block states are rotated as well (`facing`, `axis`, `rotation`, `half`, ...).
- **Preview** (computed by the server, shown as a ghost in the 3D view):
  - **Bill of materials:** item counts, using `placed_by`.
  - **Conflicts:** world cells that aren't air and would need clearing, and protected blocks in the footprint.
  - **Placeability:** for each palette entry, one of
    - `ok`: no orientation needed
    - `ok_oriented`: needs a specific placement side and turtle heading
    - `approximate`: wrong state, but the right block
    - `impossible`: multi-block parts, block entities with required data, waterlogging
  - **Estimated time and fuel.**

### 14.3 Placeability
- A placement table maps block names to a rule kind, and the kind maps the wanted state to a placement action (block, direction, where to stand, heading, the properties to verify):
  - `facing_placer` (furnaces, chests, observers, ...): `placeDown()` from above, facing away from the wanted `facing` (the block faces the turtle). Vertical `facing` is `approximate`.
  - `stairs`: `placeDown()` from above, heading = `facing`; `half=top` is `approximate` (placed upright).
  - `axis` (logs, pillars): `axis=y` from above; `axis=x`/`z` with `place()` from the cell next to it along the axis.
  - `slab`: bottom from above, `type=top` with `placeUp()` from below; double slabs are `approximate`.
  - `approximate` (wall torches become torches, wall-attached blocks lose their wall) and `impossible` (doors, beds, tall plants, fluids, portals; any `waterlogged=true` state).
  - Properties the game derives from neighbours (`shape`, `north`, `powered`, ...) are never compared.
- Placement rules are registered by plugins (the vanilla rules come from the built-in `minecraft` plugin). Each rule is tested in the simulator against its claimed result, and verified once in game with `inspect` after placing.
- Unknown modded blocks default to `ok` (no orientation) and are flagged when the post-placement `inspect` shows a different state. The operator can then add a rule.

### 14.4 Build planning → task graph
The `build_blueprint` goal expands to:
1. **Gathering** (optional, `gather`): the `obtain_items` graph for the bill of materials; storage stock counts.
2. **Clearing** (`clear`, default on): one `clear_area` task per section, top down, digging cells that should be air or hold another block. Protected and container blocks are left and reported.
3. **Layers:** one `build_layer` task per Y level and section, bottom to top. Every layer depends on the whole layer below (and on clearing and gathering). Sections (default one per turtle, at least `min_section_width` wide) run in parallel.
4. **Inside a layer:** `build_layer` loads materials from storage itself, one inventory at a time. It places forward placements first (their standing cells in the layer are still free), then upward ones (falling back to placing down when the cell below is taken), then flies one block above the layer and places down in serpentine rows. Cells that already match are skipped, so a retried task resumes. Every placement is inspected. Support-aware ordering (torches after their wall, falling blocks) is BACKLOG-20.
5. **Verification** (`verify`, default on): `verify_build` compares every cell (inspecting unseen ones) and reports differences, impossible and approximated cells. Fix-up tasks from its differences are BACKLOG-20.

### 14.5 GUI flow
Upload → pick an anchor in the 3D view → rotate and move the ghost → see the BOM and placeability warnings → "Plan" (draft graph in the staging screen) → optionally "Simulate" → "Commit".

---

## 15. Simulation and testing

### 15.1 Simulator
- `sim.World`: the same section format as the world model. It is generated (flat, layered ore, random caves) or copied from the real world model.
- `sim.Turtle`: emulates every `TurtleAPI` operation with CC-compatible results:
  - the same failure reasons (`"Movement obstructed"`, `"Out of fuel"`, `"No block to inspect"`, ...)
  - fuel use, a 16-slot inventory with stack limits, tool requirements (from profile categories), falling blocks, and turtle-to-turtle collisions
- **Time model:** each operation takes a configurable number of ticks, calibrated from real measurements. The simulation runs on a virtual clock, much faster than real time.
- No CraftOS emulation. The firmware is assumed correct and tested on its own (`firmware/SPEC.md` section 13).

### 15.2 Uses
- **Scenario tests (pytest):** world + swarm + goal → run until done or until a timeout in virtual time → assert on the world and the turtles (region empty, blueprint matches, nobody stuck, fuel within budget).
- **Dry runs from the UI:** run a draft graph against a copy of the current world model before committing. Report time, fuel, conflicts and failures.
  - A dry run builds a separate set of services (temporary database, the active content snapshot, its own `VirtualClock`) in a worker thread. The region around the goal's tasks, turtles and containers is copied from the world model; cells nobody has seen come from a generator (`sim.default_world`). Swarm, containers (with their known items), machines and turtles are recreated, and the goal's remaining tasks run as a `custom` goal. Nothing in the real server changes.
- **Live simulated swarms:** `POST /api/sim/live` adds a simulated swarm to the running server (a generated world, a storage chest, turtles with ids from 10000), for demos and the frontend smoke test. Each one lives in its own dimension (`taas:sim_<n>`), so what its turtles see never mixes with the real world model.
- **Regression:** record real sessions (commands + results), and replay the observations to check world-model and registry logic.

### 15.3 Other tests
- Unit tests for the codec, encoder edge cases, the graph state machine, the scheduler matching, reservations and deadlock breaking, blueprint transforms and placement rules, and profile rule evaluation.

---

## 16. LLM, MCP and later integrations

### 16.1 MCP server
- Exposed by the backend (`/mcp`, streamable HTTP). There is no authentication (TaaS has none), so there is no DNS-rebinding host check either: the server is reached by LAN addresses and tunnels.
- The tools are defined once (`llm/tools.py`) and shared with the OpenRouter chat. They call the same services as the API routes. Tools map to API operations:
  - list turtles and swarms
  - get the world region summary
  - list skills (with schemas)
  - create a goal, get a graph, patch a graph, commit, pause, cancel
  - retry a task, simulate a graph, set a pose
  - exec (raw Lua, marked dangerous)
  - production plans, item search, blueprint listing and preview, goal kinds

### 16.2 Built-in LLM (OpenRouter)
The OpenRouter API key and model are configured in the settings (`PATCH /api/settings`, overriding `taas.toml`). The chat (`POST /api/llm/chat`) gets every tool; the planner and repair roles get no tool that commits, pauses or runs Lua. Every message is published on `llm.message` as it happens. Three roles:
1. **Planner:** natural language → a goal or task graph draft, using the skill schemas. The output is always a **draft** that the operator commits.
2. **Repair:** triggered when a task becomes `blocked`, or when a task fails its last attempt: automatically when the `auto_repair` setting is on, or by the operator (`POST /api/llm/repair/{task}`). Input: the task, the error, the turtle state and a world summary around the task. Output: a proposal (a graph patch and a reason, published on `llm.proposal`) that the operator applies or rejects. It is applied right away for swarms whose policy says so (`llm_repair_apply`); applying also retries the task. Proposals are kept in memory until restart.
3. **Direct control (fallback):** a `llm_drive` skill that lets the model issue turtle commands one step at a time (move, turn, inspect, dig, place, suck, drop, select, inventory, refuel, done, give up). It has a step budget and a time budget, and must be enabled per swarm (policy `llm_drive`). Moves go through the path walker (reserved, never digging), digs through the same check every skill uses (never protected, dangerous or container blocks). It is meant for odd situations, not normal operation, and can't run in dry runs.

### 16.3 Accounted for, not built in v2.0
- **Base station:** a stationary computer running the same firmware, connected like a turtle, with `capabilities` from its attached peripherals. It hosts the Chat Box, Player Detector, and later an ME or RS Bridge, without using turtle upgrade slots.
- **In-game chat:** the base station's Chat Box gives commands to the planner and reports results.
- **Smart Glasses overlays:** in Advanced Peripherals 0.8 the Smart Glasses are a pocket computer worn on the head. They run the same firmware (as another client kind) and use the Overlay Module to draw world-space boxes, blocks, lines and text: planned builds, reservations, turtle paths. Because the world model and every task have world coordinates, this is purely a rendering job.
- **Storage-bridge logistics:** since AP 0.8 the ME and RS Bridges share one API (`base_storage_bridge`, items matched by NBT hash). `fetch_items` gets a storage-network backend, and the bill of materials can be checked against network stock.

---

## 17. Frontend

React + TypeScript + Vite in `frontend/`. Served by FastAPI in production, and by the Vite dev server in development.

| Screen | Content |
|---|---|
| **Fleet** | Turtles grouped by swarm: status, health flags, fuel, inventory, current task, pose and its source. Actions: set pose, change swarm, open console. |
| **Staging** | A React Flow view of a swarm's task graphs. Node colour is the status, edges are dependencies. Side panel for task details, parameter forms built from skill schemas, and edit, retry, cancel and assign actions. Draft/commit workflow and a version history. |
| **World** | A react-three-fiber voxel view: one merged face mesh per section (built in a web worker, hidden faces culled), textured from the content atlas or coloured by category or source. Layers: turtles (live), reservations, task position hints, machines, blueprint ghosts, simulation overlay. Click a cell to see the block, source and age; select a box to mine it. |
| **Items** | JEI-like browser: recipes, uses, tags, drops, where an item was seen, stock, and an "obtain N" goal with a production-plan preview. |
| **Progression** | Quest chapters or advancement trees, node status per swarm, "pursue". |
| **Blueprints** | Upload, list, preview (BOM, placeability), then place through the World screen. |
| **Machines** | Machine types and instances; register one, or build one (a `place_machine` task, or a `build_blueprint` goal for multiblocks). |
| **Registry** | Blocks and items, categories, unknown queue, profiles, and the difference between content and the running game. |
| **Console** | Live logs filtered by turtle, task or level. The LLM chat panel with repair proposals. Simulation runs. (The raw `exec` box is in the Fleet turtle detail.) |
| **Settings** | Runtime settings (OpenRouter key and model, simulation defaults), firmware install command, content import and snapshots, plugins. Swarm policies are edited on the Fleet screen. |

State: TanStack Query for REST, plus one websocket connection feeding small stores (Zustand) through topic subscriptions. Screens load lazily, so three.js and elk stay out of the first bundle.

---

## 18. Build order

The system is built in one pass, in phases P0–P13, each with its own quality gate. Phases, scope and the definition of done for each are in [IMPLEMENTATION_PLAN.md section 9](IMPLEMENTATION_PLAN.md#9-phases). What is deliberately left for later, and the extension point each item uses, is in its section 11.

---

## 19. Open questions and risks

1. **Placement coverage.** How many block states can turtles really produce? This needs an in-game test matrix (IMPLEMENTATION_PLAN section 12, P1). It may limit building more than anything else.
2. **Chunk loading.** Turtles far from players stop. Do swarms always carry a chunk-loading upgrade, or rely on a server-side chunk loader near work sites?
3. **Timing calibration.** Simulator timing has to be measured in game per operation (IMPLEMENTATION_PLAN section 12, T1).
4. **Geo Scanner cost and cooldown** depend on the server config. The scan strategy must read `cost(radius)` and the cooldown at runtime instead of assuming values.
5. **Upgrade-slot strategy.** Pickaxe plus one of: Geo Scanner, chunk loader, End Automata, modem (GPS). This is per-swarm policy, and the scheduler must respect capabilities. Turtles may swap upgrades from inventory as tasks of their own.
6. **Graph edits while running.** Patch semantics need care. Removing or changing a running task aborts it, and dependencies of `done` tasks are never re-run automatically.
7. **No authentication.** Anyone who can reach the HTTP port controls the fleet and can run arbitrary Lua on turtles. Keep it on localhost or a private network, or put a reverse proxy with auth in front of it.
8. **Scripted mod packs.** Packs that change recipes and progression with KubeJS or CraftTweaker need the runtime export (section 20.1). Without it, recipe data from jars can be wrong.
9. **Multiblocks and rituals.** Every mod builds and runs them differently. The framework only guarantees the resolution chain, reservations and stock accounting (section 20.2). The actual building and operation of each one comes from a plugin.

---

## 20. Content, progression, processes, plugins

Added after the first draft of this document, once the mod-pack requirements were settled. The full specification is in IMPLEMENTATION_PLAN sections 4–6. This section gives the intent.

### 20.1 Content and progression
- TaaS reads the mod pack from the client files: the vanilla client jar (downloaded from Mojang), mod jars (including jar-in-jar), resource packs, data packs, and an optional **runtime export** written by an exporter running inside the game (a KubeJS script first, a companion mod later).
- **The runtime export wins over jar data,** because scripted packs change recipes and progression at runtime.
- **Snapshots:** each import is a versioned snapshot in its own SQLite file, with an asset cache (texture atlas, icons, render descriptors). Switching snapshots is atomic and re-activates plugins.
- **Two sources of block knowledge:**
  - *Declared* (content snapshot) and *observed* (the registry from section 11) are kept separately.
  - The UI shows where they differ, which catches anything the import got wrong.
- **What it enables:**
  - the item browser, recipe and uses views, and loot-based mining planning
  - real textures in the World view
  - blueprints validated against the real block states
- **Progression:** advancements and quest books (FTB Quests first) form a read-only graph with progress per swarm. Pursuing a quest node creates an `obtain_items` goal.

### 20.2 Processes and machines
- **One chain for all production:** item → recipe → process type → machine type → machine instance → skill.
- **Machine types:** a single block, a multiblock (with a structure blueprint), or the turtle itself (crafting). They declare ports (where items go in and out), access method and required capabilities.
- **Missing machines:** if a plan needs a machine type that has no instance, it gets a "provide machine" step. Multiblocks are built through the blueprint engine. Steps a blueprint can't express (activation, rituals) belong to the machine type's own skill, supplied by a plugin.
- **The production planner** chooses for each item between stock, mining (from loot tables) and recipes, by cost. It turns the result into a task graph.

### 20.3 Plugins
- Everything mod-specific is a plugin: recipe adapters, machine and process types, skills, goal expanders, profile rules, placement rules, peripheral wrappers, capability probes, progression readers, icon hints.
- Vanilla Minecraft, CC: Tweaked and Advanced Peripherals are built-in plugins, so the mechanism is used from the start.
- A plugin activates only when the mods it supports are in the active snapshot. Its registrations are recorded, so the UI can show where everything comes from.
