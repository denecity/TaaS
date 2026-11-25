"""In-process event bus with typed topics (IMPLEMENTATION_PLAN 3.10).

Every topic has exactly one payload model. Modules declare their topics in a `TOPICS` mapping, and the app
registers them on the bus at wiring time. Delivery is in order per subscriber through bounded queues; a subscriber
that can't keep up is dropped instead of blocking publishers.
"""

from __future__ import annotations

import asyncio
import contextvars
import fnmatch
import logging
from collections.abc import AsyncIterator, Callable, Iterable, Mapping
from typing import Any

from pydantic import BaseModel, SerializeAsAny

from taas.core.clock import Clock
from taas.core.models import TaasModel

log = logging.getLogger("taas.bus")

DEFAULT_QUEUE_SIZE = 1000

_in_callback: contextvars.ContextVar[bool] = contextvars.ContextVar("taas_bus_in_callback", default=False)


class Envelope(TaasModel):
    """One published event."""

    topic: str
    t: int
    payload: SerializeAsAny[BaseModel]

    def to_json_dict(self) -> dict[str, Any]:
        return {"topic": self.topic, "t": self.t, "payload": self.payload.model_dump(mode="json")}


class LogEntry(TaasModel):
    """Payload of the `log` topic: one log record (level >= INFO)."""

    t: int
    level: str
    logger: str
    message: str
    turtle_id: int | None = None
    task_id: str | None = None
    swarm_id: str | None = None
    request_id: str | None = None


CORE_TOPICS: Mapping[str, type[BaseModel]] = {"log": LogEntry}


class SubscriberDropped(Exception):
    """Raised from a subscription's iterator after it was dropped for falling behind."""


class Subscription:
    """An async iterator of envelopes matching a set of glob patterns. Patterns can change while subscribed."""

    def __init__(self, bus: Bus, patterns: Iterable[str], maxsize: int) -> None:
        self._bus = bus
        self._patterns: set[str] = set(patterns)
        self._queue: asyncio.Queue[Envelope | None] = asyncio.Queue(maxsize=maxsize + 1)
        self._maxsize = maxsize
        self.dropped = False
        self.closed = False

    @property
    def patterns(self) -> frozenset[str]:
        return frozenset(self._patterns)

    def set_patterns(self, patterns: Iterable[str]) -> None:
        self._patterns = set(patterns)

    def add_patterns(self, patterns: Iterable[str]) -> None:
        self._patterns.update(patterns)

    def remove_patterns(self, patterns: Iterable[str]) -> None:
        self._patterns.difference_update(patterns)

    def matches(self, topic: str) -> bool:
        return any(fnmatch.fnmatchcase(topic, p) for p in self._patterns)

    def _offer(self, env: Envelope) -> None:
        if self.closed:
            return
        if self._queue.qsize() >= self._maxsize:
            self.dropped = True
            self._close_with_sentinel()
            log.warning("bus subscriber dropped after %d undelivered events", self._maxsize)
            return
        self._queue.put_nowait(env)

    def _close_with_sentinel(self) -> None:
        self.closed = True
        self._bus._unsubscribe(self)
        while not self._queue.empty():
            self._queue.get_nowait()
        self._queue.put_nowait(None)

    def close(self) -> None:
        if not self.closed:
            self._close_with_sentinel()

    def pending(self) -> int:
        return self._queue.qsize()

    def get_nowait(self) -> Envelope | None:
        """Next envelope if one is queued, else None (raises SubscriberDropped / StopAsyncIteration semantics)."""
        if self._queue.empty():
            return None
        env = self._queue.get_nowait()
        if env is None:
            self._queue.put_nowait(None)
            if self.dropped:
                raise SubscriberDropped
            return None
        return env

    def __aiter__(self) -> AsyncIterator[Envelope]:
        return self

    async def __anext__(self) -> Envelope:
        env = await self._queue.get()
        if env is None:
            self._queue.put_nowait(None)  # keep the iterator terminated for later calls
            if self.dropped:
                raise SubscriberDropped
            raise StopAsyncIteration
        return env


class Bus:
    """Publish/subscribe on string topics with typed payloads."""

    def __init__(self, clock: Clock, topics: Mapping[str, type[BaseModel]] | None = None) -> None:
        self._clock = clock
        self._topics: dict[str, type[BaseModel]] = {}
        self._subs: list[Subscription] = []
        self._callbacks: list[tuple[str, Callable[[Envelope], None]]] = []
        self.register_topics(CORE_TOPICS)
        if topics:
            self.register_topics(topics)

    @property
    def topics(self) -> Mapping[str, type[BaseModel]]:
        return dict(self._topics)

    def register_topics(self, topics: Mapping[str, type[BaseModel]]) -> None:
        for name, model in topics.items():
            existing = self._topics.get(name)
            if existing is not None and existing is not model:
                raise ValueError(f"topic {name!r} already registered with {existing.__name__}")
            self._topics[name] = model

    def publish(self, topic: str, payload: BaseModel) -> Envelope:
        """Publishes synchronously: callbacks run inline, subscriber queues are filled without awaiting."""
        model = self._topics.get(topic)
        if model is None:
            raise KeyError(f"unregistered topic {topic!r}")
        if not isinstance(payload, model):
            raise TypeError(f"topic {topic!r} expects {model.__name__}, got {type(payload).__name__}")
        env = Envelope(topic=topic, t=self._clock.now_ms(), payload=payload)
        for pattern, cb in list(self._callbacks):
            if fnmatch.fnmatchcase(topic, pattern):
                token = _in_callback.set(True)
                try:
                    cb(env)
                except Exception:
                    if topic != "log":
                        log.exception("bus callback for %s failed", topic)
                finally:
                    _in_callback.reset(token)
        for sub in list(self._subs):
            if sub.matches(topic):
                sub._offer(env)
        return env

    def subscribe(self, *patterns: str, maxsize: int = DEFAULT_QUEUE_SIZE) -> Subscription:
        """Returns a subscription for the given glob patterns (e.g. `turtle.*`). Close it when done."""
        sub = Subscription(self, patterns, maxsize)
        self._subs.append(sub)
        return sub

    def subscribe_callback(self, pattern: str, cb: Callable[[Envelope], None]) -> Callable[[], None]:
        """Registers a synchronous callback. Returns a function that removes it."""
        entry = (pattern, cb)
        self._callbacks.append(entry)

        def remove() -> None:
            if entry in self._callbacks:
                self._callbacks.remove(entry)

        return remove

    def _unsubscribe(self, sub: Subscription) -> None:
        if sub in self._subs:
            self._subs.remove(sub)

    @property
    def subscriber_count(self) -> int:
        return len(self._subs)


def in_bus_callback() -> bool:
    """True while a bus callback runs (used by the log handler to avoid feedback loops)."""
    return _in_callback.get()
