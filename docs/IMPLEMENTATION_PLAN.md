# TaaS 2: one-shot implementation plan

Status: ready for review. This plan is executed in one go, phase by phase, by an implementing agent (or a person).

**Document roles**
- [`ARCHITECTURE.md`](ARCHITECTURE.md): *what* the system is and *why*.
- [`../firmware/SPEC.md`](../firmware/SPEC.md): firmware and wire protocol, normative.
- **This plan:** *how* it is built: stack, files, conventions, the design of the parts added after the architecture (content, progression, processes, plugins), and the order of work.
- Where they disagree, this plan wins for implementation details and the architecture wins for intent. Any disagreement found during implementation is fixed in the documents in the same commit.

---

## 0. Rules for the implementer

1. **All code is new.** The v1 proof of concept (`TaaS_Legacy/`, deleted in P13; it is in the git history) was read for reference only: what worked in game, which CC calls behaved how. Nothing was imported or copied from it wholesale.
2. **Work phase by phase** (section 9). Every phase ends with lint, type check and tests all passing. Each phase is committed separately with the message `taas2: P<n> <title>`.
3. **No stubs for anything in scope.** If a feature is in scope (section 9), it is implemented completely. Anything out of scope (section 11) has its extension point in place and is listed in `docs/BACKLOG.md`.
4. **No `TODO`/`FIXME` comments** without a matching `docs/BACKLOG.md` entry referenced by id (`# BACKLOG-12`).
5. **Things only verifiable in game** go into `docs/IN_GAME_CHECKLIST.md` (section 12) and must not block a phase. The simulator is the reference for everything else.
6. **Public interfaces** (service methods, plugin API, protocol models, REST models) get docstrings. Internal code gets comments only where the *why* isn't obvious.

---

## 1. Decisions

| Area | Choice | Notes |
|---|---|---|
| Python | 3.12 | `uv` manages Python, the venv and the lock file. |
| Packaging | `uv`, `pyproject.toml`, src layout (`src/taas`) | `uv sync` for setup, `uv run` for everything. |
| Web framework | FastAPI + uvicorn[standard] | A single process serves the API, turtle websockets, UI websockets, the built frontend and the firmware files. |
| Models | Pydantic v2 | Every protocol message, API body, persisted JSON and config section. |
| Config | `pydantic-settings`: `taas.toml` + `TAAS_*` env vars | `taas.toml.example` is committed and `taas.toml` is git-ignored. |
| Database | SQLite through `aiosqlite`, WAL mode | Main DB: `data/taas.sqlite`. Content snapshots: separate files (5.3). |
| Migrations | Numbered SQL files plus a small runner | `src/taas/db/migrations/0001_init.sql`, ... with a `schema_migrations` table. No ORM. |
| Arrays | `numpy` | World sections, simulator. |
| NBT | `nbtlib` | `.schem`, `.nbt`, `.litematic`, and SNBT through our own tolerant parser (5.6). |
| Images | `Pillow` | Texture atlas, icons for flat and cube items. |
| HTTP client | `httpx` | Mojang version manifest, OpenRouter. |
| MCP | Official `mcp` Python SDK (`FastMCP`), streamable HTTP mounted at `/mcp` | |
| Logging | stdlib `logging` with a JSON formatter for files and a coloured one for the console, plus a bus handler | |
| Lint and format | `ruff` (lint + format) | |
| Types | `pyright` in strict mode for `src/taas` | |
| Architecture checks | `import-linter` | Contracts in section 3.1. |
| Tests | `pytest`, `pytest-asyncio`, `hypothesis` (encoder and solver properties), `lupa` (its Lua 5.2 runtime for firmware tests, the closest to Cobalt) | |
| Frontend | React 19, TypeScript 5.9 (strict; pinned below 6 for typescript-eslint and openapi-typescript), Vite | |
| Frontend state | TanStack Query (REST), Zustand (live websocket state), React Router | |
| UI kit | Tailwind CSS + shadcn/ui | |
| 3D | three.js through `@react-three/fiber` + `@react-three/drei` | |
| Graphs | `@xyflow/react` (React Flow) + `elkjs` for automatic layout | Staging and progression screens. |
| Frontend types | Generated from FastAPI's OpenAPI with `openapi-typescript` | Websocket payload models are added to the OpenAPI components (3.10). Never written by hand. |
| Frontend tests | `vitest` + Testing Library, one Playwright smoke test | |
| Node | npm (Node 24) | |
| Process control | `./taas.sh` (bash, terminal menu + subcommands) | Works on Linux and Git Bash on Windows. |

---

## 2. Repository layout

```
/                                          # repo root = the TaaS 2 code base
├── README.md  LICENSE.md  .gitignore
├── pyproject.toml  uv.lock  taas.toml.example
├── taas.sh                                    # terminal menu + subcommands (section 8)
├── client/                                    # copied client files (ignored, see client/README.md)
├── docs/
│   ├── ARCHITECTURE.md  IMPLEMENTATION_PLAN.md  BACKLOG.md
│   ├── IN_GAME_CHECKLIST.md  OPERATOR_GUIDE.md  PLUGIN_GUIDE.md
│   └── examples/plugins/crushers/        # the plugin guide's example (tested)
├── firmware/
│   ├── SPEC.md  spec/                    # platform docs (CC: Tweaked, Advanced Peripherals)
│   ├── kinsky_turtle.lua                 # firmware v2
│   └── install.lua                       # installer served at /firmware/install.lua
├── exporters/
│   └── kubejs/taas_export.js             # runtime content exporter (section 5.4)
├── profiles/                             # mod-pack profiles (vanilla.toml, examples)
├── plugins/                              # optional mod-support plugins (create/, mekanism/, ... later)
├── data/                                 # runtime data, git-ignored (db, content snapshots, cache, logs, pids)
├── src/taas/
│   ├── __init__.py  __main__.py          # `python -m taas` → uvicorn with config
│   ├── app.py                            # build_services() + create_app(); the only wiring place
│   ├── core/                             # shared kernel, no imports from other taas modules
│   │   ├── ids.py  clock.py  errors.py  geometry.py  resources.py
│   │   ├── bus.py  logging.py  config.py  models.py  (base model config, schema_version mixin)
│   ├── db/
│   │   ├── database.py  migrate.py  repositories/  migrations/
│   ├── plugins/                          # plugin API + loader
│   │   ├── api.py  loader.py  manifest.py
│   ├── builtin_plugins/
│   │   ├── minecraft/                    # vanilla recipe adapters, machine types, placement rules, profile rules
│   │   ├── computercraft/                # crafty-turtle crafting process, turtle upgrade capabilities
│   │   └── advancedperipherals/          # typed peripheral wrappers, scan skills, capabilities
│   ├── protocol/                         # firmware protocol v2 models + codec (chunking)
│   ├── gateway/                          # turtle sessions, transports, request futures (endpoint in api/)
│   ├── fleet/                            # turtle records, health, capabilities
│   ├── drivers/                          # TurtleAPI protocol, RealDriver, typed peripherals, pipeline
│   ├── sim/                              # simulated world + turtles, SimDriver, scenario runner
│   ├── world/                            # voxel sections, observations, registry (observed), profiles
│   ├── content/                          # client content import, snapshots, solver
│   ├── progression/                      # advancements, quest books, progression graph
│   ├── processes/                        # machine types, process types, machine instances, production planning
│   ├── coord/                            # reservations, pathfinding, deadlocks
│   ├── skills/                           # skill framework + core skills
│   ├── tasks/                            # goals, graphs, expanders, scheduler, executor
│   ├── swarms/                           # swarm model, policies, containers
│   ├── blueprints/                       # import, transform, placeability, build planning
│   ├── llm/                              # tool definitions, MCP server, OpenRouter agent
│   └── api/                              # REST routers, UI websocket hub, static files, firmware files
├── tests/
│   ├── unit/<module>/...  conformance/  scenarios/  firmware/  api/  support/ (emulated turtles)
│   └── fixtures/                         # tiny synthetic mod jars, schematics, worlds, exports
├── scripts/                              # gen_types.py, build_spec.py link, dev helpers
└── frontend/
    ├── package.json  vite.config.ts  tsconfig.json  index.html
    └── src/
        ├── api/ (generated.ts, client.ts, ws.ts)  stores/  hooks/  lib/
        ├── components/ (ui/ from shadcn, item-icon, recipe-view, graph, voxel, ...)
        └── screens/ (fleet, staging, world, items, progression, blueprints, machines, registry, console, settings)
```

