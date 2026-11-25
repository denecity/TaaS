from __future__ import annotations

from taas.core import Box, Face, Heading, Mirror, Rotation, Transform, Vec3, id_prefix, is_id, new_id, section_of
from taas.core.resources import ResourceLocation


def test_vec_arithmetic_and_hash() -> None:
    a, b = Vec3(1, 2, 3), Vec3(-1, 0, 5)
    assert a + b == Vec3(0, 2, 8)
    assert a - b == Vec3(2, 2, -2)
    assert len({a, Vec3(1, 2, 3)}) == 1
    assert a.manhattan(b) == 6
    assert sorted(a.neighbors())[0] == Vec3(0, 2, 3)


def test_heading() -> None:
    assert Heading.NORTH.delta == Vec3(0, 0, -1)
    assert Heading.EAST.delta == Vec3(1, 0, 0)
    assert Heading.NORTH.right() == Heading.EAST
    assert Heading.NORTH.left() == Heading.WEST
    assert Heading.SOUTH.opposite() == Heading.NORTH
    assert Heading.parse("w") == Heading.WEST
    assert Heading.parse("east") == Heading.EAST
    assert Heading.NORTH.turns_to(Heading.WEST) == -1
    assert Heading.NORTH.turns_to(Heading.SOUTH) == 2
    assert Heading.from_delta(Vec3(0, 0, 1)) == Heading.SOUTH
    assert Face.NORTH.heading == Heading.NORTH
    assert Face.UP.opposite() == Face.DOWN


def test_rotation_of_positions() -> None:
    v = Vec3(0, 0, -1)  # one block north
    assert Rotation.CW_90.apply(v) == Vec3(1, 0, 0)  # east
    assert Rotation.CW_180.apply(v) == Vec3(0, 0, 1)
    assert Rotation.CCW_90.apply(v) == Vec3(-1, 0, 0)
    p = Vec3(3, 7, 2)
    for r in Rotation:
        assert r.inverse().apply(r.apply(p)) == p
    assert Rotation.CW_90.then(Rotation.CW_180) == Rotation.CCW_90


def test_rotation_of_states() -> None:
    stairs = {"facing": "north", "half": "bottom", "shape": "straight"}
    assert Rotation.CW_90.apply_state(stairs)["facing"] == "east"
    assert Rotation.CW_180.apply_state(stairs)["half"] == "bottom"
    assert Rotation.CW_90.apply_state({"axis": "x"}) == {"axis": "z"}
    assert Rotation.CW_180.apply_state({"axis": "x"}) == {"axis": "x"}
    assert Rotation.CW_90.apply_state({"axis": "y"}) == {"axis": "y"}
    assert Rotation.CW_90.apply_state({"rotation": "15"}) == {"rotation": "3"}
    assert Rotation.CW_90.apply_state({"shape": "north_south"}) == {"shape": "east_west"}
    assert Rotation.CW_90.apply_state({"shape": "ascending_north"}) == {"shape": "ascending_east"}
    fence = {"north": "true", "east": "false", "south": "false", "west": "false"}
    assert Rotation.CW_90.apply_state(fence) == {"north": "false", "east": "true", "south": "false", "west": "false"}


def test_mirror_of_states_and_positions() -> None:
    assert Mirror.LEFT_RIGHT.apply(Vec3(1, 2, 3)) == Vec3(1, 2, -3)
    assert Mirror.FRONT_BACK.apply(Vec3(1, 2, 3)) == Vec3(-1, 2, 3)
    assert Mirror.LEFT_RIGHT.apply_state({"facing": "north"}) == {"facing": "south"}
    assert Mirror.LEFT_RIGHT.apply_state({"facing": "east"}) == {"facing": "east"}
    assert Mirror.FRONT_BACK.apply_state({"facing": "east", "shape": "inner_left"}) == {
        "facing": "west",
        "shape": "inner_right",
    }
    assert Mirror.FRONT_BACK.apply_state({"hinge": "left"}) == {"hinge": "right"}
    assert Mirror.LEFT_RIGHT.apply_state({"shape": "south_east"}) == {"shape": "north_east"}
    assert Mirror.LEFT_RIGHT.apply_state({"rotation": "0"}) == {"rotation": "8"}
    assert Mirror.FRONT_BACK.apply_state({"rotation": "4"}) == {"rotation": "12"}


def test_transform_composes_mirror_rotate_translate() -> None:
    t = Transform(offset=Vec3(10, 0, 10), rotation=Rotation.CW_90, mirror=Mirror.FRONT_BACK)
    assert t.apply(Vec3(1, 0, 0)) == Vec3(10, 0, 9)
    assert t.apply_state({"facing": "east"}) == {"facing": "north"}  # mirrored to west, then turned clockwise
    assert t.apply_heading(Heading.EAST) == Heading.NORTH


def test_box() -> None:
    b = Box.of(Vec3(2, 0, 2), Vec3(0, 1, 0))
    assert b.size == Vec3(3, 2, 3)
    assert b.volume == 18
    assert len(list(b)) == 18
    assert b.contains(Vec3(1, 1, 1))
    assert not b.contains(Vec3(3, 0, 0))
    assert b.intersection(Box.of(Vec3(2, 1, 2), Vec3(5, 5, 5))) == Box.of(Vec3(2, 1, 2), Vec3(2, 1, 2))
    assert section_of(Vec3(-1, 15, 16)) == (-1, 0, 1)


def test_ids_and_resources() -> None:
    i = new_id("task")
    assert is_id(i, "task")
    assert id_prefix(i) == "task"
    assert id_prefix("task_xyz") is None
    assert ResourceLocation("Stone") == "minecraft:stone"
    assert ResourceLocation("create:zinc_ore").namespace == "create"
    assert ResourceLocation.parse("bad id!") is None
