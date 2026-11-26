"""Transforms and placement rules, checked against the simulator's placement matrix (P10)."""

from __future__ import annotations

import pytest
from hypothesis import given
from hypothesis import strategies as st

from taas.blueprints import Placement, PlacementRule, matches, parse_state_string, plan_placement
from taas.builtin_plugins.minecraft import PLACEMENT_RULES
from taas.core import Heading, Mirror, Rotation, Vec3
from taas.sim.blocks import placed_state
from taas.world import BlockState
from tests.support.schematics import house

HEADINGS = ("north", "east", "south", "west")


def _state(s: str) -> BlockState:
    return BlockState.of(*parse_state_string(s))


def simulate(b: BlockState) -> list[BlockState]:
    """What the simulated turtle places for each way the plan allows."""
    a = plan_placement(b, PLACEMENT_RULES)
    out: list[BlockState] = []
    for opt in a.options:
        headings = [opt.heading.name.lower()] if opt.heading is not None else list(HEADINGS)
        out.extend(BlockState.of(a.block, placed_state(a.block, h, a.direction)) for h in headings)
    return out


@pytest.mark.parametrize(
    ("state", "placeability"),
    [
        ("minecraft:stone", "ok"),
        ("minecraft:oak_log[axis=y]", "ok"),
        ("minecraft:oak_log[axis=x]", "ok_oriented"),
        ("minecraft:spruce_log[axis=z]", "ok_oriented"),
        ("minecraft:quartz_pillar[axis=z]", "ok_oriented"),
        ("minecraft:oak_stairs[facing=west,half=bottom,shape=straight]", "ok_oriented"),
        ("minecraft:furnace[facing=east,lit=false]", "ok_oriented"),
        ("minecraft:chest[facing=north,type=single]", "ok_oriented"),
        ("minecraft:white_glazed_terracotta[facing=south]", "ok_oriented"),
        ("minecraft:oak_slab[type=bottom]", "ok"),
        ("minecraft:oak_slab[type=top]", "ok_oriented"),
    ],
)
def test_placeable_states_come_out_as_planned(state: str, placeability: str) -> None:
    b = _state(state)
    a = plan_placement(b, PLACEMENT_RULES)
    assert a.placeability == placeability
    assert a.options
    for got in simulate(b):
        assert matches(a.block, a.expected, got), (state, got)
        assert matches(b.name or "", a.expected, got)


@pytest.mark.parametrize(
    ("state", "placeability", "block"),
    [
        ("minecraft:oak_door[half=lower,facing=north]", "impossible", "minecraft:oak_door"),
        ("minecraft:red_bed[part=head,facing=east]", "impossible", "minecraft:red_bed"),
        ("minecraft:tall_grass[half=upper]", "impossible", "minecraft:tall_grass"),
        ("minecraft:stone[waterlogged=true]", "impossible", "minecraft:stone"),
        ("minecraft:water[level=0]", "impossible", "minecraft:water"),
        ("minecraft:wall_torch[facing=east]", "approximate", "minecraft:torch"),
        ("minecraft:ladder[facing=east]", "approximate", "minecraft:ladder"),
        ("minecraft:oak_stairs[facing=east,half=top]", "approximate", "minecraft:oak_stairs"),
        ("minecraft:oak_slab[type=double]", "approximate", "minecraft:oak_slab"),
        ("minecraft:observer[facing=up]", "approximate", "minecraft:observer"),
    ],
)
def test_impossible_and_approximate_states(state: str, placeability: str, block: str) -> None:
    a = plan_placement(_state(state), PLACEMENT_RULES)
    assert (a.placeability, a.block) == (placeability, block)
    assert a.reason


def test_first_matching_rule_wins_and_unmatched_blocks_are_plain() -> None:
    rules = [PlacementRule(pattern=r"mod:.*", kind="impossible", reason="no"), *PLACEMENT_RULES]
    assert plan_placement(_state("mod:thing"), rules).placeability == "impossible"
    a = plan_placement(_state("mod2:thing[color=red]"), PLACEMENT_RULES)
    assert (a.direction, a.placeability, a.expected) == ("down", "ok", {})


def test_derived_properties_are_not_compared() -> None:
    got = _state("minecraft:oak_stairs[facing=north,half=bottom,shape=outer_left,waterlogged=false]")
    assert matches("minecraft:oak_stairs", {"facing": "north", "half": "bottom", "shape": "straight"}, got)
    assert not matches("minecraft:oak_stairs", {"facing": "south"}, got)
    assert not matches("minecraft:spruce_stairs", {}, got)


def test_placement_transforms_positions_and_states() -> None:
    p = Placement(x=10, y=64, z=20, rotation=Rotation.CW_90)
    assert p.to_world(Vec3(0, 0, 0)) == Vec3(10, 64, 20)
    assert p.to_world(Vec3(0, 0, -1)) == Vec3(11, 64, 20)  # north turns east
    assert p.state(_state("minecraft:oak_stairs[facing=north,half=bottom]")).state_dict["facing"] == "east"
    assert p.state(_state("minecraft:oak_log[axis=x]")).state_dict["axis"] == "z"
    m = Placement(x=0, y=0, z=0, mirror=Mirror.LEFT_RIGHT)
    assert m.to_world(Vec3(1, 2, 3)) == Vec3(1, 2, -3)
    assert m.state(_state("minecraft:furnace[facing=north]")).state_dict["facing"] == "south"
    box = Placement(x=0, y=64, z=0, rotation=Rotation.CW_180).box(Vec3(7, 5, 3))
    assert (box.min, box.max) == (Vec3(-6, 64, -2), Vec3(0, 68, 0))


@given(
    st.sampled_from(list(Rotation)),
    st.sampled_from(list(Mirror)),
    st.sampled_from(sorted({s for s in house().values() if s != "minecraft:air"})),
)
def test_house_states_survive_every_transform(rotation: Rotation, mirror: Mirror, state: str) -> None:
    """Whatever the rotation and mirror, a placeable cell comes out as the transformed state asks."""
    b = Placement(x=0, y=0, z=0, rotation=rotation, mirror=mirror).state(_state(state))
    a = plan_placement(b, PLACEMENT_RULES)
    if a.placeability == "impossible":
        return
    for got in simulate(b):
        assert matches(a.block, a.expected, got)
    if a.placeability != "approximate":
        want = {k: v for k, v in b.state_dict.items() if k in a.expected}
        assert want == a.expected


def test_heading_options_point_at_the_target() -> None:
    a = plan_placement(_state("minecraft:oak_log[axis=x]"), PLACEMENT_RULES)
    for opt in a.options:
        assert opt.heading is not None
        assert opt.stand + opt.heading.delta == Vec3(0, 0, 0)
    up = plan_placement(_state("minecraft:oak_slab[type=top]"), PLACEMENT_RULES)
    assert (up.direction, up.options[0].stand) == ("up", Vec3(0, -1, 0))
    furnace = plan_placement(_state("minecraft:furnace[facing=south]"), PLACEMENT_RULES)
    assert furnace.options[0].heading == Heading.NORTH
