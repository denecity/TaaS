"""Swarm, policies and containers (ARCHITECTURE 6.2)."""

from __future__ import annotations

from typing import Literal

from pydantic import Field

from taas.core import OVERWORLD, BlockPos, Heading, TaasModel, Vec3, Versioned

ContainerSide = Literal["any", "top", "bottom", "north", "south", "east", "west"]
ContainerRole = Literal["storage", "fuel", "machine", "other"]


class Place(TaasModel):
    """A position with a heading (home, parking spots)."""

    dim: str = OVERWORLD
    x: int
    y: int
    z: int
    heading: int = 0

    @property
    def vec(self) -> Vec3:
        return Vec3(self.x, self.y, self.z)


class ContainerRef(Versioned):
    """A chest or other inventory turtles use. `side` is the face turtles reach it from (`any`: whichever is free).
    `owner_swarm_id = None` means shared."""

    id: str
    dim: str = OVERWORLD
    x: int
    y: int
    z: int
    side: ContainerSide = "any"
    role: ContainerRole = "storage"
    owner_swarm_id: str | None = None
    label: str = ""

    @property
    def vec(self) -> Vec3:
        return Vec3(self.x, self.y, self.z)

    @property
    def pos(self) -> BlockPos:
        return BlockPos(self.dim, self.x, self.y, self.z)

    def access_points(self) -> list[tuple[Vec3, str]]:
        """Cells a turtle can stand in to reach the container, with the direction to act in (forward/up/down)."""
        v = self.vec
        faces: dict[str, tuple[Vec3, str]] = {
            "top": (v + Vec3(0, 1, 0), "down"),
            "bottom": (v - Vec3(0, 1, 0), "up"),
            "north": (v + Vec3(0, 0, -1), "forward"),
            "south": (v + Vec3(0, 0, 1), "forward"),
            "east": (v + Vec3(1, 0, 0), "forward"),
            "west": (v + Vec3(-1, 0, 0), "forward"),
        }
        if self.side != "any":
            return [faces[self.side]]
        return [faces[k] for k in ("north", "south", "east", "west", "top", "bottom")]

    def facing_from(self, stand: Vec3) -> Heading:
        """The heading a turtle standing next to the container needs to face it."""
        return Heading.from_delta(self.vec - stand)


class SwarmPolicies(TaasModel):
    refuel_below: int = 500
    """Fuel level that triggers a `refuel` maintenance task."""
    refuel_target: int = 5000
    low_fuel: int = 200
    """Health flag threshold."""
    unload_free_slots: int = 2
    """A turtle with this many free slots or fewer gets an `unload` maintenance task."""
    keep_items: dict[str, int] = Field(default_factory=dict)
    """Items `unload` keeps (name → count). One stack of fuel is always kept."""
    drop_junk: bool = True
    """Mining skills drop `junk` instead of carrying it home."""
    max_concurrent_tasks: int = 64
    pose_stale_moves: int = 5000
    stuck_s: int = 300
    dig_policy: Literal["never", "if_needed", "always"] = "if_needed"
    max_attempts: int = 3
    llm_repair_apply: bool = False
    """Apply the LLM's repair patches for this swarm's blocked tasks right away (otherwise they are proposals)."""
    llm_drive: bool = False
    """Allow the `llm_drive` skill (the LLM moves a turtle step by step) for this swarm."""


class Swarm(Versioned):
    id: str
    name: str
    priority: int = 0
    color: str = "#4f8cff"
    home: Place | None = None
    storage: list[str] = Field(default_factory=list)
    """Container ids for unloading, in preference order."""
    fuel_sources: list[str] = Field(default_factory=list)
    policies: SwarmPolicies = Field(default_factory=SwarmPolicies)
    simulated: bool = False
    """Turtles of a simulated swarm are driven by the simulator."""
    created_at: int = 0
