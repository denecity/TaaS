"""BlueprintService: storage, mapping, targets and the preview; the build_blueprint expander (P10)."""

from __future__ import annotations

import pytest

from taas.app import build_services
from taas.blueprints import BlueprintService, Placement
from taas.builtin_plugins.minecraft import PLACEMENT_RULES
from taas.core import BlockPos, Bus, Config, NotFound, Rotation, ValidationFailed, Vec3, VirtualClock
from taas.world import Source
from tests.support.schematics import HOUSE_SIZE, house, write_schem, write_structure
from tests.support.worldhooks import world_model

HOUSE_BOM = {
    "minecraft:cobblestone": 49,
    "minecraft:furnace": 1,
    "minecraft:glass": 3,
    "minecraft:oak_log": 17,
    "minecraft:oak_planks": 50,
    "minecraft:oak_slab": 35,
    "minecraft:oak_stairs": 14,
    "minecraft:torch": 1,
}


def _service(vclock: VirtualClock) -> BlueprintService:
    bus = Bus(vclock)
    world, _registry = world_model(vclock, bus)
    return BlueprintService(vclock, bus, None, None, world, rules=lambda: [PLACEMENT_RULES])


async def test_preview_counts_materials_and_placeability(vclock: VirtualClock) -> None:
    svc = _service(vclock)
    meta = await svc.import_file(write_schem(house(), HOUSE_SIZE), "house.schem")
    assert svc.list() == [meta] and meta.size == HOUSE_SIZE
    preview = await svc.preview(meta.id, Placement(x=0, y=64, z=0))
    assert preview.bom == HOUSE_BOM
    by_block = {r.block.split("[")[0]: r for r in preview.palette}
    assert by_block["minecraft:oak_door"].placeability == "impossible"
    assert by_block["minecraft:wall_torch"].placeability == "approximate"
    assert by_block["minecraft:wall_torch"].item == "minecraft:torch"
    assert preview.unknown_cells == 7 * 5 * 7
    assert (preview.box.min, preview.box.max) == (Vec3(0, 64, 0), Vec3(6, 68, 6))
    assert preview.est_time_s > 0 and preview.est_fuel > 0


async def test_preview_lists_conflicts(vclock: VirtualClock) -> None:
    svc = _service(vclock)
    meta = await svc.import_file(write_schem(house(), HOUSE_SIZE), "house.schem")
    w = svc.world
    for x in range(7):
        for y in range(64, 69):
            for z in range(7):
                w.set_block(BlockPos("minecraft:overworld", x, y, z), None, Source.INSPECT)
    w.set_block(BlockPos("minecraft:overworld", 3, 65, 3), "minecraft:dirt", Source.INSPECT)
    w.set_block(BlockPos("minecraft:overworld", 0, 64, 0), "minecraft:cobblestone", Source.INSPECT)
    w.set_block(BlockPos("minecraft:overworld", 1, 64, 1), "minecraft:chest", Source.INSPECT)
    preview = await svc.preview(meta.id, Placement(x=0, y=64, z=0))
    assert preview.unknown_cells == 0
    assert preview.conflicts_total == 2
    found = {(c.x, c.y, c.z): c for c in preview.conflicts}
    assert found[(3, 65, 3)].wanted == "minecraft:air" and not found[(3, 65, 3)].protected
    assert found[(1, 64, 1)].protected


async def test_targets_follow_the_placement(vclock: VirtualClock) -> None:
    svc = _service(vclock)
    meta = await svc.import_file(write_schem(house(), HOUSE_SIZE), "house.schem")
    p = Placement(x=100, y=70, z=-5, rotation=Rotation.CW_90)
    layer = await svc.targets(meta.id, p, y=73)
    assert len(layer) == 49 and all(t.pos.y == 73 for t in layer)
    beam = [t for t in layer if t.want.name == "minecraft:oak_log" and t.want.state_dict.get("axis") == "z"]
    assert len(beam) == 5 and all(t.pos.x == 100 for t in beam)
    assert all(t.action is not None and t.action.direction == "forward" for t in beam)
    whole = await svc.targets(meta.id, p)
    assert [t.pos.y for t in whole] == sorted(t.pos.y for t in whole)


