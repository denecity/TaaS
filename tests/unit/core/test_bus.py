from __future__ import annotations

import pytest

from taas.core import Bus, Envelope, SubscriberDropped, TaasModel, VirtualClock


class Ping(TaasModel):
    n: int


class Other(TaasModel):
    s: str


def make_bus() -> Bus:
    return Bus(VirtualClock(), {"turtle.connected": Ping, "turtle.pose": Ping, "task.status": Other})


async def test_patterns_and_order() -> None:
    bus = make_bus()
    turtles = bus.subscribe("turtle.*")
    everything = bus.subscribe("*")
    for i in range(5):
        bus.publish("turtle.connected" if i % 2 else "turtle.pose", Ping(n=i))
    bus.publish("task.status", Other(s="x"))
    got = [turtles.get_nowait() for _ in range(5)]
    assert [e.payload.n for e in got if e and isinstance(e.payload, Ping)] == [0, 1, 2, 3, 4]
    assert turtles.get_nowait() is None
    assert everything.pending() == 6


async def test_unregistered_topic_and_wrong_payload() -> None:
    bus = make_bus()
    with pytest.raises(KeyError):
        bus.publish("nope", Ping(n=1))
    with pytest.raises(TypeError):
        bus.publish("turtle.pose", Other(s="x"))
    with pytest.raises(ValueError, match="already registered"):
        bus.register_topics({"turtle.pose": Other})


async def test_slow_subscriber_is_dropped_not_blocking() -> None:
    bus = make_bus()
    slow = bus.subscribe("turtle.*", maxsize=10)
    fast = bus.subscribe("turtle.*", maxsize=100)
    for i in range(20):
        bus.publish("turtle.pose", Ping(n=i))
    assert slow.dropped
    assert fast.pending() == 20
    with pytest.raises(SubscriberDropped):
        await anext(slow)
    assert bus.subscriber_count == 1


async def test_callbacks_and_iteration() -> None:
    bus = make_bus()
    seen: list[Envelope] = []
    remove = bus.subscribe_callback("turtle.*", seen.append)

    def boom(_: Envelope) -> None:
        raise RuntimeError("callback errors are logged, not raised")

    bus.subscribe_callback("turtle.pose", boom)
    sub = bus.subscribe("turtle.pose")
    bus.publish("turtle.pose", Ping(n=1))
    remove()
    bus.publish("turtle.pose", Ping(n=2))
    assert len(seen) == 1
    first = await anext(sub)
    assert first.topic == "turtle.pose"
    assert first.to_json_dict()["payload"] == {"n": 1}
    sub.close()
    bus.publish("turtle.pose", Ping(n=3))
    assert sub.closed


async def test_dynamic_patterns() -> None:
    bus = make_bus()
    sub = bus.subscribe()
    bus.publish("turtle.pose", Ping(n=1))
    assert sub.pending() == 0
    sub.add_patterns(["turtle.pose"])
    bus.publish("turtle.pose", Ping(n=2))
    sub.remove_patterns(["turtle.pose"])
    bus.publish("turtle.pose", Ping(n=3))
    assert sub.pending() == 1
