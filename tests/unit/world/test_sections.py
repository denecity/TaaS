from __future__ import annotations

from hypothesis import given, settings
from hypothesis import strategies as st

from taas.core import Vec3
from taas.world import (
    AIR,
    BlockState,
    Section,
    Source,
    index_pos,
    keys_in,
    local_index,
    section_box,
    section_key,
    should_apply,
)


def test_coordinates_round_trip_with_negatives() -> None:
    for v in (Vec3(0, 0, 0), Vec3(-1, -64, -1), Vec3(17, 319, -33), Vec3(-16, 15, 16)):
        key = section_key(v)
        assert index_pos(key, local_index(v)) == v
        assert section_box(key).contains(v)
    assert section_key(Vec3(-1, 0, 0)) == (-1, 0, 0)


def test_keys_in_box() -> None:
    from taas.core import Box

    keys = list(keys_in(Box(Vec3(-1, 0, 0), Vec3(16, 0, 0))))
    assert keys == [(-1, 0, 0), (0, 0, 0), (1, 0, 0)]


def test_encode_decode_round_trip() -> None:
    s = Section((1, -2, 3))
    stone = BlockState.of("minecraft:stone")
    stairs = BlockState.of("minecraft:oak_stairs", {"facing": "north", "half": "bottom"})
    s.set(0, stone, Source.INSPECT, 10)
    s.set(4095, stairs, Source.GEO_SCAN, 20)
    s.set(100, AIR, Source.INFERRED, 30)
    s.set(5, BlockState.of("minecraft:dirt"), Source.INSPECT, 1)
    s.set(5, stone, Source.INSPECT, 2)  # dirt now unused: dropped by compact
    out = Section.decode(s.key, s.encode())
    assert out.cell(0) == s.cell(0)
    assert out.cell(4095).block.state_dict == {"facing": "north", "half": "bottom"}
    assert out.cell(100).source == Source.INFERRED and out.cell(100).block.is_air
    assert not out.cell(1).known
    assert out.known_count() == 4
    assert BlockState.of("minecraft:dirt") not in out.palette
    assert out.updated_at == 30


def test_update_rules() -> None:
    # inspect overrides everything at the same time; newer wins
    assert should_apply(Source.GEO_SCAN, 10, Source.INSPECT, 10)
    assert not should_apply(Source.INSPECT, 10, Source.GEO_SCAN, 10)
    # a geo scan doesn't override a more recent inspect, but does override an older one
    assert not should_apply(Source.INSPECT, 20, Source.GEO_SCAN, 10)
    assert should_apply(Source.INSPECT, 10, Source.GEO_SCAN, 20)
    # dig after inspect (same millisecond is impossible in practice, a later one wins)
    assert should_apply(Source.INSPECT, 10, Source.INFERRED, 11)
    # plans only fill unknown or planned cells
    assert should_apply(Source.UNKNOWN, 0, Source.BLUEPRINT_PLAN, 1)
    assert not should_apply(Source.INFERRED, 0, Source.BLUEPRINT_PLAN, 99)
    assert should_apply(Source.BLUEPRINT_PLAN, 99, Source.INFERRED, 1)


observation = st.tuples(
    st.sampled_from([Source.INFERRED, Source.GEO_SCAN, Source.PLACED, Source.INSPECT]),
    st.integers(min_value=0, max_value=50),
    st.sampled_from(["minecraft:stone", "minecraft:dirt", None]),
)


@settings(max_examples=200, deadline=None)
@given(st.lists(observation, max_size=30))
def test_sources_never_go_out_of_order(obs: list[tuple[Source, int, str | None]]) -> None:
    """Whatever the arrival order, the stored cell is the (time, trust)-greatest observation."""
    s = Section((0, 0, 0))
    best: tuple[int, int] | None = None
    for source, t, name in obs:
        before = s.cell(7)
        s.apply(7, BlockState.of(name), source, t)
        after = s.cell(7)
        assert (after.t, int(after.source)) >= (before.t, int(before.source)) or not before.known
        key = (t, int(source))
        best = key if best is None or key > best else best
    if best is not None:
        c = s.cell(7)
        assert (c.t, int(c.source)) == best
