"""Gateway: turtle websocket connections, request futures, reboot detection (ARCHITECTURE 5.1, SPEC section 12).

Requests belong to the turtle, not to one connection: a turtle that reconnects with the same `boot` id still
delivers the results of requests that were running while it was offline. Only a new `boot` id (a reboot) fails
them.
"""

from __future__ import annotations

import asyncio
import contextlib
import logging
from dataclasses import dataclass, field
from typing import Any

from taas.core import Bus, Clock, TurtleCommandFailed, TurtleOffline, log_context, new_id
from taas.db import CommandLogRepo
from taas.gateway.topics import (
    GATEWAY_TOPICS,
    TurtleCommand,
    TurtleConnected,
    TurtleDisconnected,
    TurtleEvents,
    TurtleHeartbeat,
    TurtlePose,
)
from taas.gateway.transport import Transport, TransportClosed
from taas.protocol import (
    DEFAULT_MAX_MESSAGE,
    PROTOCOL_VERSION,
    Abort,
    Batch,
    Chunk,
    ConfigMsg,
    Events,
    EventsConfig,
    Exec,
    Heartbeat,
    Hello,
    Ping,
    Pose,
    ProtocolError,
    Reassembler,
    ResetEnv,
    Result,
    ServerMessage,
    SetPose,
    StatusMsg,
    StatusValue,
    decode,
    encode,
    split,
)

log = logging.getLogger("taas.gateway")

HELLO_TIMEOUT_S = 15.0
DEFAULT_REQUEST_TIMEOUT_S = 60.0
REQUEST_GRACE_S = 5.0
"""Server-side timeouts exceed the turtle-side `timeout` by this much, so the turtle's own result arrives first."""
HOUSEKEEPING_S = 2.0
COMMAND_LOG_MAX_SRC = 4000


@dataclass
class _Pending:
    future: asyncio.Future[Result]
    kind: str
    src: str


@dataclass
class TurtleSession:
    """Everything the gateway knows about one turtle, across reconnects."""

    turtle_id: int
    boot: str | None = None
    hello: Hello | None = None
    transport: Transport | None = None
    pose: Pose | None = None
    max_message: int = DEFAULT_MAX_MESSAGE
    connected_at: int = 0
    last_seen: int = 0
    pending: dict[str, _Pending] = field(default_factory=dict)
    reassembler: Reassembler = field(default_factory=Reassembler)
    send_lock: asyncio.Lock = field(default_factory=asyncio.Lock)
    bad_messages: int = 0

    @property
    def online(self) -> bool:
        return self.transport is not None


