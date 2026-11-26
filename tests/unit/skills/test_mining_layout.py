"""Mining and scanning layouts (P7)."""

from __future__ import annotations

import itertools

from taas.core import Box, Heading, Vec3
from taas.skills.core import layer_groups, scan_points, serpentine, strip_boxes, tunnel_box
from taas.skills.core.mining import StripMineParams
from taas.skills.core.scan import ScanAreaParams
from taas.tasks import split_box


def test_layer_groups_cover_every_layer_once() -> None:
    for lo, hi in [(0, 0), (0, 1), (0, 2), (0, 7), (-3, 9)]:
        groups = layer_groups(lo, hi)
        covered = [y for _, top, bottom in groups for y in range(bottom, top + 1)]
        assert sorted(covered) == list(range(lo, hi + 1))
        assert all(bottom <= stand <= top and top - bottom <= 2 for stand, top, bottom in groups)
        assert [top for _, top, _ in groups] == sorted((top for _, top, _ in groups), reverse=True)


def test_serpentine_rows_are_adjacent() -> None:
    box = Box(Vec3(0, 5, 0), Vec3(4, 5, 2))
    for rev in (False, True):
        cells = [c for row in serpentine(box, 5, reverse=rev) for c in row]
        assert len(cells) == len(set(cells)) == 15
        assert all(a.manhattan(b) == 1 for a, b in itertools.pairwise(cells))
    assert len(serpentine(box, 5)[0]) == 5  # rows run along the longer axis (x)


def test_split_box_into_slices() -> None:
    box = Box(Vec3(0, 0, 0), Vec3(15, 7, 15))
    parts = split_box(box, 3, 3)
    assert len(parts) == 3 and sum(p.volume for p in parts) == box.volume
    assert [p.size.x for p in parts] == [6, 5, 5]
    assert len(split_box(Box(Vec3(0, 0, 0), Vec3(5, 1, 1)), 8, 3)) == 2


def test_tunnel_and_strip_boxes() -> None:
    b = tunnel_box(Vec3(0, 10, 0), Heading.NORTH, 5, 2, 3)
    assert b == Box(Vec3(0, 10, -4), Vec3(1, 12, 0))
    p = StripMineParams(x=0, y=10, z=0, heading=Heading.EAST, length=10, branch_spacing=3, branch_length=4)
    boxes = strip_boxes(p)
    assert len(boxes) == 1 + 2 * 3
    assert boxes[1] == Box(Vec3(3, 10, -4), Vec3(3, 11, -1))  # left of east is north


def test_scan_points_tile_the_area() -> None:
    pts = scan_points(ScanAreaParams(x=0, y=60, z=0, radius=8, extent=20))
    assert len(pts) == 9 and Vec3(-12, 60, -12) in pts and Vec3(12, 60, 12) in pts
    assert scan_points(ScanAreaParams(x=1, y=2, z=3)) == [Vec3(1, 2, 3)]
