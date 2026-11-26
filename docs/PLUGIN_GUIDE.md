# Plugin guide

Plugins teach TaaS about a mod: its recipe types, its machines, how turtles operate them, which of its blocks are dangerous, how its quests are stored. The core knows nothing mod-specific beyond vanilla, ComputerCraft, Advanced Peripherals and FTB Quests, and those four are plugins too (`src/taas/builtin_plugins/`). Read them alongside this guide.

The worked example is [`docs/examples/plugins/crushers/`](examples/plugins/crushers/): a made-up mod with a single-block crusher that is run by the generic inventory-machine skill. `tests/unit/plugins/test_example.py` loads it and checks that it works.

## 1. Layout and loading

A plugin is a folder with a manifest and a Python package:

```
plugins/
└── crushers/
    ├── plugin.toml
    └── __init__.py      # defines register(ctx)
```

TaaS looks for plugins in the built-in package and in every folder listed in `plugins.paths` (`taas.toml`, default `plugins/`). Copy the example folder into `plugins/` to try it.

```toml
# plugin.toml
id = "crushers"              # lowercase, unique
name = "Crushers (example)"
version = "1.0.0"
api = 1                      # plugin API version; other versions are refused with a reason
requires_mods = ["crushers"] # mod ids from the content snapshot
after = ["minecraft"]        # register after these (and allowed to override their entries)
description = "..."
```

**Activation.** With a content snapshot, a plugin is active only if every mod in `requires_mods` is in it. Without a snapshot, every plugin is active (nothing can be checked). When the snapshot changes, all plugins are re-activated and every registry is rebuilt from scratch, without a restart. `plugins.disabled` in `taas.toml` switches plugins off by id.

**Isolation.** `register(ctx)` runs once per activation. Its registrations are staged and applied only if it returns without an exception. A failing plugin is reported as inactive, with the error, on **Settings → Plugins**, and the others carry on. Two plugins registering the same key is an error for the second one, unless it lists the first in `after`.

## 2. What you can register

`ctx` is a `taas.plugins.PluginContext`. Every registration records the plugin id, so the UI can show where things come from.

