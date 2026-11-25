"""Bus topics published by the gateway (ARCHITECTURE 5.1, 13.1)."""

from __future__ import annotations

from typing import Any

from pydantic import BaseModel, Field

from taas.core import TaasModel
from taas.protocol import Fuel, GameEvent, Pose


class TurtleConnected(TaasModel):
    turtle_id: int
    boot: str
    firmware: str
    protocol: int
    label: str | None = None
    pose: Pose | None = None
    rebooted: bool = False
    running: list[str] = Field(default_factory=list)
    queued: list[str] = Field(default_factory=list)
    outbox_dropped: int = 0


class TurtleDisconnected(TaasModel):
    turtle_id: int
    reason: str = ""


class TurtleEvents(TaasModel):
    turtle_id: int
    events: list[GameEvent]
    dropped: int = 0


class TurtlePose(TaasModel):
    turtle_id: int
    pose: Pose | None


class TurtleHeartbeat(TaasModel):
    turtle_id: int
    t: int
    fuel: Fuel | None = None
    running: int = 0


class TurtleCommand(TaasModel):
    """One finished firmware request, for the console and the command log."""

    turtle_id: int
    request_id: str
    kind: str
    src: str
    ok: bool
    ms: int
    error_kind: str | None = None
    error: str | None = None
    values: list[Any] = Field(default_factory=list)


GATEWAY_TOPICS: dict[str, type[BaseModel]] = {
    "turtle.connected": TurtleConnected,
    "turtle.disconnected": TurtleDisconnected,
    "turtle.events": TurtleEvents,
    "turtle.pose": TurtlePose,
    "turtle.heartbeat": TurtleHeartbeat,
    "turtle.command": TurtleCommand,
}
