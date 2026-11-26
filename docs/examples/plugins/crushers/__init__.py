"""Example plugin (docs/PLUGIN_GUIDE.md): the made-up mod "crushers" adds a crusher block that turns cobblestone
into gravel and gravel into sand. It takes items from the top and gives the result from below, like a hopper-fed
machine, so the generic `operate_inventory_machine` skill can run it. Tested in tests/unit/plugins/test_example.py.
"""

from __future__ import annotations

from typing import Any

from taas.content import AdapterContext, Recipe, RecipeError, parse_ingredient, parse_output
from taas.core import Face
from taas.plugins import PluginContext
from taas.processes import MachineType, PortSpec, ProcessType

RECIPE_TYPE = "crushers:crushing"

CRUSHER = MachineType(
    id="crushers:crusher",
    title="Crusher",
    kind="block",
    block="crushers:crusher",  # placed from storage by `place_machine`, like a furnace
    ports=[
        # The turtle drops into the top face (standing above) and sucks from the bottom face (standing below).
        PortSpec(name="input", face=Face.UP, role="insert"),
        PortSpec(name="output", face=Face.DOWN, role="extract"),
    ],
    access="drop_suck",
    build_notes="Needs free cells above and below for the turtle.",
)

CRUSHING = ProcessType(
    id=RECIPE_TYPE,
    machine_types=[CRUSHER.id],
    skill="operate_inventory_machine",  # no fuel port, so no fuel
    batch="stackable",
    timing="poll_output",  # wait until the output shows up instead of trusting a fixed time
    time_s_per_item=5,
)


def crushing(rid: str, doc: dict[str, Any], ctx: AdapterContext) -> Recipe:
    """`{"type": "crushers:crushing", "ingredient": {...}, "result": {"id": ..., "count": n}, "time": ticks}`"""
    if "ingredient" not in doc or "result" not in doc:
        raise RecipeError(f"{rid}: needs ingredient and result")
    time = doc.get("time")
    return Recipe(
        id=rid,
        type=RECIPE_TYPE,
        inputs=[parse_ingredient(doc["ingredient"])],
        outputs=[parse_output(doc["result"])],
        duration_ticks=int(time) if isinstance(time, int) else None,
        process_type=RECIPE_TYPE,
        source=ctx.source,
        raw=doc,
    )


def register(ctx: PluginContext) -> None:
    ctx.register_recipe_adapter(RECIPE_TYPE, crushing)
    ctx.register_machine_type(CRUSHER)
    ctx.register_process_type(CRUSHING)
    ctx.log.info("crusher support registered")