async def test_mapping_and_delete(vclock: VirtualClock) -> None:
    svc = _service(vclock)
    data = write_structure({Vec3(0, 0, 0): "othermod:marble", Vec3(1, 0, 0): "minecraft:stone"}, Vec3(2, 1, 1))
    meta = await svc.import_file(data, "piece.nbt", name="Piece")
    assert meta.name == "Piece"
    await svc.set_mapping(meta.id, {"othermod:marble": "minecraft:polished_diorite"})
    preview = await svc.preview(meta.id, Placement(x=0, y=0, z=0))
    assert preview.bom == {"minecraft:polished_diorite": 1, "minecraft:stone": 1}
    await svc.set_mapping(meta.id, {"othermod:marble": ""})
    assert svc.meta(meta.id).mapping == {}
    await svc.delete(meta.id)
    with pytest.raises(NotFound):
        await svc.get(meta.id)


async def test_blueprints_persist_and_unknown_blocks_need_mapping(config: Config, vclock: VirtualClock) -> None:
    from tests.support.production import SNAP_ID, write_snapshot

    write_snapshot(config.data_dir / "content")
    services = await build_services(config, vclock, configure_logging=False)
    async with services.running():
        meta = await services.blueprints.import_file(write_schem(house(), HOUSE_SIZE), "house.schem")
        await services.content.set_active(SNAP_ID)
        preview = await services.blueprints.preview(meta.id, Placement(x=0, y=64, z=0))
        assert "minecraft:oak_stairs" in preview.unknown_blocks  # the test pack has no stairs
        assert "minecraft:oak_stairs" not in preview.bom
        assert preview.bom["minecraft:furnace"] == 1  # no block data, but an item of the same id
    again = await build_services(config, vclock, configure_logging=False)
    async with again.running():
        assert [m.id for m in again.blueprints.list()] == [meta.id]
        bp = await again.blueprints.get(meta.id)
        assert bp.size == HOUSE_SIZE


async def test_build_blueprint_expands_to_layers(config: Config, vclock: VirtualClock) -> None:
    services = await build_services(config, vclock, configure_logging=False)
    async with services.running():
        meta = await services.blueprints.import_file(write_schem(house(), HOUSE_SIZE), "house.schem")
        swarm = await services.swarms.create("builders")
        params = {"blueprint_id": meta.id, "x": 0, "y": 64, "z": 0}
        with pytest.raises(ValidationFailed, match="storage"):
            await services.tasks.create_goal(swarm.id, "build_blueprint", params)
        chest = await services.swarms.add_container(x=-3, y=64, z=0, role="storage", owner_swarm_id=swarm.id)
        await services.swarms.update(swarm.id, storage=[chest.id])
        goal = await services.tasks.create_goal(
            swarm.id, "build_blueprint", {**params, "sections": 2, "min_section_width": 3}
        )
        tasks = list(services.tasks.graph(goal.graph_id).tasks.values())
        by_skill: dict[str, int] = {}
        for t in tasks:
            by_skill[t.skill] = by_skill.get(t.skill, 0) + 1
        assert by_skill == {"clear_area": 2, "build_layer": 10, "verify_build": 1}
        layers = sorted((t for t in tasks if t.skill == "build_layer"), key=lambda t: t.params["layer_y"])
        first, second = layers[0], layers[2]
        assert first.params["layer_y"] == 64 and second.params["layer_y"] == 65
        ids = {t.id: t for t in tasks}
        assert {ids[d].skill for d in first.depends_on} == {"clear_area"}
        assert {ids[d].params["layer_y"] for d in second.depends_on} == {64}


async def test_build_blueprint_gathers_missing_materials(config: Config, vclock: VirtualClock) -> None:
    from tests.support.production import SNAP_ID, write_snapshot

    write_snapshot(config.data_dir / "content")
    services = await build_services(config, vclock, configure_logging=False)
    async with services.running():
        await services.content.set_active(SNAP_ID)
        grid = {Vec3(x, 0, z): "minecraft:furnace[facing=north]" for x in range(2) for z in range(2)}
        meta = await services.blueprints.import_file(write_structure(grid, Vec3(2, 1, 2)), "furnaces.nbt")
        swarm = await services.swarms.create("builders")
        chest = await services.swarms.add_container(x=-3, y=64, z=0, role="storage", owner_swarm_id=swarm.id)
        await services.swarms.update(swarm.id, storage=[chest.id])
        params = {"blueprint_id": meta.id, "x": 0, "y": 64, "z": 0, "gather": True, "clear": False}
        goal = await services.tasks.create_goal(swarm.id, "build_blueprint", params)
        tasks = {t.id: t for t in services.tasks.graph(goal.graph_id).tasks.values()}
        skills = sorted({t.skill for t in tasks.values()})
        assert {"mine_resource", "craft_in_turtle", "build_layer", "verify_build"} <= set(skills)
        layer = next(t for t in tasks.values() if t.skill == "build_layer")
        assert {tasks[d].skill for d in layer.depends_on} >= {"craft_in_turtle"}
