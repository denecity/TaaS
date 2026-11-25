"""Pydantic models for every firmware protocol v2 message (firmware/SPEC.md section 3).

Unknown fields are ignored in both directions (SPEC 3.1), so turtle → server models use `TaasModel`. Server →
turtle models are what we send; they are `StrictModel`s so a typo in our own code fails fast.
"""

from __future__ import annotations

from typing import Annotated, Any, Literal

from pydantic import Field, TypeAdapter

from taas.core import StrictModel, TaasModel

PROTOCOL_VERSION = 2
FIRMWARE_VERSION = "2.0.0"
DEFAULT_MAX_MESSAGE = 131072

Fuel = int | Literal["unlimited"]
HeadingInt = Literal[0, 1, 2, 3]
PoseSource = Literal["gps", "manual", "server", "dead_reckoning"]
FixSource = Literal["gps", "manual", "server"]
ErrorKind = Literal["compile", "runtime", "aborted", "timeout", "duplicate_id", "bad_request", "internal"]


class Pose(TaasModel):
    """The turtle's pose as the firmware reports it (SPEC 11.1). The server only mirrors it."""

    x: int
    y: int
    z: int
    heading: HeadingInt
    source: PoseSource
    fix_source: FixSource
    moves_since_fix: int = 0
    uncertain: bool = False
    heading_uncertain: bool = False
    t: int = 0

    def same_place(self, other: Pose | None) -> bool:
        return other is not None and (self.x, self.y, self.z, self.heading) == (
            other.x,
            other.y,
            other.z,
            other.heading,
        )


# -- turtle → server


class Hello(TaasModel):
    type: Literal["hello"] = "hello"
    computer_id: int
    boot: str
    firmware: str
    protocol: int
    label: str | None = None
    pose: Pose | None = None
    running: list[str] = Field(default_factory=list)
    queued: list[str] = Field(default_factory=list)
    max_message: int = DEFAULT_MAX_MESSAGE
    outbox_dropped: int = 0


class ResultError(TaasModel):
    kind: ErrorKind
    message: str = ""
    traceback: str | None = None
    step: int | None = None


class StepResult(TaasModel):
    """One batch step: `{ok, n, values}` or `{ok: false, error}`."""

    ok: bool
    n: int = 0
    values: list[Any] = Field(default_factory=list)
    error: ResultError | None = None


class Result(TaasModel):
    type: Literal["result"] = "result"
    id: str
    ok: bool
    n: int = 0
    values: list[Any] = Field(default_factory=list)
    ms: int = 0
    error: ResultError | None = None
    pose: Pose | None = None
    completed: int | None = None
    total: int | None = None
    steps: list[StepResult] | None = None
    note: str | None = None

    @property
    def value(self) -> Any:
        """The first return value (None if there is none)."""
        return self.values[0] if self.values else None


class GameEvent(TaasModel):
    name: str
    args: list[Any] = Field(default_factory=list)
    t: int = 0
    count: int = 1
    custom: bool = False


class Events(TaasModel):
    type: Literal["events"] = "events"
    events: list[GameEvent] = Field(default_factory=list)
    dropped: int = 0


class Heartbeat(TaasModel):
    type: Literal["heartbeat"] = "heartbeat"
    t: int
    fuel: Fuel | None = None
    running: int = 0
    pose: Pose | None = None


class Chunk(TaasModel):
    type: Literal["chunk"] = "chunk"
    chunk_of: str
    seq: int
    total: int
    data: str


TurtleMessage = Annotated[Hello | Result | Events | Heartbeat | Chunk, Field(discriminator="type")]
TURTLE_MESSAGE: TypeAdapter[Hello | Result | Events | Heartbeat | Chunk] = TypeAdapter(TurtleMessage)


# -- server → turtle


class Exec(StrictModel):
    type: Literal["exec"] = "exec"
    id: str
    src: str
    timeout: float | None = None
    queue: str | None = None


class Batch(StrictModel):
    type: Literal["batch"] = "batch"
    id: str
    steps: list[str]
    stop_on_error: bool = True
    stop_on_false: bool = False
    timeout: float | None = None
    queue: str | None = None


class Abort(StrictModel):
    type: Literal["abort"] = "abort"
    id: str | None = None
    target: str | None = None
    all: bool | None = None


class EventsConfig(StrictModel):
    enabled: bool | None = None
    allow: list[str] | Literal[False] | None = None
    deny: list[str] | None = None


class ConfigMsg(StrictModel):
    type: Literal["config"] = "config"
    id: str | None = None
    events: EventsConfig | None = None
    max_message: int | None = None


class StatusMsg(StrictModel):
    type: Literal["status"] = "status"
    id: str


class ResetEnv(StrictModel):
    type: Literal["reset_env"] = "reset_env"
    id: str | None = None


class SetPose(StrictModel):
    type: Literal["set_pose"] = "set_pose"
    id: str | None = None
    x: int
    y: int
    z: int
    heading: HeadingInt


class Ping(StrictModel):
    type: Literal["ping"] = "ping"
    id: str


ServerMessage = Exec | Batch | Abort | ConfigMsg | StatusMsg | ResetEnv | SetPose | Ping | Chunk
"""Anything the server sends. Messages with an `id` get exactly one `Result`."""


# -- values carried in results


class RunningRequest(TaasModel):
    id: str
    queue: str | None = None
    ms: int = 0
    waiting_for: str | None = None


class QueuedRequest(TaasModel):
    id: str
    queue: str


class EffectiveEvents(TaasModel):
    enabled: bool = True
    allow: list[str] | None = None
    deny: list[str] = Field(default_factory=list)


class StatusValue(TaasModel):
    """The value of a `status` reply (SPEC 8.4)."""

    firmware: str
    protocol: int
    boot: str
    uptime_ms: int
    label: str | None = None
    fuel: Fuel | None = None
    fuel_limit: Fuel | None = None
    running: list[RunningRequest] = Field(default_factory=list)
    queued: list[QueuedRequest] = Field(default_factory=list)
    outbox: int = 0
    outbox_dropped: int = 0
    events_buffered: int = 0
    events_dropped: int = 0
    bad_messages: int = 0
    internal_errors: int = 0
    max_message: int = DEFAULT_MAX_MESSAGE
    events: EffectiveEvents = Field(default_factory=EffectiveEvents)
