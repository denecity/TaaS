"""Placement rules (ARCHITECTURE 14.3): how a turtle places a block state, and what it gets.

Rules come from plugins (the vanilla table from the `minecraft` plugin); the first rule whose pattern matches the
block name wins. Blocks no rule matches are placed from above without orientation and count as `ok`; only their name
is verified afterwards.
"""

from __future__ import annotations

import re
from collections.abc import Iterable
from functools import lru_cache
from typing import Literal

from pydantic import Field

from taas.blueprints.models import Placeability
from taas.core import Heading, TaasModel, Vec3
from taas.world import BlockState

RuleKind = Literal["plain", "facing_placer", "stairs", "axis", "slab", "approximate", "impossible"]
Direction = Literal["down", "up", "forward"]

DERIVED_PROPS = frozenset(
    {
        "north", "east", "south", "west", "up", "shape", "snowy", "distance", "persistent", "power", "powered",
        "lit", "occupied", "triggered", "enabled", "type_connection", "open", "attached", "in_wall", "disarmed",
        "has_book", "has_record", "note", "instrument", "waterlogged",
    }
)  # fmt: skip
"""Properties the game derives from neighbours or use; never compared (chest `type` is handled by its rule)."""


class PlacementRule(TaasModel):
    pattern: str
    """Regular expression, matched against the whole block name."""
    kind: RuleKind
    place_as: str | None = None
    """For `approximate`: the block actually placed (a wall torch becomes a torch)."""
    reason: str = ""

    def matches(self, name: str) -> bool:
        return _compiled(self.pattern).fullmatch(name) is not None


@lru_cache(maxsize=512)
def _compiled(pattern: str) -> re.Pattern[str]:
    return re.compile(pattern)


class StandOption(TaasModel):
    stand: Vec3
    """Offset from the target cell to where the turtle stands."""
    heading: Heading | None = None
    """Heading the turtle faces while placing (None: any)."""


class PlaceAction(TaasModel):
    """How to place one block state."""

    block: str
    """The block that will be placed (usually the wanted one)."""
    direction: Direction
    options: list[StandOption] = Field(default_factory=list[StandOption])
    """Where to stand, in order of preference."""
    expected: dict[str, str] = Field(default_factory=dict)
    """Properties `verify_build` compares (others are ignored)."""
    placeability: Placeability = "ok"
    reason: str = ""


ABOVE = Vec3(0, 1, 0)
BELOW = Vec3(0, -1, 0)
HORIZONTAL = ("north", "east", "south", "west")


def _from_above(heading: Heading | None = None) -> list[StandOption]:
    return [StandOption(stand=ABOVE, heading=heading)]


def find_rule(name: str, rules: Iterable[PlacementRule]) -> PlacementRule | None:
    return next((r for r in rules if r.matches(name)), None)


def plan_placement(b: BlockState, rules: Iterable[PlacementRule]) -> PlaceAction:
    """The placement action for a block state (`b` must not be air)."""
    assert b.name is not None
    name, props = b.name, b.state_dict
    if props.get("waterlogged") == "true":
        return PlaceAction(block=name, direction="down", placeability="impossible", reason="waterlogged (BACKLOG-14)")
    rule = find_rule(name, rules)
    kind = rule.kind if rule else "plain"
    reason = rule.reason if rule else ""
    if kind == "impossible":
        return PlaceAction(block=name, direction="down", placeability="impossible", reason=reason or "not placeable")
    if kind == "approximate":
        return PlaceAction(
            block=(rule.place_as if rule and rule.place_as else name),
            direction="down",
            options=_from_above(),
            placeability="approximate",
            reason=reason,
        )
    if kind == "facing_placer":
        facing = props.get("facing")
        if facing in HORIZONTAL:
            f = Heading[facing.upper()]
            return PlaceAction(
                block=name,
                direction="down",
                options=_from_above(f.opposite()),  # the block faces back towards the turtle
                expected={"facing": facing},
                placeability="ok_oriented",
            )
        return PlaceAction(
            block=name,
            direction="down",
            options=_from_above(),
            placeability="approximate" if facing else "ok",
            reason=f"facing {facing} can't be placed by a turtle; it will face sideways" if facing else "",
        )
    if kind == "stairs":
        facing = props.get("facing", "north")
        heading = Heading[facing.upper()] if facing in HORIZONTAL else None
        top = props.get("half") == "top"
        return PlaceAction(
            block=name,
            direction="down",
            options=_from_above(heading),
            expected={"facing": facing} if top else {"facing": facing, "half": "bottom"},
            placeability="approximate" if top else "ok_oriented",
            reason="upside-down stairs are placed upright" if top else "",
        )
    if kind == "axis":
        axis = props.get("axis", "y")
        if axis == "y":
            return PlaceAction(block=name, direction="down", options=_from_above(), expected={"axis": "y"})
        h = Heading.EAST if axis == "x" else Heading.SOUTH
        # the turtle stands next to the cell along the axis and places forward
        options = [StandOption(stand=-h.delta, heading=h), StandOption(stand=h.delta, heading=h.opposite())]
        return PlaceAction(
            block=name, direction="forward", options=options, expected={"axis": axis}, placeability="ok_oriented"
        )
    if kind == "slab":
        t = props.get("type", "bottom")
        if t == "top":
            return PlaceAction(
                block=name,
                direction="up",
                options=[StandOption(stand=BELOW)],
                expected={"type": "top"},
                placeability="ok_oriented",
            )
        return PlaceAction(
            block=name,
            direction="down",
            options=_from_above(),
            expected={"type": "bottom"},
            placeability="approximate" if t == "double" else "ok",
            reason="double slabs are placed as one slab" if t == "double" else "",
        )
    return PlaceAction(block=name, direction="down", options=_from_above(), reason=reason)


def matches(expected_block: str, expected: dict[str, str], actual: BlockState) -> bool:
    """Whether an inspected block is what the placement promised."""
    if actual.name != expected_block:
        return False
    got = actual.state_dict
    return all(got.get(k) == v for k, v in expected.items() if k not in DERIVED_PROPS)


__all__ = [
    "DERIVED_PROPS",
    "PlaceAction",
    "PlacementRule",
    "RuleKind",
    "StandOption",
    "find_rule",
    "matches",
    "plan_placement",
]
