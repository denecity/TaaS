# Turtles-as-a-Service (TaaS)

Server-driven control of ComputerCraft turtle swarms. You say what you want (mine this box, get 64 iron ingots, build this schematic, finish this quest), TaaS plans it as a task graph, you review and commit it, and the swarm does it. Planning is based on a shared 3D world model and the mod pack's own recipes, machines and quests.

- **Task graphs** with a draft/commit workflow, live editing, version history and dry runs on a simulator
- **Swarms** of turtles with scheduling, reservations, pathfinding, refuel/unload, checkpoints that survive restarts
- **World model** built from everything turtles see, shown in 3D in the browser
- **Mod-pack content** imported from the client files: items, recipes, tags, loot, textures, quests
- **Production planning** from item to recipe to machine, including placing missing machines
- **Building** from `.schem`, `.nbt` and `.litematic` blueprints
- **Plugins** for mod support, an optional **LLM** (OpenRouter) for chat, planning and repairs, and an **MCP** endpoint

## Quick start

Needs [uv](https://docs.astral.sh/uv/), Node 24 and a POSIX shell (Git Bash on Windows).

```sh
./taas.sh setup     # dependencies, data/ and taas.toml
./taas.sh start     # http://localhost:8000
./taas.sh           # menu with every command
```

No Minecraft server at hand? **Fleet → Simulated swarm** starts turtles inside the server. Then mine something on the **World** screen.

## Documentation

| Document | For |
|---|---|
| [docs/OPERATOR_GUIDE.md](docs/OPERATOR_GUIDE.md) | Installing, importing a pack, connecting turtles, running work |
| [docs/PLUGIN_GUIDE.md](docs/PLUGIN_GUIDE.md) | Adding support for a mod |
| [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md) | What the system is and why |
| [docs/IMPLEMENTATION_PLAN.md](docs/IMPLEMENTATION_PLAN.md) | How it is built: modules, models, phases, tests |
| [firmware/SPEC.md](firmware/SPEC.md) | Turtle firmware and wire protocol |
| [docs/IN_GAME_CHECKLIST.md](docs/IN_GAME_CHECKLIST.md) | What still has to be verified in a real game |
| [docs/BACKLOG.md](docs/BACKLOG.md) | Known gaps and planned work |

## Repository

| Folder | What it is |
|---|---|
| `src/taas/` | The server (Python 3.12, FastAPI) |
| `frontend/` | The web UI (React, TypeScript, Vite) |
| `firmware/` | Turtle firmware (Lua) and its installer |
| `plugins/` | Your own plugins (see the plugin guide) |
| `profiles/` | Block and item classification profiles |
| `exporters/` | The KubeJS runtime exporter for scripted packs |
| `tests/` | Unit, firmware, conformance, scenario and API tests |
| `client/` | Your copy of the Minecraft client files. Never committed; see [client/README.md](client/README.md). |

`./taas.sh check` runs every quality gate; `./taas.sh sim all` runs the whole-system scenarios on the simulator.

## License
No license. All rights reserved. See [LICENSE.md](LICENSE.md).
