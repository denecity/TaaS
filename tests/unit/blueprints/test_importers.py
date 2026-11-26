"""Blueprint importers: Sponge v2/v3, vanilla structures, Litematica (P10)."""

from __future__ import annotations

import pytest
from hypothesis import given
from hypothesis import strategies as st

from taas.blueprints import (
    AIR,
    IGNORE,
    Blueprint,
    BlueprintImportError,
    import_blueprint,
    parse_state_string,
    state_string,
)
from taas.blueprints.importers import _unpack_litematic  # pyright: ignore[reportPrivateUsage]
from taas.core import Vec3
from tests.support.schematics import (
    HOUSE_SIZE,
    VOID,
    house,
    pack_litematic,
    write_litematic,
    write_schem,
    write_structure,
)


def _grid_of(bp: Blueprint) -> dict[Vec3, str]:
    out: dict[Vec3, str] = {}
    for v, i in bp.cells():
        out[v] = state_string(bp.palette[i])
    return out


def _canon(s: str) -> str:
    name, props = parse_state_string(s)
    return f"{name}[{','.join(f'{k}={v}' for k, v in sorted(props.items()))}]" if props else name


def _same(a: dict[Vec3, str], b: dict[Vec3, str]) -> None:
    assert {k: _canon(v) for k, v in a.items()} == {k: _canon(v) for k, v in b.items()}


@pytest.mark.parametrize("version", [2, 3])
def test_schem_round_trip(version: int) -> None:
    g = house()
    bp = import_blueprint(write_schem(g, HOUSE_SIZE, version=version), "house.schem")
    assert bp.size == HOUSE_SIZE and bp.format == "schem" and bp.name == "house"
    assert bp.palette[AIR].is_air
    _same(_grid_of(bp), g)
    assert bp.at(Vec3(3, 1, 3)) is not None and bp.at(Vec3(3, 1, 3)).is_air  # pyright: ignore[reportOptionalMemberAccess]


def test_schem_with_large_palette_uses_multibyte_varints() -> None:
    size = Vec3(20, 1, 10)
    g = {Vec3(x, 0, z): f"minecraft:block_{x}_{z}" for x in range(20) for z in range(10)}  # 200 states > 127
    bp = import_blueprint(write_schem(g, size), "many.schem")
    _same(_grid_of(bp), g)


def test_structure_file_keeps_dont_care_cells() -> None:
    g = {
        Vec3(0, 0, 0): "minecraft:stone",
        Vec3(1, 0, 0): "minecraft:air",
        Vec3(2, 0, 0): VOID,
        Vec3(0, 1, 0): "minecraft:chest[facing=west,type=single,waterlogged=false]",
    }
    bp = import_blueprint(write_structure(g, Vec3(3, 2, 1)), "piece.nbt")
    assert bp.format == "nbt"
    assert int(bp.blocks[0, 0, 2]) == IGNORE  # structure void
    assert int(bp.blocks[1, 0, 1]) == IGNORE  # no entry at all
    assert bp.at(Vec3(2, 0, 0)) is None
    assert state_string(bp.at(Vec3(0, 0, 0))) == "minecraft:stone"  # pyright: ignore[reportArgumentType]
    assert bp.at(Vec3(1, 0, 0)).is_air  # pyright: ignore[reportOptionalMemberAccess]
    assert bp.block_entities and bp.block_entities[0]["pos"] == [0, 1, 0]
    assert len(bp.cells()) == 3


def test_litematic_merges_regions() -> None:
    g = house()
    regions = {
        "base": (Vec3(0, 0, 0), Vec3(7, 2, 7)),
        "top": (Vec3(0, 2, 0), Vec3(7, 3, 7)),
    }
    bp = import_blueprint(write_litematic(g, regions, negative="top"), "house.litematic")
    assert bp.format == "litematic" and sorted(bp.regions) == ["base", "top"]
    assert bp.size == HOUSE_SIZE
    _same(_grid_of(bp), g)


def test_litematic_regions_with_a_gap_leave_dont_care_cells() -> None:
    g = {Vec3(0, 0, 0): "minecraft:stone", Vec3(4, 0, 0): "minecraft:dirt"}
    regions = {"a": (Vec3(0, 0, 0), Vec3(1, 1, 1)), "b": (Vec3(4, 0, 0), Vec3(1, 1, 1))}
    bp = import_blueprint(write_litematic(g, regions), "two.litematic")
    assert bp.size == Vec3(5, 1, 1)
    assert [int(v) for v in bp.blocks[0, 0]] == [1, IGNORE, IGNORE, IGNORE, 2]


@given(st.lists(st.integers(min_value=0, max_value=6), min_size=1, max_size=200))
def test_litematic_bit_packing_round_trips(values: list[int]) -> None:
    assert _unpack_litematic(pack_litematic(values, 3), 3, len(values)) == values


@pytest.mark.parametrize(
    ("data", "name"),
    [
        (b"not nbt at all", "x.schem"),
        (b"\x1f\x8bgarbage", "x.nbt"),
        (b"", "x.litematic"),
    ],
)
def test_unreadable_files_are_refused(data: bytes, name: str) -> None:
    with pytest.raises(BlueprintImportError):
        import_blueprint(data, name)


def test_unknown_extension_is_refused() -> None:
    with pytest.raises(BlueprintImportError, match="unsupported"):
        import_blueprint(write_schem({}, Vec3(1, 1, 1)), "x.zip")


def test_empty_structure_is_refused() -> None:
    with pytest.raises(BlueprintImportError, match="empty"):
        import_blueprint(write_structure({}, Vec3(0, 1, 1)), "x.nbt")


def test_storage_round_trip() -> None:
    bp = import_blueprint(
        write_structure({Vec3(0, 0, 0): "minecraft:stone", Vec3(1, 0, 0): VOID}, Vec3(2, 1, 1)), "s.nbt"
    )
    bp.id = "bp_1"
    again = Blueprint.load(bp.meta(), bp.data())
    assert again.size == bp.size and (again.blocks == bp.blocks).all()
    assert [state_string(b) for b in again.palette] == [state_string(b) for b in bp.palette]
    assert again.meta().counts == bp.meta().counts and bp.meta().solid == 1