Generated or runtime files that are never committed: `data/`, `taas.toml`, `frontend/dist/`, `node_modules/`, `.venv/`. `frontend/src/api/generated.ts` **is** committed, and a test checks that it matches the current OpenAPI (3.12).

---

## 3. Conventions

### 3.1 Module boundaries (enforced by `import-linter`)
Layers, from bottom to top. A module may import only from layers below it, and from another module only through that module's `__init__.py` (its public API):

```
L0  core
L1  db, protocol, plugins (api only)
L2  world, content, progression, fleet, gateway, sim
L3  drivers, coord, processes, swarms, blueprints
L4  skills
L5  tasks
L6  llm, api
L7  app (wiring), builtin_plugins (may import any public API)
```

- Allowed sibling imports inside L2: `sim → world` (shared section format), `progression → content`, `fleet → gateway`.
- Nothing may import `sim` directly except `drivers`, `llm`, `api`, `app` and `builtin_plugins`. (`skills` and `tasks` reach it only indirectly, through the `drivers` package that exports `SimDriver`.)
- Skills sit below tasks: expanders (in `tasks/`) look skills up by name, never the other way round. Generic skills (`run_process`, `place_machine`, `build_layer`, `clear_area`, `verify_build`) live in `skills/`; machine-specific process skills (`craft_in_turtle`, `operate_furnace_like`, ...) live in the built-in plugin that registers the process type.
- Contracts:
  - `layers` contract for the order above.
  - `independence` contract between sibling modules of the same layer, except for the allowed pairs.
  - `forbidden` contract: no module imports `fastapi` or `starlette` except `api` and `llm`. The turtle websocket endpoint is `api/turtle_ws.py`; `gateway` only sees a `Transport` protocol.
- A test (`tests/test_repo_rules.py`) checks that cross-module imports go through the package `__init__`.

### 3.2 Wiring and state
- `app.build_services(config, clock) -> Services` constructs every service explicitly, in dependency order. `Services` is a frozen dataclass holding them.
- `create_app(services)` creates FastAPI. Route handlers get services through `Depends(get_services)` reading `app.state.services`.
- **No module-level mutable state and no singletons.** Tests build their own `Services` with `VirtualClock`, a temporary DB and `SimDriver`.
- **Lifecycle:** every service with background work implements `async start()` / `async stop()`. `Services.start()` starts them in dependency order, and `stop()` reverses it. FastAPI's lifespan calls both.

### 3.3 Identifiers
- **Entity ids:** `<prefix>_<16 hex>` from `secrets.token_hex(8)`, through `core.ids.new_id("task")`. Prefixes: `goal`, `graph`, `task`, `swarm`, `bp` (blueprint), `mach` (machine), `run` (simulation run), `req` (firmware request), `snap` (content snapshot), `ct` (container), `obs` (observation batch), `chat` and `plan` (LLM sessions), `prop` (LLM repair proposal).
- **Turtles** use their CC computer id (int).
- **Game resources** use `ResourceLocation`: a validated `str` subtype in `ns:path` form, lowercase. A missing namespace defaults to `minecraft:`.

### 3.4 Time and clock
- All timestamps are `int` milliseconds since the Unix epoch.
- `core.clock.Clock` protocol: `now_ms()`, `async sleep(seconds)`, `call_later(seconds, cb) -> Handle`.
  - `RealClock` wraps asyncio.
  - `VirtualClock` is a discrete-event clock for simulations. It advances to the next scheduled wake-up when every task is waiting, so simulations run as fast as the CPU allows.
- **Rule:** nothing outside `core.clock` calls `time.time()`, `asyncio.sleep()` or `loop.call_later()` directly. A test greps for this.
- **External work** (SQLite threads, `anyio.to_thread`, process pools) runs inside `clock.busy()` (or `clock.run_sync`), so a `VirtualClock` never advances while it is in flight. `clock.wait_for(aw, timeout)` replaces `asyncio.wait_for`.

### 3.5 Geometry
- `core.geometry`:
  - `Vec3(x, y, z)` (frozen, hashable, with arithmetic)
  - `BlockPos(dim, x, y, z)` (frozen dataclass: dimension + position, `.vec` gives the `Vec3`)
  - `Heading(IntEnum)`: NORTH=0, EAST=1, SOUTH=2, WEST=3, with `.delta`, `.left()`, `.right()`, `.opposite()`
  - `Face(Enum)`: up, down, north, south, east, west
  - `Box(min, max)` with iteration helpers
  - `Rotation` (0/90/180/270) and `Mirror` with `apply(vec)` and `apply_state(props)`
- Minecraft convention: −z is north and +x is east, the same as the firmware SPEC section 11.
- The dimension defaults to `minecraft:overworld`, but is never omitted from stored positions.

### 3.6 Errors
- `core.errors.TaasError(code, message, details)` is the base class. Subclasses: `NotFound`, `Conflict`, `ValidationFailed`, `TurtleOffline`, `TurtleCommandFailed`, `NeedsHelp`, `PluginError`, `ContentImportError`.
- The API maps them to `{"error": {"code", "message", "details"}}` with the matching HTTP status. Unexpected exceptions become `internal` (500) and are logged with a trace id.

### 3.7 Logging
- Loggers are named `taas.<module>`.
- Context (turtle id, task id, swarm id, request id) goes through `contextvars` and is added to every log record automatically.
- Sinks:
  - console (coloured)
  - `data/logs/taas.jsonl` (rotating, 10 × 10 MB)
  - the bus (`log` topic, level ≥ INFO) for the console screen

### 3.8 Configuration (`taas.toml`)
Sections and keys, each with a default in `core.config`:

- `[server]`: `host`, `port`, `public_url` (used by the firmware installer), `data_dir`
- `[content]`: `client_path` (default `client`, relative to the repo root), `export_path` (default `<client_path>/taas-export`), `minecraft_version` (auto-detected when unset), `language` (`en_us`)
- `[plugins]`: `paths` (default `["plugins"]`; the built-in plugins are always loaded), `disabled`
- `[profiles]`: `active` (default `vanilla`), `paths`
- `[llm]`: `openrouter_api_key`, `model`, `max_steps`, `auto_repair` (default false)
- `[sim]`: `default_world` (generator settings), `tick_costs` (overrides)
- `[logging]`: `level`, `json`

### 3.9 Persistence
- Repositories in `db/repositories/` have one class per aggregate (`TurtleRepo`, `SwarmRepo`, `GoalRepo`, `GraphRepo`, `TaskRepo`, `WorldSectionRepo`, `ObservedRegistryRepo`, `BlueprintRepo`, `MachineRepo`, `ContainerRepo`, `ContainerStockRepo` (known container contents), `SimRunRepo`, `TaskLogRepo`, `CommandLogRepo`).
- Services never write SQL. Repositories never contain business logic.
- Aggregates stored as JSON columns carry `schema_version`. A loader per aggregate upgrades old versions on read. Old versions are never left unreadable.
- Writes for one aggregate happen in one transaction. The DB is one writer connection plus a small pool of reader connections.
- Binary data (world sections, assets) goes in BLOB columns or files, never base64 in JSON.

