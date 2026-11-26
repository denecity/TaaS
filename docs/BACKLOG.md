# Backlog

Work that is deliberately out of scope for the one-shot (IMPLEMENTATION_PLAN section 11), and follow-ups found while building it. Code that defers something refers to an entry by id (`# BACKLOG-7`).

| Id | Item | Extension point |
|---|---|---|
| BACKLOG-1 | Storage-bridge logistics (AE2 ME Bridge, RS Bridge, one API since Advanced Peripherals 0.8) | `processes.StockSource`, `fetch_items` backends |
| BACKLOG-2 | Base station: a stationary computer running the firmware, hosting Chat Box and Player Detector | Firmware runs on computers; `fleet` capabilities from peripherals |
| BACKLOG-3 | In-game chat commands through the Chat Box | `turtle.events` bus topic, LLM planner |
| BACKLOG-4 | Smart Glasses overlays (Overlay Module, world-space boxes and lines) | Firmware as another client kind, world model and reservations already in world coordinates |
| BACKLOG-5 | Companion mod exporter (NeoForge/Fabric) for packs without KubeJS | `taas-export` format v1 (IMPLEMENTATION_PLAN 5.4) |
| BACKLOG-6 | Automated smithing (`minecraft:smithing_transform`, `minecraft:smithing_trim`) | `register_machine_type`, `register_process_type` |
| BACKLOG-7 | Automated stonecutting (`minecraft:stonecutting`): the stonecutter has no inventory, so it needs a player-like interaction | `register_process_type` |
| BACKLOG-8 | Modded machines (Create, Mekanism, ...) as plugins | Plugin API v1, generic inventory machine; how-to and example in `docs/PLUGIN_GUIDE.md` |
| BACKLOG-9 | Procedural or algorithmic structures | `build_blueprint` accepts any `Blueprint` |
| BACKLOG-10 | Site selection for multiblock machines and machine layouts (today `place_machine` picks the nearest free known cell next to storage for single-block machines) | `place_machine` takes explicit `x`/`y`/`z`; `skills/core/processing.find_site` |
| BACKLOG-11 | Gamestages and other progression systems | `register_progression_source` |
| BACKLOG-12 | Upgrade swapping as tasks (equip a geo scanner, then the pickaxe again) | `TurtleAPI.equip_left/right`, capability probes |
| BACKLOG-13 | Block-entity data in blueprints (chest contents, sign text) | `Blueprint.block_entities` is kept on import |
| BACKLOG-14 | Waterlogged and multi-block-part placement (doors, beds, tall plants) | Placeability `impossible` today |
| BACKLOG-15 | Session recording and replay for regression tests against real turtle logs | `command_log` table |
| BACKLOG-16 | Custom ingredient types (`apotheosis:gem`, `l2core:potion`, ...): today a recipe using one is reported as `recipe_error` and skipped (43 of 34,650 in Craftoria) | An ingredient-type hook next to `register_recipe_adapter` |
| BACKLOG-17 | Recipe adapters for the most common modded types in the reference pack (`farmersdelight:cutting`, `create:*`, `mekanism:*`, `modern_industrialization:*`); the generic fallback reads them as `heuristic` today | `register_recipe_adapter` (BACKLOG-8 for the machines) |
| BACKLOG-18 | Smarter production scheduling: batching across goals, parallel process tasks on several machines, keeping a reserve of stock for running goals (stock is read at planning time today) | `PlanningService`, `tasks/production.py` |
| BACKLOG-19 | Container-to-container transfers through wired modems (`pushItems` across a network) instead of carrying items | `skills/core/containers.py` |
| BACKLOG-20 | Smarter building: support-aware ordering (torches and ladders after their wall, falling blocks after what holds them), top slabs inside a filled layer, fix-up tasks from `verify_build` differences | `skills/core/building.build_layer` (placement order), the `verify_build` result |
| BACKLOG-21 | Keep LLM repair proposals and chat sessions across restarts (they live in memory today) | `llm/service.LlmService.proposals` |