class GatewayService:
    """Accepts turtle connections (`serve`) and sends requests to turtles (`request`)."""

    def __init__(
        self,
        clock: Clock,
        bus: Bus,
        command_log: CommandLogRepo | None = None,
        *,
        hello_timeout: float = HELLO_TIMEOUT_S,
        grace: float = REQUEST_GRACE_S,
    ) -> None:
        self.clock = clock
        self.bus = bus
        bus.register_topics(GATEWAY_TOPICS)
        self._command_log = command_log
        self._log_rows: list[tuple[int, str, int, str, str, bool, int, dict[str, Any]]] = []
        self.hello_timeout = hello_timeout
        self.grace = grace
        self.sessions: dict[int, TurtleSession] = {}
        self._task: asyncio.Task[None] | None = None
        self._serving: set[asyncio.Task[Any]] = set()

    # -- lifecycle

    async def start(self) -> None:
        if self._task is None:
            self._task = asyncio.get_running_loop().create_task(self._housekeeping(), name="gateway-housekeeping")

    async def stop(self) -> None:
        if self._task is not None:
            self._task.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await self._task
            self._task = None
        for session in list(self.sessions.values()):
            if session.transport is not None:
                await session.transport.close(1001, "server stopping")
            self._fail_pending(session, TurtleOffline("server stopping", details={"turtle_id": session.turtle_id}))
        await self._flush_command_log()

    async def _housekeeping(self) -> None:
        while True:
            await self.clock.sleep(HOUSEKEEPING_S)
            now = self.clock.now_ms()
            for session in self.sessions.values():
                for cid in session.reassembler.expire(now):
                    log.warning("turtle %s: chunk assembly %s timed out", session.turtle_id, cid)
            await self._flush_command_log()

    # -- queries

    def is_online(self, turtle_id: int) -> bool:
        s = self.sessions.get(turtle_id)
        return s is not None and s.online

    def online_ids(self) -> list[int]:
        return sorted(tid for tid, s in self.sessions.items() if s.online)

    def session(self, turtle_id: int) -> TurtleSession | None:
        return self.sessions.get(turtle_id)

    def pose(self, turtle_id: int) -> Pose | None:
        s = self.sessions.get(turtle_id)
        return None if s is None else s.pose

    # -- connections

    async def serve(self, transport: Transport) -> None:
        """Runs one turtle connection until it closes. The first message must be `hello`."""
        try:
            first = await self.clock.wait_for(transport.receive_text(), self.hello_timeout)
            hello = decode(first)
        except (TimeoutError, TransportClosed, ProtocolError) as e:
            log.warning("turtle connection rejected before hello: %s", e)
            await transport.close(1002, "expected hello")
            return
        if not isinstance(hello, Hello):
            log.warning("turtle connection rejected: first message was %r", hello.type)
            await transport.close(1002, "expected hello")
            return
        if hello.protocol != PROTOCOL_VERSION:
            log.warning(
                "turtle %s speaks protocol %s, expected %s", hello.computer_id, hello.protocol, PROTOCOL_VERSION
            )
            await transport.close(1002, f"protocol {PROTOCOL_VERSION} required")
            return

        session = await self._attach(hello, transport)
        reason = "closed"
        with log_context(turtle_id=hello.computer_id):
            try:
                while True:
                    text = await transport.receive_text()
                    session.last_seen = self.clock.now_ms()
                    self._handle_text(session, text)
            except TransportClosed as e:
                reason = e.reason
            finally:
                self._detach(session, transport, reason)

    async def _attach(self, hello: Hello, transport: Transport) -> TurtleSession:
        tid = hello.computer_id
        session = self.sessions.get(tid)
        if session is None:
            session = self.sessions[tid] = TurtleSession(turtle_id=tid)
        old = session.transport
        if old is not None and old is not transport:
            log.info("turtle %s reconnected; closing its previous connection", tid)
            session.transport = None
            await old.close(4000, "replaced by a new connection")
        rebooted = session.boot is not None and session.boot != hello.boot
        if rebooted:
            log.info("turtle %s rebooted (boot %s -> %s)", tid, session.boot, hello.boot)
            self._fail_pending(
                session, TurtleCommandFailed("turtle rebooted", code="rebooted", details={"turtle_id": tid})
            )
        session.boot = hello.boot
        session.hello = hello
        session.transport = transport
        session.max_message = hello.max_message
        session.reassembler = Reassembler()
        now = self.clock.now_ms()
        session.connected_at = session.last_seen = now
        if hello.outbox_dropped:
            log.warning("turtle %s dropped %d outgoing messages while offline", tid, hello.outbox_dropped)
        self.bus.publish(
            "turtle.connected",
            TurtleConnected(
                turtle_id=tid,
                boot=hello.boot,
                firmware=hello.firmware,
                protocol=hello.protocol,
                label=hello.label,
                pose=hello.pose,
                rebooted=rebooted,
                running=hello.running,
                queued=hello.queued,
                outbox_dropped=hello.outbox_dropped,
            ),
        )
        self._set_pose(session, hello.pose, force=True)
        log.info("turtle %s connected (firmware %s, boot %s)", tid, hello.firmware, hello.boot)
        return session

    def _detach(self, session: TurtleSession, transport: Transport, reason: str) -> None:
        if session.transport is not transport:
            return  # already replaced by a newer connection
        session.transport = None
        log.info("turtle %s disconnected: %s", session.turtle_id, reason)
        self.bus.publish("turtle.disconnected", TurtleDisconnected(turtle_id=session.turtle_id, reason=reason))

    def _handle_text(self, session: TurtleSession, text: str) -> None:
        try:
            msg = decode(text)
        except ProtocolError as e:
            session.bad_messages += 1
            log.warning("turtle %s sent a bad message: %s", session.turtle_id, e)
            return
        if isinstance(msg, Chunk):
            try:
                full = session.reassembler.feed(msg, self.clock.now_ms())
            except ProtocolError as e:
                session.bad_messages += 1
                log.warning("turtle %s: %s", session.turtle_id, e)
                return
            if full is not None:
                self._handle_text(session, full)
        elif isinstance(msg, Result):
            self._on_result(session, msg)
        elif isinstance(msg, Events):
            self._on_events(session, msg)
        elif isinstance(msg, Heartbeat):
            self.bus.publish(
                "turtle.heartbeat",
                TurtleHeartbeat(turtle_id=session.turtle_id, t=msg.t, fuel=msg.fuel, running=msg.running),
            )
            self._set_pose(session, msg.pose)
        else:
            session.bad_messages += 1
            log.warning("turtle %s sent a second hello on one connection", session.turtle_id)

    def _on_result(self, session: TurtleSession, result: Result) -> None:
        self._set_pose(session, result.pose)
        pending = session.pending.pop(result.id, None)
        if pending is None:
            log.debug("turtle %s: result for unknown request %s", session.turtle_id, result.id)
            return
        if not pending.future.done():
            pending.future.set_result(result)
        err = result.error
        self._record_command(session.turtle_id, result, pending)
        if err is not None and err.kind not in ("aborted",):
            log.info("turtle %s request %s failed (%s): %s", session.turtle_id, result.id, err.kind, err.message)

    def _on_events(self, session: TurtleSession, msg: Events) -> None:
        if msg.dropped:
            log.warning("turtle %s dropped %d events", session.turtle_id, msg.dropped)
        for ev in msg.events:
            if ev.custom and ev.name == "taas_pose" and ev.args:
                try:
                    self._set_pose(session, Pose.model_validate(ev.args[0]))
                except ValueError:
                    log.warning("turtle %s sent an invalid taas_pose event", session.turtle_id)
        self.bus.publish(
            "turtle.events", TurtleEvents(turtle_id=session.turtle_id, events=msg.events, dropped=msg.dropped)
        )

    def _set_pose(self, session: TurtleSession, pose: Pose | None, *, force: bool = False) -> None:
        if not force and pose == session.pose:
            return
        session.pose = pose
        self.bus.publish("turtle.pose", TurtlePose(turtle_id=session.turtle_id, pose=pose))

    def _fail_pending(self, session: TurtleSession, error: Exception) -> None:
        pending, session.pending = session.pending, {}
        for p in pending.values():
            if not p.future.done():
                p.future.set_exception(error)

    # -- requests

    async def send(self, turtle_id: int, msg: ServerMessage) -> None:
        """Sends a message without waiting for a reply (chunked if it exceeds the turtle's `max_message`)."""
        session = self._online(turtle_id)
        await self._send(session, msg)

    async def _send(self, session: TurtleSession, msg: ServerMessage) -> None:
        text = encode(msg)
        chunk_id = getattr(msg, "id", None) or new_id("req")
        transport = session.transport
        if transport is None:
            raise TurtleOffline(f"turtle {session.turtle_id} is offline", details={"turtle_id": session.turtle_id})
        async with session.send_lock:
            try:
                for part in split(text, session.max_message, chunk_id):
                    await transport.send_text(part)
            except TransportClosed as e:
                raise TurtleOffline(
                    f"turtle {session.turtle_id} disconnected: {e.reason}", details={"turtle_id": session.turtle_id}
                ) from None

    def _online(self, turtle_id: int) -> TurtleSession:
        session = self.sessions.get(turtle_id)
        if session is None or not session.online:
            raise TurtleOffline(f"turtle {turtle_id} is offline", details={"turtle_id": turtle_id})
        return session

    async def request(self, turtle_id: int, msg: ServerMessage, timeout: float | None = None) -> Result:
        """Sends a request and waits for its `result`.

        For `exec` and `batch`, `timeout` also becomes the turtle-side timeout unless the message sets one. The
        server waits `grace` seconds longer, so the turtle's `timeout` result normally arrives first. If the task
        waiting here is cancelled, the request is aborted on the turtle (SPEC 12.4).

        Raises `TurtleOffline` if the turtle isn't connected, `TurtleCommandFailed` (code `timeout`) if no result
        arrives in time, and (code `rebooted`) if the turtle reboots meanwhile. A result with `ok: false` is
        returned, not raised.
        """
        rid = getattr(msg, "id", None)
        if not isinstance(rid, str):
            raise ValueError(f"{type(msg).__name__} has no id, so it gets no result")
        session = self._online(turtle_id)
        if isinstance(msg, Exec | Batch):
            if msg.timeout is None:
                msg = msg.model_copy(update={"timeout": timeout or DEFAULT_REQUEST_TIMEOUT_S})
            wait = (msg.timeout or DEFAULT_REQUEST_TIMEOUT_S) + self.grace
        else:
            wait = (timeout or DEFAULT_REQUEST_TIMEOUT_S) + self.grace
        future: asyncio.Future[Result] = asyncio.get_running_loop().create_future()
        src = msg.src if isinstance(msg, Exec) else "\n".join(msg.steps) if isinstance(msg, Batch) else ""
        session.pending[rid] = _Pending(future=future, kind=msg.type, src=src)
        try:
            await self._send(session, msg)
            return await self.clock.wait_for(future, wait)
        except TimeoutError:
            await self._abort_quietly(turtle_id, rid)
            raise TurtleCommandFailed(
                f"turtle {turtle_id} did not answer request {rid} within {wait:.0f} s",
                code="timeout",
                details={"turtle_id": turtle_id, "request_id": rid},
            ) from None
        except asyncio.CancelledError:
            await self._abort_quietly(turtle_id, rid)
            raise
        finally:
            session.pending.pop(rid, None)

    async def _abort_quietly(self, turtle_id: int, target: str) -> None:
        with contextlib.suppress(TurtleOffline):
            await self.send(turtle_id, Abort(target=target))

    def _record_command(self, turtle_id: int, result: Result, pending: _Pending) -> None:
        err = result.error
        src = pending.src[:COMMAND_LOG_MAX_SRC]
        self.bus.publish(
            "turtle.command",
            TurtleCommand(
                turtle_id=turtle_id,
                request_id=result.id,
                kind=pending.kind,
                src=src,
                ok=result.ok,
                ms=result.ms,
                error_kind=err.kind if err else None,
                error=err.message if err else None,
                values=result.values[:8] if pending.kind in ("exec", "batch") else [],
            ),
        )
        if self._command_log is not None and pending.kind in ("exec", "batch"):
            data: dict[str, Any] = {"n": result.n}
            if err is not None:
                data["error"] = err.model_dump(exclude_none=True)
            self._log_rows.append(
                (turtle_id, result.id, self.clock.now_ms(), pending.kind, src, result.ok, result.ms, data)
            )

    async def _flush_command_log(self) -> None:
        if self._command_log is None or not self._log_rows:
            return
        rows, self._log_rows = self._log_rows, []
        try:
            await self._command_log.add_many(rows)
        except Exception:
            log.exception("writing the command log failed")

    # -- convenience wrappers

    async def exec(self, turtle_id: int, src: str, *, timeout: float | None = None, queue: str | None = None) -> Result:
        """Runs one Lua chunk. Returns the result (check `ok`)."""
        return await self.request(turtle_id, Exec(id=new_id("req"), src=src, queue=queue), timeout)

    async def batch(
        self,
        turtle_id: int,
        steps: list[str],
        *,
        stop_on_error: bool = True,
        stop_on_false: bool = False,
        timeout: float | None = None,
        queue: str | None = None,
    ) -> Result:
        msg = Batch(
            id=new_id("req"), steps=steps, stop_on_error=stop_on_error, stop_on_false=stop_on_false, queue=queue
        )
        return await self.request(turtle_id, msg, timeout)

    async def abort(self, turtle_id: int, target: str | None = None, *, all_requests: bool = False) -> list[str]:
        """Aborts one request (or all of them). Returns the ids the turtle stopped."""
        msg = Abort(id=new_id("req"), target=target, all=True if all_requests else None)
        result = await self.request(turtle_id, msg, 10)
        return list(result.value or [])

    async def set_pose(self, turtle_id: int, x: int, y: int, z: int, heading: int) -> Pose:
        if heading not in (0, 1, 2, 3):
            raise ValueError("heading must be 0..3")
        result = await self.request(
            turtle_id,
            SetPose(id=new_id("req"), x=x, y=y, z=z, heading=heading),  # pyright: ignore[reportArgumentType]
            10,
        )
        if not result.ok or result.value is None:
            raise TurtleCommandFailed(
                f"set_pose failed: {result.error.message if result.error else 'no pose'}",
                details={"turtle_id": turtle_id},
            )
        return Pose.model_validate(result.value)

    async def status(self, turtle_id: int) -> StatusValue:
        result = await self.request(turtle_id, StatusMsg(id=new_id("req")), 10)
        return StatusValue.model_validate(result.value)

    async def ping(self, turtle_id: int) -> int:
        """Round-trip check. Returns the turtle's clock (ms)."""
        result = await self.request(turtle_id, Ping(id=new_id("req")), 10)
        return int(result.value)

    async def reset_env(self, turtle_id: int) -> None:
        await self.request(turtle_id, ResetEnv(id=new_id("req")), 10)

    async def configure(
        self, turtle_id: int, *, events: EventsConfig | None = None, max_message: int | None = None
    ) -> dict[str, Any]:
        """Changes the turtle's runtime config. Returns the effective config."""
        result = await self.request(turtle_id, ConfigMsg(id=new_id("req"), events=events, max_message=max_message), 10)
        value: dict[str, Any] = dict(result.value or {})
        session = self.sessions.get(turtle_id)
        if session is not None and isinstance(value.get("max_message"), int):
            session.max_message = value["max_message"]
        return value