### 3.10 Event bus
- `core.bus.Bus`: `publish(topic: str, payload: BaseModel)`, `subscribe(pattern: str) -> AsyncIterator[Envelope]` (glob patterns like `turtle.*`), plus `subscribe_callback` for synchronous internal reactions.
- `Envelope(topic, t, payload)`.
- **Every topic has exactly one payload model,** registered in `core.bus.TOPICS`. Topics are listed in ARCHITECTURE section 13.1, plus `content.*`, `machine.*`, `stock.*`, `blueprint.*`, `progression.*`, `sim.*` (`sim.run`, `sim.live`), `settings.updated`, `llm.*` (`llm.message`, `llm.proposal`) and `turtle.removed`.
- The UI websocket hub forwards envelopes as JSON. Payload models are added to the OpenAPI schema (`components.schemas`, with `x-topics` mapping each topic to its model), so frontend types are generated from them (`TopicPayloads` in `generated.ts`).
- Delivery is in order per subscriber, with bounded queues (default 1000). A slow UI subscriber is disconnected instead of blocking publishers.

### 3.11 Async rules
- **No blocking I/O on the event loop.** Content import, Pillow work, large NBT parsing and A* over 50k nodes run in `anyio.to_thread.run_sync` or a process pool (content import).
- Every `await` on the turtle side has a timeout.
- Cancellation must be safe: executors catch `CancelledError` only to clean up (release reservations, abort the firmware request) and then re-raise it.

### 3.12 Quality gates (run by `./taas.sh check`)
- `uv run ruff check`, `uv run ruff format --check`, `uv run pyright`, `uv run lint-imports`
- `uv run pytest -q` (unit + conformance + scenarios + firmware + api)
- `npm --prefix frontend run lint`, `typecheck`, `test`, `build`
- `uv run python scripts/gen_types.py --check` (the generated frontend types match the API)
- The firmware Cobalt-compatibility check (3.13)

### 3.13 Lua rules (firmware)
- **Target is Cobalt (Lua 5.2 semantics).** Banned, and checked by a test that scans the source: integer division `//`, bitwise operators, `utf8.*`, `math.type`, `string.pack`, `<const>` / `<close>`, integer-specific formats on values that may be fractional.
- The harness runs the firmware in Lua 5.2 (`lupa.lua52`) with stubs for the CC APIs. It vendors CC: Tweaked's `parallel.lua` and `textutils.lua` (MPL-2.0, with license header) into `tests/firmware/cc_rom/`, so behaviour comes from the real ROM code.

---

## 4. Plugin system

Plugins are how TaaS supports mods without changing the core. The vanilla game, CC: Tweaked and Advanced Peripherals are plugins themselves, so the mechanism is exercised from day one.

### 4.1 Layout and manifest

```
plugins/create/
  plugin.toml
  __init__.py        # def register(ctx: PluginContext) -> None
  ...                # adapters, skills, machine definitions (.py / .toml), placement rules
```

```toml
id = "create"                       # unique, matches the mod id where it supports one mod
name = "Create support"
version = "0.1.0"
api = 1                             # plugin API version this plugin targets
requires_mods = ["create"]          # only activated if these mods are in the active content snapshot
after = ["minecraft"]               # load order hints
```

### 4.2 Loading
1. Discover the built-in plugins and every directory in `plugins.paths`.
2. Parse the manifests. Reject a plugin whose `api` doesn't match the core's supported range.
3. Activate plugins whose `requires_mods` are all present in the active content snapshot (or which have none). Without an active snapshot the installed mods are unknown, so every plugin is activated and its status says so.
4. Sort topologically by `after`, then by id.
5. Call `register(ctx)`.
6. **Re-activation on content change:** when the active snapshot changes, the loader recomputes the active set and rebuilds every registry from scratch. Registries are append-only during `register`, so rebuilding is deterministic.

### 4.3 PluginContext (plugin API v1)
Every `register_*` call records the plugin id, so the UI can show where things come from.

| Method | Registers |
|---|---|
| `register_recipe_adapter(recipe_type, adapter)` | Normalisation of a recipe type into the common recipe model (5.5) |
| `register_machine_type(MachineType)` | A machine definition (section 6) |
| `register_process_type(ProcessType)` | A process: how a recipe type is carried out (section 6) |
| `register_skill(skill)` | A skill (same decorator API as the core skills) |
| `register_goal_expander(kind, expander)` | A goal kind |
| `register_profile_rules(rules)` | Default classification rules, applied before the active profile |
| `register_placement_rules(rules)` | Block-state placement rules for the blueprint engine |
| `register_peripheral_type(type_name, wrapper_cls)` | A typed wrapper for a peripheral type (driver layer) |
| `register_capability_probe(probe)` | Derives turtle capabilities from equipment or peripherals |
| `register_progression_source(reader)` | A quest-book or progression format reader |
| `register_content_reader(reader)` | Extra content reader, for mods with data outside the standard folders |
| `register_icon_hint(item, hint)` | Rendering hints for items whose models can't be rendered generically |

Plugins can **read** core services through `ctx.services` (read-only facades: content, world, registry). They can't reach the database or the gateway.

---

## 5. Content and progression

### 5.1 Sources (in precedence order, lowest first)
1. **Vanilla client jar** for the detected Minecraft version. It is downloaded once from Mojang's version manifest (`piston-meta.mojang.com`) into `data/cache/minecraft/<version>/client.jar`, and its SHA-1 is checked against the manifest.
2. **Mod jars** in `<client_path>/mods/*.jar`, including nested jar-in-jar files (`META-INF/jarjar/*.jar` for NeoForge/Forge, `META-INF/jars/*.jar` for Fabric).
3. **Resource packs** listed as enabled in `<client_path>/options.txt` (assets only).
4. **Data packs** (data only), from every place packs load them from:
   - `<client_path>/datapacks/`
   - global data-pack loaders: `config/openloader/packs/` (data and assets) and the older `config/openloader/data/`, `config/paxi/datapacks/`, `moonlight-global-datapacks/`
   - **KubeJS virtual packs:** `kubejs/data/` (data) and `kubejs/assets/` (assets, ranked like a resource pack above the mods)
   - Each loader is a small `ContentSource` class, so new loaders are one file.
5. **Runtime export** (`export_path`, section 5.4). Where it is present, it replaces recipes, tags, item and block lists, and block states with what the running game actually loaded, including KubeJS and CraftTweaker changes.

**Version detection**, first match wins:
1. the `content.minecraft_version` setting
2. CurseForge `manifest.json` (`minecraft.version`, `modLoaders`)
3. `minecraftinstance.json` (CurseForge)
4. `<client_path>/../mmc-pack.json` (Prism)
5. the loader jar or metadata in `mods/` (NeoForge or Fabric loader version → Minecraft version)

**Pack identity:** the pack name and version (CurseForge `manifest.json`, or `version_info.json` where present) are stored on the snapshot and shown in the UI.

**Reference pack for development:** Craftoria 1.37.0 (Minecraft 1.21.1, NeoForge 21.1.249, about 520 mods, KubeJS 2101.7 with about 100 server scripts, FTB Quests with about 140 quest files, CC: Tweaked 1.120.2, Advanced Peripherals 0.8.1a). It is heavily scripted, so the runtime export is required for correct recipes.

### 5.2 Readers (`content/readers/`)
Each reader is a pure function from a file source to typed records, with no I/O beyond the given `VirtualFS` (a merged, read-only view over jars and folders, with precedence).

| Reader | Output |
|---|---|
| `mods.py` | `ModInfo(id, name, version, authors, description, icon_path, loader)` from `neoforge.mods.toml`, `mods.toml`, `fabric.mod.json`, `quilt.mod.json` |
| `lang.py` | Translations for the configured language, falling back to `en_us` |
| `tags.py` | Tag sets for blocks, items, fluids and entity types. Merged in precedence order, honouring `"replace": true`, resolving nested `#tag` references, and detecting cycles. |
| `recipes.py` | Raw recipe JSON by id (from `data/*/recipe/` and the legacy `recipes/` folder), handed to adapters (5.5) |
| `loot.py` | Block → possible drops, with the conditions that matter for turtles: `silk_touch`, `fortune`, `survives_explosion` and random chance |
| `blockstates.py` | Block → state properties and their values. Variants and multipart are mapped to model references. |
| `models.py` | Model JSON with parent resolution, texture variable resolution, and `elements` |
| `textures.py` | PNG paths and `.mcmeta` (animation: first frame for the atlas, frame data kept) |
| `items.py` | Item list: from the runtime export if present, otherwise derived from `models/item`, lang keys and recipes |
| `advancements.py` | Advancement trees (for progression, 5.6) |

