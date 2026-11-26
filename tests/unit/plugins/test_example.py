"""The example plugin of docs/PLUGIN_GUIDE.md loads, and what it registers works with the rest of the system."""

from __future__ import annotations

from pathlib import Path

from taas.content import AdapterContext, Recipe
from taas.plugins import PluginLoader
from taas.processes import MachineType, ProcessRegistry, ProcessType
from taas.skills import CORE_SKILLS

EXAMPLES = Path(__file__).resolve().parents[3] / "docs" / "examples" / "plugins"


def test_example_plugin_registers_a_working_machine() -> None:
    loader = PluginLoader(builtin_package="taas.builtin_plugins", paths=[EXAMPLES])

    # Without the mod in the snapshot the plugin stays off; the vanilla plugin it orders itself after is on.
    loader.activate({"minecraft"})
    status = {s.id: s for s in loader.statuses}
    assert status["minecraft"].active
    assert not status["crushers"].active and "crushers" in (status["crushers"].reason or "")

    reg = loader.activate({"minecraft", "crushers"})
    status = {s.id: s for s in loader.statuses}
    assert status["crushers"].active, status["crushers"].reason
    assert status["crushers"].registrations == {"recipe_adapters": 1, "machine_types": 1, "process_types": 1}

    adapter = reg.recipe_adapters.get("crushers:crushing")
    assert adapter is not None
    doc = {
        "type": "crushers:crushing",
        "ingredient": {"item": "minecraft:cobblestone"},
        "result": {"id": "minecraft:gravel", "count": 2},
        "time": 60,
    }
    recipe = adapter("crushers:gravel", doc, AdapterContext())
    assert isinstance(recipe, Recipe)
    assert recipe.outputs[0].item == "minecraft:gravel" and recipe.outputs[0].count == 2
    assert recipe.duration_ticks == 60

    processes = ProcessRegistry(reg.machine_types.values, reg.process_types.values)
    proc = processes.process_for(recipe)
    assert isinstance(proc, ProcessType) and not proc.manual
    machine = processes.machine_type(proc.machine_types[0])
    assert isinstance(machine, MachineType) and machine.block == "crushers:crusher"
    assert machine.port("input") is not None and machine.port("output") is not None and machine.port("fuel") is None
    assert proc.skill in {s.name for s in CORE_SKILLS}
