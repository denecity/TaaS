"""Gateway tests against the real firmware running in the Lua emulator (tests/support/emulated.py)."""

from __future__ import annotations

import asyncio
import json
from collections.abc import AsyncIterator

import pytest

from taas.core import Bus, Envelope, TurtleCommandFailed, TurtleOffline, VirtualClock
from taas.gateway import GatewayService, TurtleConnected, memory_pipe
from taas.protocol import Batch, Exec, decode
from tests.support.emulated import EmulatedTurtle


@pytest.fixture
async def gateway(vclock: VirtualClock) -> AsyncIterator[GatewayService]:
    gw = GatewayService(vclock, Bus(vclock))
    await gw.start()
    yield gw
    await gw.stop()


@pytest.fixture
async def turtle(gateway: GatewayService, vclock: VirtualClock) -> AsyncIterator[EmulatedTurtle]:
    t = EmulatedTurtle(gateway, vclock, computer_id=5)
    async with t.running():
        yield t


def collect(bus: Bus, pattern: str) -> list[Envelope]:
    seen: list[Envelope] = []
    bus.subscribe_callback(pattern, seen.append)
    return seen


async def test_hello_and_exec(gateway: GatewayService, turtle: EmulatedTurtle) -> None:
    session = gateway.session(5)
    assert session is not None and session.hello is not None
    assert session.hello.firmware == "2.0.0"
    assert session.pose is not None
    assert (session.pose.x, session.pose.y, session.pose.z, session.pose.source) == (0, 64, 0, "server")
    r = await gateway.exec(5, "1 + 1")
    assert (r.ok, r.values) == (True, [2])


async def test_values_errors_and_pose_mirroring(gateway: GatewayService, turtle: EmulatedTurtle) -> None:
    poses = collect(gateway.bus, "turtle.pose")
    turtle.block(0, 64, -1)
    blocked = await gateway.exec(5, "turtle.forward()")
    assert blocked.values == [False, "Movement obstructed"]
    turtle.H.set_block(0, 64, -1, None)
    moved = await gateway.exec(5, "turtle.forward()")
    assert moved.pose is not None and moved.pose.z == -1
    assert gateway.pose(5) == moved.pose
    assert poses and poses[-1].payload.pose.z == -1  # type: ignore[attr-defined]
    err = await gateway.exec(5, "error('nope')")
    assert not err.ok
    assert err.error is not None and err.error.kind == "runtime"


async def test_concurrent_requests(gateway: GatewayService, turtle: EmulatedTurtle, vclock: VirtualClock) -> None:
    t0 = vclock.now_ms()
    slow, fast = await asyncio.gather(gateway.exec(5, "sleep(2) return 'slow'"), gateway.exec(5, "return 'fast'"))
    assert (slow.value, fast.value) == ("slow", "fast")
    assert 2000 <= vclock.now_ms() - t0 < 3000


async def test_turtle_side_timeout_comes_first(gateway: GatewayService, turtle: EmulatedTurtle) -> None:
    r = await gateway.exec(5, "sleep(30)", timeout=1)
    assert r.error is not None and r.error.kind == "timeout"


async def test_cancel_aborts_on_the_turtle(gateway: GatewayService, turtle: EmulatedTurtle) -> None:
    task = asyncio.create_task(gateway.exec(5, "running_flag = true while true do sleep(0.1) end"))
    await gateway.clock.sleep(0.5)
    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task
    await gateway.clock.sleep(0.5)
    status = await gateway.status(5)
    assert status.running == []


async def test_explicit_abort(gateway: GatewayService, turtle: EmulatedTurtle) -> None:
    rid = "req_loop"
    pending = asyncio.create_task(gateway.request(5, Exec(id=rid, src="while true do sleep(0.1) end"), 60))
    await gateway.clock.sleep(0.3)
    assert await gateway.abort(5, rid) == [rid]
    r = await pending
    assert r.error is not None and r.error.kind == "aborted"


async def test_batch(gateway: GatewayService, turtle: EmulatedTurtle) -> None:
    r = await gateway.request(5, Batch(id="b1", steps=["1", "error('x')", "3"], stop_on_error=False))
    assert r.ok and r.completed == 3
    assert r.steps is not None and [s.ok for s in r.steps] == [True, False, True]


async def test_chunking_both_ways(gateway: GatewayService, turtle: EmulatedTurtle) -> None:
    big = await gateway.exec(5, "string.rep('x', 300000)")
    assert big.value == "x" * 300000
    src = "local s = '" + "y" * 300000 + "' return #s"
    r = await gateway.exec(5, src)
    assert r.value == 300000


async def test_small_max_message(gateway: GatewayService, turtle: EmulatedTurtle) -> None:
    cfg = await gateway.configure(5, max_message=8192)
    assert cfg["max_message"] == 8192
    r = await gateway.exec(5, "local s = '" + "z" * 20000 + "' return s:sub(1, 3), #s")
    assert r.values == ["zzz", 20000]