### 5.3 Snapshots
- One import produces one **content snapshot**: a separate SQLite file `data/content/<snap_id>.sqlite` plus an asset folder `data/content/<snap_id>/assets/`.
- **Snapshot id:** a hash over the mod jar names, sizes and SHA-1s, the data-pack and KubeJS files, the export manifest and file sizes, the resource-pack list, the Minecraft version, the language, the importer version and the installed plugins (id and version). Importing the same client twice reuses the snapshot.
- The main DB stores `active_snapshot_id`. Switching snapshots is atomic: publish `content.snapshot_changed`, and the plugin loader re-activates (4.2).
- **Tables:**
  - `mods`, `items`, `blocks`, `block_states`, `tags`, `tag_members`
  - `recipes`, `recipe_inputs`, `recipe_outputs`, `loot_drops`
  - `models_resolved` (render descriptors, 5.7), `textures`, `translations`
  - `progression_nodes`, `progression_edges`
  - `import_report` (warnings: unknown recipe types, unparseable files, missing textures)
- **Import pipeline:**
  - Runs in a worker process and reports progress over `content.import_progress`.
  - It is idempotent and resumable. Stages (`mods`, `lang`, `tags`, `recipes`, `items`, `loot`, `models`, `atlas`, `icons`, `progression`, `finish`) each commit in one transaction together with their report entries; a re-run skips finished stages, and icons already on disk are kept. A snapshot is only marked complete when every stage has finished.
  - The worker re-creates the plugin loader itself (adapters are functions and can't cross the process boundary). Plugins can add data through `register_content_reader` (`reader(vfs, issues) -> ExtraContent`).

### 5.4 Runtime export (needed for scripted packs)
- **Format `taas-export` v1**, written by an exporter running inside the game:
  - `manifest.json`: `{format: "taas-export", version: 1, minecraft, loader, loader_version, exported_at, mods: [{id, version}]}`
  - Every list file may be JSON lines (`items.jsonl`) or one JSON document (`items.json`: an array, or `{"values": [...]}`), because KubeJS can only write whole JSON documents.
  - `items.jsonl`: one item per line, `{id, max_stack, tags?, components?}`
  - `blocks.jsonl`: `{id, item?, states: {prop: [values]}, default_state, tags?}`
  - `tags.json`: `{registry: {tag: [ids]}}`, fully resolved
  - `recipes.jsonl`: `{id, type, json}`, the serialised recipe as the game holds it after data packs and scripts
  - `progression.jsonl` (optional): gamestage or quest unlock info if the exporter can access it
- **Exporter v1:** `exporters/kubejs/taas_export.js`, a KubeJS server script. It runs when the server or a singleplayer world loads and writes into `<game_dir>/taas-export/`.
  - Runs in singleplayer too, so you can produce the export from your own client: start a world once, then copy or point `export_path` at the folder.
  - Marked **experimental** until verified in game (`IN_GAME_CHECKLIST` C1). Exact KubeJS method names are checked against the pack's KubeJS version.
- **Exporter v2** (backlog): a small NeoForge/Fabric companion mod for packs without KubeJS. It uses the same format, so the importer doesn't change.
- **Missing or stale export:** without an export, the import reports "recipes may differ from the running game". An export with a different mod list than the jars is flagged as stale in the import report and in the UI (loader-provided ids such as `minecraft` and `neoforge` are ignored).
- Where an export is present, its recipes, item list, block list and the tag registries it contains replace the jar data; block states and models still come from the jars.

### 5.5 Recipe model and adapters

```python
class Ingredient(BaseModel):               # one input slot / requirement
    options: list[ItemRef | TagRef]          # any one of these satisfies it
    count: int = 1
    consumed: bool = True                    # False = catalyst/tool (e.g. a mold, a damaged tool)

class Output(BaseModel):
    item: ResourceLocation; count: int = 1
    chance: float = 1.0                      # <1 for by-products

class FluidStack(BaseModel):
    fluid: ResourceLocation; amount_mb: int

class Recipe(BaseModel):
    id: ResourceLocation
    type: ResourceLocation                   # "minecraft:crafting_shaped", "create:mixing", ...
    inputs: list[Ingredient]
    fluid_inputs: list[FluidStack] = []
    outputs: list[Output]
    fluid_outputs: list[FluidStack] = []
    shape: list[list[int | None]] | None     # crafting grid: index into inputs, row-major
    duration_ticks: int | None
    energy: int | None
    conditions: dict = {}                    # heat level, dimension, etc. (adapter-defined keys)
    process_type: ResourceLocation           # which ProcessType executes it (default: same as type)
    source: Literal["jar", "datapack", "export"]
    raw: dict                                # original JSON, always kept
```

- **Adapters** are registered per recipe type by plugins. The built-in `minecraft` plugin covers: `crafting_shaped`, `crafting_shapeless`, `crafting_transmute`, the special crafting recipes (marked non-plannable), `smelting`, `blasting`, `smoking`, `campfire_cooking`, `stonecutting`, `smithing_transform`, `smithing_trim`.
- **Generic fallback** for unknown types: look for well-known keys (`ingredients`, `ingredient`, `input(s)`, `result(s)`, `output(s)`, `item`, `tag`, `count`, `amount`, `fluid`). The result is marked `confidence: "heuristic"`. Unknown recipe types are listed in the import report, sorted by number of recipes, so you know which adapter to write next.
- **Indexes:** output item → recipes, input item or tag → recipes (for "uses"), and recipe type → recipes.

### 5.6 Progression
- **Model:** `ProgressionNode(id, source, title, description, icon_item, tasks, rewards, dependencies, optional, chapter)`.
  - `source`: `advancement`, `ftbquests`, `plugin:<id>`
  - `tasks`: a list of `ItemTask(item|tag, count, consume)`, `AdvancementTask`, `CustomTask(raw)`
- **Readers:**
  - Vanilla and modded advancements (5.2).
  - **FTB Quests** (`progression/ftbquests.py`, registered by the built-in `ftbquests` plugin, which needs the `ftbquests` mod) from `<client_path>/config/ftbquests/quests/` (`data.snbt`, `chapter_groups.snbt`, `chapters/*.snbt`, `reward_tables/`), with our tolerant SNBT parser (`content/snbt.py`). It accepts FTB's comma-less, newline-separated style, typed arrays and numeric suffixes. Titles and descriptions may live in separate language files (`quests/lang/<lang>.snbt` or `quests/lang/<lang>/`, used by packs with a lang-splitter mod), so the reader resolves translation keys from there first.
  - Further formats through `register_progression_source`.
- **Status is per swarm.** Done or not done is set manually in the UI, or inferred for item tasks from stock: storage contents (5.8) plus turtle inventories. Quest data itself is read-only.
- A node's state per swarm is `done` (set manually, or inferred when every task is an item task covered by stock), `available` (all dependencies done) or `locked`. Stock comes from a provider hook that `StockService` fills in P9.
- **"Pursue node":** creates an `obtain_items` goal for the node's item tasks. This is the bridge from progression to automation. It lands in P9 together with the `obtain_items` expander.

### 5.7 Assets, icons, rendering descriptors
- **Texture atlas** per snapshot: every block and item texture that is used, packed into ≤ 4096² PNG pages, with a JSON map `texture → (page, uv)`. Animated textures use their first frame.
- **Render descriptor** per block state, computed by resolving models:
  - `cube`: six face textures, `tintindex` per face, cull faces
  - `cross`: plants
  - `slab`, `stairs`, `pane`/`fence` (simplified shapes from `elements`)
  - `other`: particle texture and the bounding box of `elements`
  - Built-in renderers (chests, beds, modded block entities) fall back to `other` with an `icon_hint` from plugins.
- **Item icons:**
  - flat items (`item/generated`, `item/handheld`): layer textures composited with Pillow
  - block items with `cube` descriptors: isometric 3-face render with Pillow (top, left, right faces, shaded)
  - everything else: rendered in the browser with three.js on first view and cached in IndexedDB
- **Tints:** biome tints for grass, foliage and water use fixed default colours. Plugins can give item tint hints.

### 5.8 Stock
- `StockService` (in `processes`) adds up item counts from known containers (scanned with generic inventory peripherals, or when turtles unload or fetch) and from turtle inventories.
- The ME/RS storage bridge (one shared API since AP 0.8) is a backlog item. It plugs in as another `StockSource`.

---

## 6. Processes and machines

This is the framework for "a recipe is carried out somewhere, by something". It covers crafting in a turtle, furnaces, modded machines, multiblocks and rituals.

### 6.1 Concepts

```python
class PortSpec(BaseModel):          # where items/fluids go in or come out, relative to the machine anchor
    name: str                         # "input", "fuel", "output", "catalyst", ...
    offset: Vec3                      # cell the turtle must interact with (relative, before rotation)
    face: Face                        # face of that cell the turtle acts on
    role: Literal["insert", "extract", "both"]
    kind: Literal["items", "fluids", "energy", "redstone", "use"]
    slots: list[int] | None = None    # for peripheral-based access

class MachineType(BaseModel):
    id: ResourceLocation              # "minecraft:furnace", "create:mechanical_mixer_setup", "botania:runic_altar"
    title: str
    kind: Literal["block", "multiblock", "turtle"]   # "turtle" = the turtle itself (crafting)
    structure: BlueprintRef | None    # multiblock layout incl. the anchor; None for single blocks
    footprint: list[Vec3]             # cells occupied, relative to the anchor
    ports: list[PortSpec]
    access: Literal["drop_suck", "peripheral", "custom"]
    requires_capabilities: set[str] = set()
    power: dict | None = None         # e.g. {"kind": "fe", "per_tick": 20} or {"kind": "su", ...} (informational)
    build_notes: str | None = None    # steps a blueprint can't express (activation, configuration)

class ProcessType(BaseModel):
    id: ResourceLocation              # usually a recipe type id (or a recipe's `process_type`)
    machine_types: list[ResourceLocation]   # machines that can run it (any one)
    skill: str | None                 # skill that operates the machine; None = done by hand (manual)
    batch: Literal["per_recipe", "stackable"]
    timing: Literal["fixed", "poll_output", "event"]
    time_s_per_item: float            # planner estimate when the recipe has no duration
    fuel: dict[ResourceLocation, float]     # fuel item -> batches one item runs (empty: no fuel)

class Machine(BaseModel):             # an instance in the world
    id: str; swarm_id: str | None
    type: ResourceLocation
    dim: str; x: int; y: int; z: int  # the anchor
    rotation: Rotation
    status: Literal["planned", "building", "ready", "busy", "broken", "unknown"]
    built_from_goal: str | None
    notes: str | None
```

### 6.2 Resolution chain
**Item → recipe → process type → machine type → machine instance → skill.**

- Port access: `processes.port_access(machine, port)` rotates the port's cell and face with the machine and gives the cell a turtle stands in, the heading it faces and the direction it acts in (`forward`, `up`, `down`).
- If there is no ready instance of a needed machine type, the planner prices **providing one**: a placed machine costs a fixed penalty plus its block item (planned like any other item). A machine whose block can't be obtained is ruled out, so a faster but unobtainable machine (a blast furnace in a pack without its recipe) loses to an obtainable one. `obtain_items` then adds the block item to the targets and a `place_machine` task that the process tasks depend on:
  - single-block machines: `place_machine` takes the block from storage and places it at the nearest site next to the storage where the machine cell and every port's standing cell are known air (or at given `x`/`y`/`z`), then registers the instance.
  - multiblocks (`structure`): built from their blueprint (P10); the site is the operator's choice (BACKLOG-10).
  - turtle machines (`kind: "turtle"`) are never placed: a swarm turtle with the required capabilities counts as an instance.
- **Rituals and processes that are more than "insert, wait, extract"** are machine types with `access: "custom"` and their own skill, supplied by a plugin. The framework only guarantees the resolution chain, reservations around the machine footprint, and stock accounting.

### 6.3 Production planner (`processes/planner.py`)
- **Input:** target items and counts, the swarm, stock, the available machine instances, and the enabled process types.
- **Algorithm:**
  - Expand demand recursively: for each demanded item, choose a source:
    1. stock
    2. mining (from the inverse loot index: blocks that drop it, with silk-touch and fortune requirements)
    3. a recipe
  - Choice by cost: estimated turtle-seconds per item, plus penalties for heuristic recipes, manual processes, fluids and missing machines (6.2). Items in stock cost a fetch. Ties go to the shorter name (`iron_ore` before `deepslate_iron_ore`); the other drop blocks are passed to `mine_resource` as `also`. Tags resolve to concrete items: the member most in stock if it covers the need, else the cheapest.
  - Planning is synchronous over a `PlannerData` source (`recipes_for`, `dropped_by`, `tag_members`): `StoreData` reads the snapshot store on a worker thread, `MemoryData` serves tests. `PlanningService` adds the swarm's storage stock and its available machine types.
  - Cycles (e.g. iron block ↔ ingots) are cut by a visited set per branch, and recipes producing their own inputs are only used when net-positive.
  - By-products with `chance < 1` never satisfy demand. They are counted as bonus only.
  - Surplus (a recipe making more than needed, e.g. 4 planks when 2 are needed) is used by later steps as source `surplus`; the task that consumes it depends on the task that makes it.
- **Output:** a `ProductionPlan` tree (each node is an item, a count, the source chosen, the alternatives considered and the cost), plus totals: raw materials, machines needed, estimated time.
- **The expander `obtain_items`** (`tasks/production.py`) turns a plan into a task graph around the swarm's storage, which every task uses as its hub (a swarm without storage is refused):
  - one `mine_resource` task per block (known positions from the world model) plus an `unload` on the same turtle
  - one process task per recipe step, with the process type's skill (`craft_in_turtle`, `operate_furnace_like`, ...) and the planner's ingredient choices and fuel; manual steps become `run_process` tasks that wait for the operator
  - `place_machine` tasks for missing machines (6.2)
  - with `deliver_to`: a final `fetch_items` + `deliver` pair
  - plans with unresolved items are refused with the plan in the error details; `allow_manual: false` refuses plans with manual steps
- **The expander `pursue_node`** obtains the item tasks of a progression node (a tag task resolves to its cheapest member); advancement and custom tasks stay with the operator.
- Property tests (`hypothesis`) check: every recipe step's inputs ask for exactly batches times the ingredient counts, stock is never over-used, every leaf is stock, surplus, mining or unresolved, the targets are covered, and planning ends on cyclic recipe sets.

### 6.4 Built-in process support (one-shot scope)
- **Storage hub** (`skills/core/containers.py`): process skills store the whole inventory, then take exactly the items of one round from storage. A turtle's `suck` takes the first non-empty slot, so `take_items` first moves the wanted stack to slot 1 with the container's own `pushItems` (IN_GAME_CHECKLIST X2). Every container interaction lists the container through the generic inventory peripheral and reports it to `StockService`, which is how stock is known. Rounds are checkpointed.
- **Turtle crafting** (`computercraft` plugin): machine type `computercraft:crafty_turtle` (kind `turtle`, requires capability `can_craft`), process type `minecraft:crafting`.
  - Skill `craft_in_turtle`, per round of up to one stack:
    1. Store the inventory.
    2. Take each grid cell's items straight into its slot (1–3, 5–7, 9–11), following the trimmed recipe `shape` (or in order for shapeless recipes).
    3. Call `turtle.craft(n)` with slot 16 selected.
    4. Store the output.
- **Smelting family** (`minecraft` plugin): machine types for furnace, blast furnace and smoker.
  - Ports: `input` = top face, `fuel` = side face, `output` = bottom face, using `drop_suck`.
  - Skill `operate_furnace_like`: per round of up to 64 items, takes input and fuel (`ProcessType.fuel`: coal smelts 8 items in a furnace, 4 in a blast furnace or smoker) from storage, drops them into the ports, waits for the recipe duration and sucks the output from below until all of it is out (asks for help after twice the expected time). The machine is `busy` meanwhile.
- **Generic inventory machine**: `operate_inventory_machine` is the same loop without fuel, driven only by the `input` / `output` `PortSpec`s. Plugins can use it for simple modded machines without writing a skill.
- `run_process` dispatches to a recipe's process skill. For manual processes it lists the storage and asks for help until the expected items are there (the operator makes them and retries the task).
- **Simulator:** `drivers.install_content(world, recipes, tags)` gives the simulator a `turtle.craft` crafter from the snapshot's crafting recipes (shaped with mirroring, shapeless, tags) and furnace-like block entities (`sim.SimFurnace`: face-dependent slots, lazy cooking on the sim clock, vanilla burn times).
- **Smithing, stonecutting and campfire cooking** are process types with no skill yet (BACKLOG-6, BACKLOG-7). The planner marks them `manual`, and their `run_process` tasks are `blocked`, waiting for the operator.

---

## 7. Frontend

### 7.1 Structure
- `src/api/generated.ts` (from OpenAPI), `src/api/client.ts` (typed fetch wrapper), `src/api/ws.ts` (one websocket, topic subscriptions, reconnect with backoff, region subscriptions for the world).
- **Stores (Zustand):** `fleetStore`, `taskStore`, `worldStore` (section meshes keyed by section id), `logStore`, `contentStore` (active snapshot metadata), `selectionStore` (cross-screen selection: a turtle, task or block selected in one screen is highlighted in others).
- **Shared components:**
  - `ItemIcon` (icon from the server, browser 3D render as fallback, tooltip with name, mod and tags)
  - `RecipeView` (crafting grid, furnace, generic inputs → machine → outputs)
  - `GraphCanvas` (React Flow + elkjs, used by Staging, Progression and Production plans)
  - `VoxelScene` (react-three-fiber)
  - `ParamForm` (builds a form from a JSON schema for skills, goals and expanders)
  - `JsonView`, `StatusBadge`, `HealthFlags`, `PoseBadge`

### 7.2 Screens

| Screen | Content |
|---|---|
| **Fleet** | Swarms as columns or groups with drag and drop. Turtle cards: status, health, fuel, inventory icons, pose with source and age, current task with progress. Turtle detail: equipment, capabilities, command log, raw exec console, set-pose dialog. |
| **Staging** | Goal list per swarm, then the graph canvas. Draft/commit. Node colours by status. Node inspector: skill, params (`ParamForm`), requirements, assigned turtle, attempts, error, checkpoint. Editing: add task (skill picker), connect dependencies, delete, reassign, retry, cancel. Version history with diff. "Simulate" button that shows a simulation run report. |
| **World** | `VoxelScene` with a textured atlas, one merged face mesh per section (built in a web worker from section data and render descriptors; hidden faces culled, so a solid section costs only its shell), category or source colour modes. Layers: turtles (live), reservations, task hints, machines, blueprint ghosts, simulation overlay. Tools: select cell (block info, source, age), select box (create a `mine_region` goal), paste blueprint (move, rotate, mirror ghost; BOM and placeability panel; plan). |
| **Items** | JEI-like browser: search (name, id, `@mod`, `#tag`), mod filter, grid of icons. Item page: recipes, uses, tags, drops (loot), where it was seen in the world, stock, "obtain N" (creates a goal with a production-plan preview). |
| **Progression** | Chapters or advancement trees on `GraphCanvas`, node status per swarm, "pursue" action. |
| **Blueprints** | Upload `.schem`/`.nbt`/`.litematic`, list, details (size, palette, BOM with icons, placeability summary, unknown blocks to map). |
| **Machines** | Machine types (from plugins) and instances: status, location (jump to World), what they process. Register an instance manually, or create a "build machine" goal. |
| **Registry** | Declared (content) vs observed (turtles) blocks and items, categories, unknown queue, profile editor, differences between content and the running game. |
| **Console** | Live logs with filters, the LLM chat panel (OpenRouter), simulation runs. |
| **Settings** | Config (read-only view plus editable runtime settings), content import (client path, run import, report, snapshot switch), plugins (active or inactive and why), profiles. |

### 7.3 Rules
- **Every server state the UI shows comes from REST (initial load) plus websocket events (updates).** There is no polling, except a 30 s safety refetch on the Fleet screen.
- Every mutation goes through TanStack Query mutations, with optimistic updates only for graph edits (the server version check prevents lost updates: a graph `PATCH` carries the `base_version` it was made against, and a stale one gets 409).
- Heavy work (meshing, elk layout) runs in web workers.

---

## 8. Tooling: `taas.sh`

`taas.sh` sits at the repo root. With no arguments, it shows a numbered menu, and each entry is also a subcommand.

| # | Subcommand | Action |
|---|---|---|
| 1 | `setup` | Check that `uv` and `node` exist (with install hints if not), `uv sync`, `npm --prefix frontend ci`, create `data/` and `taas.toml` from the example if missing. |
| 2 | `dev` | Backend with `uvicorn --reload` and the Vite dev server (proxying `/api`, `/ws`, `/mcp`, `/firmware`) side by side. Ctrl+C stops both. |
| 3 | `start` | Build the frontend if it is stale, start the backend in the background (`uv run python -m taas`), write `data/taas.pid`, and wait for `/api/health`. |
| 4 | `stop` | Stop the process from the pid file (TERM, then KILL after 10 s), and remove the pid file. |
| 5 | `restart` | `stop` + `start`. |
| 6 | `status` | Process state, URL, connected turtles count (from `/api/health`), active content snapshot. |
| 7 | `logs` | Follow `data/logs/taas.jsonl`, pretty-printed. |
| 8 | `test` | `uv run pytest` (passes extra arguments through). |
| 9 | `check` | All the quality gates from 3.12. `check --e2e` adds the Playwright smoke test (needs Chrome installed). |
| 10 | `import` | Run a content import from the configured client path, with progress output. |
| 11 | `sim` | The whole-system scenarios (`tests/scenarios/`) on the simulator: `all`, `list`, a group (`mining`, `building`, `coordination`, `production`, `llm`) or part of a scenario name. |
| 12 | `tunnel` | Start or stop `cloudflared` with `tunnel.yml` if configured (carried over from v1, now a single port). |
| 13 | `firmware` | Print the turtle install command (`wget run <public_url>/firmware/install.lua`). |
| 0 | `quit` | |

Implementation notes:
- `set -euo pipefail`.
- It must work in Git Bash (Windows) and on Linux. No `pkill`; uses pid files with `kill`, and `uname` to choose `.venv/Scripts` vs `.venv/bin` only where needed (normally `uv run` hides this).
- Colours only when stdout is a TTY.

---

## 9. Phases

Each phase lists **what to build**, **key details** not covered elsewhere, and **done when**. Tests named here are the minimum, not the maximum.

### P0: Repository and tooling
- `pyproject.toml` (dependencies from section 1, `[tool.ruff]`, `[tool.pyright]` strict, `[tool.importlinter]` contracts, `[tool.pytest.ini_options]` with asyncio mode auto), `uv.lock`, `taas.toml.example`.
- `taas.sh` with every subcommand (the ones whose features don't exist yet are wired to them as they arrive, and print "available after P<n>" until then).
- Frontend scaffold: Vite + React + TS strict + Tailwind + shadcn base, ESLint, vitest, the app shell with routing and empty screens.
- `docs/BACKLOG.md`, `docs/IN_GAME_CHECKLIST.md` (seeded from section 12).
- **Done when:** `./taas.sh setup && ./taas.sh check` passes on Windows Git Bash.

### P1: Core
- `core/*` (3.3–3.10), `db/` (database, migration runner, `0001_init.sql` with every table from ARCHITECTURE 13.2 plus `machines`, `containers`, `sim_runs`, `app_state`), `plugins/` (manifest, loader, `PluginContext` with every registry from 4.3, initially empty), `app.py`, `api/health`.
- **Done when:**
  - unit tests for the clock (virtual time ordering), bus (pattern matching, ordering, slow-subscriber drop), ids, geometry (rotation of positions and states), config loading, migrations (fresh and re-run), plugin loader (ordering, `requires_mods`, API version rejection)
  - `GET /api/health` works

### P2: Firmware v2
- `firmware/kinsky_turtle.lua` exactly per `firmware/SPEC.md`, plus `install.lua` (downloads the firmware, writes `startup.lua`, stores `taas.url` from the served `public_url`).
- `tests/firmware/` harness:
  - `lupa` runtime with stubs for `os` (`epoch`, `startTimer`, `pullEventRaw` driven by a scripted event queue), `http.websocketAsync` (fake socket under test control), `fs` (in-memory), `turtle` (a programmable fake), `gps`, `settings`, `peripheral`
  - vendored `parallel.lua` and `textutils.lua`
- **Done when:** every acceptance test in SPEC section 13 has a pytest test, and they pass. The Cobalt compatibility scan passes.

### P3: Protocol, gateway, fleet, real driver
- `protocol/`: Pydantic models for every message in SPEC section 3, a codec (JSON, chunk split and reassembly with limits), the `Pose` model.
- `gateway/`:
  - `Transport` protocol (in-memory pipe for tests), `TurtleSession` (chunking honouring `max_message`, request futures keyed by id, boot-id change handling)
  - `GatewayService.request(turtle_id, msg, timeout) -> Result`, publishing `turtle.*` events
  - the `/ws/turtle` endpoint itself is in `api/turtle_ws.py` (FastAPI stays in the web edge)
- `fleet/`: `FleetService` (records, persistence, health computation from 10.2, capability probes from plugins), reacting to gateway events.
- `drivers/`: the `TurtleAPI` protocol (ARCHITECTURE 8.3), `ActionResult`, `RealDriver` (calls → `exec`/`batch`, pipeline context manager), `PeripheralProxy`, typed wrappers registered by the `advancedperipherals` plugin (geo scanner, chunky, end automata, block reader, environment detector).
- **Done when:** gateway tests run against the real firmware in the Lua emulator (`tests/support/emulated.py`: `kinsky_turtle.lua` in the harness, bridged to `GatewayService.serve` over in-memory transports on the `VirtualClock`), including chunking, reboot detection, timeouts and abort. RealDriver and fleet tests run against the same emulated turtles.

### P4: World model, registry, profiles
- `world/`:
  - `Section` (numpy palette + indices + sources), `WorldService` (get, set observations, region queries, subscriptions), observation ingestion from driver results (ARCHITECTURE 12.2), `geo_scan` ingestion
  - `ObservedRegistry`, `ProfileService` (TOML profiles with `extends`, rule evaluation, overrides saved back)
  - `Classifier`, combining declared content (when available) + observed tags + profile and plugin rules → category
- `profiles/vanilla.toml`.
- **Done when:**
  - unit tests for section encoding round-trips, update precedence rules, region queries across section borders, profile rule order and `extends`
  - a property test: random observation sequences never produce sources out of order

### P5: Simulator
- `sim/`:
  - `SimWorld` (same section format, generators: flat, layered ores, caves, from a world-model copy)
  - `SimTurtle` (every TurtleAPI operation with CC-compatible results and failure strings, fuel, inventory and stack limits, tool requirements from categories, falling blocks, collisions, upgrades and peripherals including a simulated geo scanner and generic inventories)
  - `SimDriver` (in `drivers/`, the only importer of `sim` below the web edge), running the same `Call`s as `RealDriver` so observations are produced by the shared driver code
  - crafting goes through a `Crafter` (no recipes until P9 plugs in content); furnace-like machines are simulated in P9
  - `Scenario` runner on `VirtualClock`
  - tick costs from config, defaults from v1 observations, `IN_GAME_CHECKLIST` T1
- `tests/conformance/`: one test suite parameterised over drivers. It runs against `SimDriver` and against `RealDriver` + the emulated firmware. A marker (`-m ingame`) allows running it against a real turtle.
- **Done when:** the conformance suite passes for the simulator and the emulated firmware.

### P6: Coordination
- `coord/`: `ReservationTable` (cell → holder, kind, expiry; priority rules), `Pathfinder` (A*, costs from ARCHITECTURE 9.5, dig policies, node budget, run off the event loop for big searches), `PathWalker` (reserve ahead, move, re-plan on failure, release behind), `DeadlockDetector` (wait-for graph, cycle breaking).
- **Done when:** unit tests pass for reservations, conflicts and expiry; for A* in mazes and with unknown cells; for deadlock cycles. Scenario: 4 turtles crossing paths in a narrow corridor all arrive, with no collisions and no deadlock.

### P7: Tasks, skills, swarms
- `swarms/`: `SwarmService`, policies, containers (`ContainerRef`, ownership).
- `tasks/`: goal and graph models, a graph patch format (add, remove, update task, add or remove edge, with version checks), validation (acyclic, skills exist, params valid), expanders registry, `SchedulerService` (one loop per swarm, ARCHITECTURE 7.3), `Executor` (ARCHITECTURE 7.4), maintenance task injection, persistence of progress and checkpoints, resume after a restart.
- `skills/`: decorator, `SkillContext`, `StateMachine` helper, core skills (`move_to`, `park`, `refuel`, `unload`, `fetch_items`, `deliver`, `scan_area`, `calibrate_pose`, `mine_region`, `mine_vein`, `tunnel`, `strip_mine`, `mine_resource`).
- Goal expanders: `mine_region`, `strip_mine`, `custom` (operator-built graph).
- **Done when:**
  - unit tests for the graph state machine, patches and versions, scheduler matching
  - scenarios:
    - one turtle `mine_region` 8×8×8
    - three turtles `mine_region` 16×16×8 in parallel
    - refuel and unload injected automatically
    - kill and restart of the server mid-task resumes from a checkpoint
    - two swarms with a reservation conflict resolved by priority

### P8: Content import and progression
- `content/`: `VirtualFS`, the readers (5.2), the snapshot builder, the worker-process pipeline, the Mojang jar fetcher, the recipe model and adapters (5.5), indexes, atlas, render descriptors, icons, the import report, `ContentService` (search, item, recipes, uses, drops, tags, assets).
- `progression/`: SNBT parser, the advancements and FTB Quests readers, the progression service with per-swarm status.
- `exporters/kubejs/taas_export.js` plus the export reader.
- Test fixtures: small synthetic jars built in tests (vanilla-like data, a fake mod with a custom recipe type, nested jar-in-jar, a tag `replace`, a datapack override), an export folder, an FTB quest file.
- **Done when:**
  - unit tests per reader
  - import of the fixtures produces the expected snapshot, and re-import is a no-op
  - the export overrides jar recipes
  - unknown recipe types are reported
  - icons and atlas are generated
  - a manual run against the real `client/` folder completes and its report is reviewed (logged in `IN_GAME_CHECKLIST` C2)

### P9: Processes and machines
- `processes/`: the models (6.1), registries fed by plugins, `MachineService` (instances, status), `StockService`, `ProductionPlanner` (6.3), the `obtain_items` expander, skills `craft_in_turtle`, `operate_furnace_like`, `operate_inventory_machine`, `run_process` (dispatches to a process type's skill), `place_machine`.
- `builtin_plugins/minecraft` and `computercraft` registrations (6.4).
- **Done when:**
  - planner property tests
  - scenario: "obtain 16 torches" from scratch in the simulator (mine coal and wood, craft planks, sticks and torches in a crafty turtle)
  - scenario: "obtain 32 iron ingots" with a registered furnace (mine iron ore, smelt)
  - scenario: "obtain 8 iron ingots" without a furnace (mine stone, craft a furnace, place it next to storage, smelt)

### P10: Blueprints
- `blueprints/`: importers (`.schem` v2/v3, `.nbt`, `.litematic` with multiple regions), name mapping against content, transforms (positions + states), placement rules (rule kinds in the engine, the vanilla table as `minecraft` plugin data), placeability analysis, BOM (through the content block → item mapping), `BlueprintService` (storage, preview, the cells a placement asks for).
- `skills/core/building.py`: `clear_area`, `build_layer`, `verify_build`; `tasks/building.py`: the `build_blueprint` expander (ARCHITECTURE 14.4).
- **Done when:**
  - unit tests for each importer (fixtures written by `tests/support/schematics.py`), rotation and mirror of states (stairs, logs, slabs, doors flagged impossible), every rule checked against the simulator's placement matrix (property test over the house's states and all transforms)
  - scenario: build a 7×5×7 house with stairs and slabs from a `.schem` in the simulator, `verify_build` reports 0 differences for placeable blocks and lists the impossible ones (also rotated, with two turtles in two sections)

### P11: API, websocket hub, LLM
- `api/`: every router from ARCHITECTURE 13.3 plus content, progression, machines, processes, simulation and plugins endpoints. Also the UI websocket hub (topics, region subscriptions), static frontend serving, `/firmware/*`.
- `scripts/gen_types.py` (OpenAPI → `frontend/src/api/generated.ts`, plus `--check`).
- `llm/`:
  - `tools.py`: one definition per tool, used by both MCP and OpenRouter. Each tool calls the same services as the API.
  - `mcp_server.py`: FastMCP mounted at `/mcp`.
  - `openrouter.py`: chat loop with tool calling, step budget, streaming to the console websocket.
  - Prompts: planner, repair. Repair runs on the `task.status → blocked` hook (and on a task's last failed attempt) if `auto_repair` is on, otherwise when you trigger it. Its proposals are applied by the operator, or right away for swarms with `llm_repair_apply`.
  - The `llm_drive` skill (budgeted, swarm policy `llm_drive`).
  - `routes.py`: `/api/llm/*` (the llm package builds its own router, since `api` sits beside it in the layers).
- `simulation.py` (its own layer between `llm | api` and `tasks`): dry runs on isolated services in a worker thread, and live simulated swarms in their own dimension.
- `db/settings.py`: runtime settings (`PATCH /api/settings`) stored in `app_state`, overriding `taas.toml`.
- **Done when:**
  - API tests for every router (happy path + main errors)
  - websocket hub tests
  - MCP tool listing test
  - an OpenRouter loop test with a fake HTTP transport (no network)

### P12: Frontend
- All screens from 7.2, the shared components, stores, the web workers (mesher, elk layout).
- **Done when:**
  - vitest for stores, the websocket client, the mesher (vertex counts for known sections), `ParamForm`
  - a Playwright smoke test against a backend started with a simulated swarm: open Fleet, create a `mine_region` goal from the World screen, commit it in Staging, watch it finish

### P13: Integration and docs
- `taas.sh` final pass.
- `docs/OPERATOR_GUIDE.md` (install, client folder, import, firmware install, first swarm, building, LLM setup).
- `docs/PLUGIN_GUIDE.md` (writing a mod plugin, with the generic inventory machine as an example).
- README files.
- The end-to-end simulation suite as one command (`./taas.sh sim all`).
- **Done when:** `./taas.sh check` passes, `./taas.sh sim all` passes, and a fresh clone + `setup` + `start` works.

---

## 10. Test strategy summary

| Level | Where | What |
|---|---|---|
| Unit | `tests/unit/<module>/` | Pure logic per module. No network, no real time (`VirtualClock`). |
| Firmware | `tests/firmware/` | SPEC acceptance tests in the Lua harness. |
| Conformance | `tests/conformance/` | Driver behaviour, identical for the simulator and the real driver. |
| Scenarios | `tests/scenarios/` | Whole system on the simulator: goals → graphs → turtles → world. They assert on the end state, invariants (no collisions, reservations released, no orphan tasks) and budgets (virtual time, fuel). |
| API | `tests/api/` | `httpx.AsyncClient` against `create_app` with test services. |
| Frontend | `frontend/src/**/*.test.ts(x)`, `frontend/e2e/` | Units + one smoke test. |
| In game | `docs/IN_GAME_CHECKLIST.md` | Manual, tracked. |

**Performance budgets (checked in scenario tests):**
- the scheduler wakes in < 5 ms for 50 tasks and 20 turtles
- A* over 50k nodes in < 1 s
- meshing one section in < 10 ms in the worker
- a content import of a 300-mod pack in < 5 min (manual, C2)

---

## 11. Out of scope for the one-shot (extension points in place)

| Item | Extension point |
|---|---|
| Storage-bridge logistics (ME/RS) | `StockSource`, `fetch_items` backends |
| Base station, chat commands, Smart Glasses overlays | Firmware runs on computers too. Peripheral wrappers and bus topics already exist. |
| Companion mod exporter | Same `taas-export` format (5.4) |
| Automated smithing, stonecutting, modded machines (Create, Mekanism, ...) | Plugins: `register_machine_type`, `register_process_type`, generic inventory machine |
| Procedural or algorithmic structures | The `build_blueprint` expander accepts any `Blueprint`. A generator only needs to produce one. |
| Automatic site selection for machines | The "provide machine" step is already a `blocked` task with a site parameter |
| Gamestages and other progression systems | `register_progression_source` |
| Upgrade swapping as tasks | `equip_left`/`equip_right` in `TurtleAPI`, capabilities from probes |
| Several Minecraft servers per instance | Not planned (ARCHITECTURE section 1) |

---

## 12. In-game checklist (seed for `docs/IN_GAME_CHECKLIST.md`)

| Id | Check |
|---|---|
| F1 | Firmware v2 runs on current CC: Tweaked: connect, reconnect, chunking, abort, pose journal across a chunk unload. |
| T1 | Measure tick costs per operation (move, turn, dig, place, detailed `getItemDetail`, inspect) and set the simulator defaults. |
| P1 | Placement rule matrix: stairs, slabs (top and bottom), logs (all axes), directional blocks (furnace, observer, piston, hopper), torches and ladders on walls. Record what turtles actually produce. |
| G1 | Geo Scanner: `cost(r)`, cooldown, result fields on the current Advanced Peripherals version. |
| A1 | Names and return shapes of the Advanced Peripherals peripherals used by the typed wrappers. |
| C1 | KubeJS exporter on the pack's KubeJS version: output complete, recipes match JEI/EMI for a sample of 20. |
| C2 | Full import of the real `client/` folder: time, warnings, unknown recipe types, icon coverage. |
| X1 | Crafty turtle crafting with shaped and shapeless recipes. Furnace port faces for drop and suck. |

---

## 13. Risks and how the plan contains them

| Risk | Containment |
|---|---|
| The one-shot is large | Phases are independent vertical layers with their own gates. A failed phase doesn't corrupt earlier ones. |
| The simulator diverges from the game | One conformance suite across drivers, plus the in-game checklist. Tick costs come from config. |
| Scripted packs make jar data wrong | The runtime export overrides it. Import and the UI flag a missing or stale export. |
| Modded recipe formats | The heuristic fallback, the unknown-type report and plugin adapters. |
| Placement limits | Explicit placeability states, and impossible blocks are reported, never silently wrong. |
| Architecture drift | `import-linter` contracts, generated frontend types, one wiring place, docs updated in the same commit. |