| Call | Registers |
|---|---|
| `register_recipe_adapter(type, fn)` | A parser for one recipe type: `fn(recipe_id, json, AdapterContext) -> Recipe | list[Recipe] | None` |
| `register_machine_type(MachineType)` | A machine: its block or structure, footprint, item ports, access style |
| `register_process_type(ProcessType)` | How a recipe type is carried out: which machine types, which skill, timing, fuel |
| `register_skill(skill)` | A new skill, made with the `taas.skills.skill` decorator (core skills can't be replaced) |
| `register_goal_expander(kind, GoalExpander)` | A new goal kind: its parameter model and how it expands into tasks |
| `register_profile_rules([ProfileRule])` | Default block and item categories (the active profile's own rules win) |
| `register_placement_rules([PlacementRule])` | How the blueprint engine places this mod's blocks (facing, axis, impossible, ...) |
| `register_peripheral_type(name, cls)` | A typed wrapper for a peripheral type |
| `register_capability_probe(fn)` | Derives turtle capabilities from equipment and peripherals |
| `register_progression_source(reader)` | A quest-book format |
| `register_content_reader(reader)` | Extra content outside the standard data folders |
| `register_icon_hint(item, hint)` | Rendering help for an item whose model can't be drawn generically |

`ctx.services` gives read-only facades of content, world and registry; `ctx.log` is a logger named after the plugin. Plugins never reach the database or the turtle gateway directly. Import from the public packages (`taas.content`, `taas.processes`, `taas.skills`, `taas.tasks`, `taas.core`, `taas.blueprints`, `taas.world`), not from their modules.

## 3. Recipes

Recipes are read from every mod jar's `data/*/recipe(s)/` folder (and from the KubeJS export). Each JSON goes to the adapter for its `type`. Types without an adapter go through a generic fallback marked `heuristic`, and the import report lists them. The planner still uses those recipes, but at three times the cost, and they have no process type until a plugin adds one.

```python
from taas.content import AdapterContext, Recipe, RecipeError, parse_ingredient, parse_output

def crushing(rid: str, doc: dict, ctx: AdapterContext) -> Recipe:
    if "ingredient" not in doc or "result" not in doc:
        raise RecipeError(f"{rid}: needs ingredient and result")   # counted as a recipe error in the report
    return Recipe(
        id=rid,
        type="crushers:crushing",
        inputs=[parse_ingredient(doc["ingredient"])],    # items, tags, lists, NeoForge ingredient types
        outputs=[parse_output(doc["result"])],
        duration_ticks=doc.get("time"),
        process_type="crushers:crushing",                # which ProcessType runs it
        source=ctx.source,
        raw=doc,
    )
```

Return `None` to skip a recipe, or a list when one JSON describes several recipes. Use the `parse_*` helpers: they know every ingredient shape found in the wild. `ctx.tags` has the resolved item tags if you need to look inside one.

## 4. Machines and processes

The production chain is **item → recipe → process type → machine type → machine instance → skill**. A plugin provides the middle two, and usually reuses a core skill:

```python
from taas.core import Face
from taas.processes import MachineType, PortSpec, ProcessType

CRUSHER = MachineType(
    id="crushers:crusher",
    title="Crusher",
    kind="block",                  # block | multiblock (built from `structure`, a blueprint id) | turtle
    block="crushers:crusher",      # single-block machines are placed from storage by `place_machine`
    ports=[
        PortSpec(name="input", face=Face.UP, role="insert"),      # the turtle drops in from above
        PortSpec(name="output", face=Face.DOWN, role="extract"),  # and sucks the result from below
    ],
    access="drop_suck",
)

CRUSHING = ProcessType(
    id="crushers:crushing",
    machine_types=["crushers:crusher"],
    skill="operate_inventory_machine",
    timing="poll_output",
    time_s_per_item=5,
)
```

Ports name a machine cell (`offset` from the anchor, before rotation) and the face a turtle acts on. The core skills that operate machines look ports up by name:

| Skill | For |
|---|---|
| `operate_inventory_machine` | Item `input` and `output` ports, no fuel (the generic case) |
| `operate_furnace_like` | `input`, `fuel` and `output` ports, fuel from `ProcessType.fuel` |
| `craft_in_turtle` | Crafting in a crafty turtle (`kind="turtle"` machines are never placed) |
| `run_process` | Dispatches a recipe to its process type's skill |

A process type with `skill=None` is **manual**: the planner still uses it, and the task waits for the operator (it shows as blocked, with what to do). That is the honest answer for machines turtles can't run yet.

With these registered, the planner can use the mod's recipes. **Machines** lists the type, **Items → Obtain** plans through it, and if no crusher exists yet, the plan includes crafting one and a `place_machine` task.

Machines that need more than dropping and sucking (fluids, energy, right-clicks, peripherals, multiblock activation) get their own skill, registered by the plugin and named in the process type.

## 5. Skills

A skill is an async function that drives one turtle through a `SkillContext`:

```python
from pydantic import BaseModel
from taas.skills import SkillContext, skill

class PressParams(BaseModel):
    machine_id: str
    batches: int = 1

@skill(
    name="operate_press",
    params=PressParams,                 # its JSON schema becomes the form in Staging
    description="Run a recipe in a press.",
    requires={"can_dig"},               # turtle capabilities the scheduler checks
    min_fuel=100, free_slots=2,         # checked before the task starts
)
async def operate_press(ctx: SkillContext, p: PressParams) -> dict:
    done = int((ctx.restored or {}).get("done", 0))   # resume after a restart
    while done < p.batches:
        ...                                           # ctx.path / ctx.turtle / ctx.world / ctx.reservations
        done += 1
        await ctx.checkpoint({"done": done})
        await ctx.progress(done / p.batches)
    return {"batches": done}
```

What `ctx` offers:
- `ctx.turtle`: the driver (`forward`, `dig`, `place`, `inspect`, `suck`, `drop`, `exec`, ...); every action returns an `ActionResult` (`ok`, `reason`).
- `ctx.path.go_to(...)` / `ctx.walker`: pathfinding that honours reservations, block categories and the swarm's dig policy.
- `ctx.world`, `ctx.registry`, `ctx.category(name)`: the world model and categories.
- `ctx.reserve(...)` / `ctx.release(...)`: claim cells so other turtles keep out.
- `ctx.checkpoint(state)` and `ctx.restored`: make the skill resumable. A skill must be able to start again from its last checkpoint.
- `ctx.progress(fraction, note)`: the progress bar in Fleet and Staging.
- `ctx.need_help(reason)`: stop and block the task for the operator. `ctx.yield_for_maintenance(reason)` lets the scheduler refuel or unload first.
- `ctx.spawn(TaskSpec)` and `ctx.run(skill, params)`: create follow-up tasks or call another skill inline.
- `ctx.services`: higher-level services (processes, content).

Skills must not sleep with `asyncio.sleep` or read the wall clock: use `ctx.clock`, so the same skill runs in virtual time in the simulator. Write a scenario test that runs your skill on the simulator (`tests/scenarios/` shows how) before trying it in game.

## 6. Goal kinds

A goal kind turns operator intent into tasks:

```python
from taas.skills import TaskSpec
from taas.tasks import ExpandContext, GoalExpander

def expand(p: PressAllParams, ctx: ExpandContext) -> list[TaskSpec]:
    return [TaskSpec(title=f"Press {i + 1}", skill="operate_press", params={"machine_id": m}, key=f"press{i}")
            for i, m in enumerate(p.machines)]

ctx.register_goal_expander("press_all", GoalExpander(kind="press_all", params=PressAllParams,
                                                     description="Run every press once.", fn=expand))
```

`TaskSpec.depends_on` takes other specs' `key`s. The kind then appears in **Staging → Goal**, with a form built from `params`.

## 7. Categories, placement, progression

- **Profile rules:** classify the mod's blocks (`protected` for machines and pipes turtles must never dig, `dangerous` for hazards, `valuable` for ores, `container` for inventories). The operator's profile and overrides still win.
- **Placement rules:** tell the blueprint engine how a block's state is produced (`facing_placer`, `stairs`, `axis`, `slab`), approximated (`place_as`) or impossible (with a reason). Blocks no rule covers are placed from above without orientation, and only their name is verified.
- **Progression sources:** readers for quest formats other than FTB Quests and advancements; see `builtin_plugins/ftbquests`.

## 8. Checklist

1. `plugin.toml` with `requires_mods` set, so the plugin stays out of packs without the mod.
2. Recipe adapters for the mod's recipe types (the import report's "unknown recipe types" list is the to-do list).
3. Machine and process types. Use a core skill where the machine is a plain inventory, and mark the rest manual until a skill exists.
4. Profile and placement rules for the mod's blocks.
5. Tests: load the plugin with `PluginLoader` (see `tests/unit/plugins/test_example.py`), feed the adapters real recipe JSON from the mod, and run any new skill in a simulator scenario.
6. Check the things only the real game can show (port faces, timings) in game, and write them down.