async def test_disconnect_keeps_requests(gateway: GatewayService, turtle: EmulatedTurtle) -> None:
    disconnects = collect(gateway.bus, "turtle.disconnected")
    task = asyncio.create_task(gateway.exec(5, "sleep(3) return 'survived'"))
    await gateway.clock.sleep(0.5)
    turtle.drop_connection()
    await gateway.clock.sleep(0.2)
    assert not gateway.is_online(5)
    with pytest.raises(TurtleOffline):
        await gateway.exec(5, "1")
    r = await task
    assert r.value == "survived"
    assert gateway.is_online(5)
    assert len(disconnects) == 1


async def test_reboot_fails_pending(gateway: GatewayService, turtle: EmulatedTurtle) -> None:
    connected = collect(gateway.bus, "turtle.connected")
    task = asyncio.create_task(gateway.exec(5, "sleep(10) return 1"))
    await gateway.clock.sleep(0.5)
    turtle.reboot()
    with pytest.raises(TurtleCommandFailed) as exc:
        await task
    assert exc.value.code == "rebooted"
    rebooted = [e.payload for e in connected if isinstance(e.payload, TurtleConnected)]
    assert rebooted[-1].rebooted is True
    assert gateway.pose(5) is not None  # restored from the journal


async def test_server_timeout_when_turtle_silent(gateway: GatewayService, vclock: VirtualClock) -> None:
    server_end, turtle_end = memory_pipe()
    serve = asyncio.create_task(gateway.serve(server_end))
    hello = {"type": "hello", "computer_id": 9, "boot": "b", "firmware": "2.0.0", "protocol": 2}
    await turtle_end.send_text(json.dumps(hello))
    await vclock.sleep(0.1)
    with pytest.raises(TurtleCommandFailed) as exc:
        await gateway.exec(9, "1", timeout=1)
    assert exc.value.code == "timeout"
    sent = [json.loads(await turtle_end.receive_text()) for _ in range(2)]
    assert sent[0]["type"] == "exec"
    assert sent[1] == {"type": "abort", "target": sent[0]["id"]}
    await turtle_end.close()
    await serve


async def test_rejects_without_hello(gateway: GatewayService, vclock: VirtualClock) -> None:
    server_end, turtle_end = memory_pipe()
    serve = asyncio.create_task(gateway.serve(server_end))
    await turtle_end.send_text('{"type":"heartbeat","t":1}')
    await serve
    assert server_end.closed
    server_end2, _turtle_end2 = memory_pipe()
    await gateway.serve(server_end2)  # nothing sent: times out after 15 s of virtual time
    assert server_end2.closed


async def test_bad_messages_are_counted(gateway: GatewayService, vclock: VirtualClock) -> None:
    server_end, turtle_end = memory_pipe()
    serve = asyncio.create_task(gateway.serve(server_end))
    hello = {"type": "hello", "computer_id": 3, "boot": "b", "firmware": "2.0.0", "protocol": 2}
    await turtle_end.send_text(json.dumps(hello))
    await turtle_end.send_text("garbage")
    await turtle_end.send_text('{"type":"result"}')
    await vclock.sleep(0.1)
    session = gateway.session(3)
    assert session is not None and session.bad_messages == 2
    assert gateway.is_online(3)
    await turtle_end.close()
    await serve
    assert not gateway.is_online(3)


async def test_events_and_heartbeats_published(gateway: GatewayService, turtle: EmulatedTurtle) -> None:
    events = collect(gateway.bus, "turtle.events")
    beats = collect(gateway.bus, "turtle.heartbeat")
    turtle.queue_event("redstone")
    await gateway.clock.sleep(0.5)
    names = [ev.name for e in events for ev in e.payload.events]  # type: ignore[attr-defined]
    assert "redstone" in names
    await gateway.clock.sleep(25)
    assert beats


async def test_set_pose_and_status(gateway: GatewayService, turtle: EmulatedTurtle) -> None:
    pose = await gateway.set_pose(5, 10, 70, -3, 2)
    assert (pose.x, pose.y, pose.z, pose.heading, pose.source) == (10, 70, -3, 2, "server")
    assert gateway.pose(5) == pose
    status = await gateway.status(5)
    assert status.firmware == "2.0.0"
    assert await gateway.ping(5) == gateway.clock.now_ms()


async def test_command_log_and_topic(gateway: GatewayService, turtle: EmulatedTurtle) -> None:
    commands = collect(gateway.bus, "turtle.command")
    await gateway.exec(5, "return 42")
    cmd = commands[-1].payload
    assert (cmd.src, cmd.ok, cmd.values) == ("return 42", True, [42])  # type: ignore[attr-defined]


def test_decode_fixes_empty_objects() -> None:
    r = decode('{"type":"result","id":"a","ok":true,"n":0,"values":{},"ms":0}')
    assert r.values == []  # type: ignore[union-attr]
