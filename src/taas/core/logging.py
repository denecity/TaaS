"""Logging setup: context via contextvars, console + rotating JSON file + bus sinks (IMPLEMENTATION_PLAN 3.7)."""

from __future__ import annotations

import contextlib
import contextvars
import json
import logging
import logging.handlers
import sys
from collections.abc import Generator
from pathlib import Path
from typing import Any

from taas.core.bus import Bus, LogEntry, in_bus_callback
from taas.core.clock import Clock

CONTEXT_KEYS = ("turtle_id", "task_id", "swarm_id", "request_id")

_ctx: dict[str, contextvars.ContextVar[Any]] = {
    k: contextvars.ContextVar(f"taas_log_{k}", default=None) for k in CONTEXT_KEYS
}


@contextlib.contextmanager
def log_context(**values: Any) -> Generator[None]:
    """Adds context (turtle_id, task_id, swarm_id, request_id) to every log record inside the block."""
    tokens: list[tuple[contextvars.ContextVar[Any], contextvars.Token[Any]]] = []
    for k, v in values.items():
        var = _ctx.get(k)
        if var is None:
            raise KeyError(f"unknown log context key {k!r}")
        tokens.append((var, var.set(v)))
    try:
        yield
    finally:
        for var, token in reversed(tokens):
            var.reset(token)


def current_context() -> dict[str, Any]:
    return {k: v.get() for k, v in _ctx.items() if v.get() is not None}


class ContextFilter(logging.Filter):
    def filter(self, record: logging.LogRecord) -> bool:
        for k, var in _ctx.items():
            if not hasattr(record, k):
                setattr(record, k, var.get())
        return True


class JsonFormatter(logging.Formatter):
    def __init__(self, clock: Clock) -> None:
        super().__init__()
        self._clock = clock

    def format(self, record: logging.LogRecord) -> str:
        out: dict[str, Any] = {
            "time": self.formatTime(record, "%Y-%m-%dT%H:%M:%S"),
            "t": self._clock.now_ms(),
            "level": record.levelname,
            "logger": record.name,
            "message": record.getMessage(),
        }
        for k in CONTEXT_KEYS:
            v = getattr(record, k, None)
            if v is not None:
                out[k] = v
        if record.exc_info:
            out["exc"] = self.formatException(record.exc_info)
        return json.dumps(out, ensure_ascii=False, default=str)


class ColorFormatter(logging.Formatter):
    COLORS = {"DEBUG": "\x1b[2m", "INFO": "", "WARNING": "\x1b[33m", "ERROR": "\x1b[31m", "CRITICAL": "\x1b[1;31m"}

    def __init__(self, color: bool) -> None:
        super().__init__("%(asctime)s %(levelname)-7s %(name)s: %(message)s", "%H:%M:%S")
        self._color = color

    def format(self, record: logging.LogRecord) -> str:
        msg = super().format(record)
        ctx = " ".join(f"{k}={getattr(record, k)}" for k in CONTEXT_KEYS if getattr(record, k, None) is not None)
        if ctx:
            msg = f"{msg} [{ctx}]"
        if self._color:
            return f"{self.COLORS.get(record.levelname, '')}{msg}\x1b[0m"
        return msg


class BusHandler(logging.Handler):
    """Publishes records (level >= INFO) on the `log` topic for the console screen."""

    def __init__(self, bus: Bus, clock: Clock) -> None:
        super().__init__(level=logging.INFO)
        self._bus = bus
        self._clock = clock
        self._emitting = False

    def emit(self, record: logging.LogRecord) -> None:
        if self._emitting or in_bus_callback() or record.name == "taas.bus":
            return
        self._emitting = True
        try:
            self._bus.publish(
                "log",
                LogEntry(
                    t=self._clock.now_ms(),
                    level=record.levelname,
                    logger=record.name,
                    message=record.getMessage(),
                    turtle_id=getattr(record, "turtle_id", None),
                    task_id=getattr(record, "task_id", None),
                    swarm_id=getattr(record, "swarm_id", None),
                    request_id=getattr(record, "request_id", None),
                ),
            )
        except Exception:
            self.handleError(record)
        finally:
            self._emitting = False


def setup_logging(
    *, level: str, clock: Clock, log_dir: Path | None, json_file: bool = True, bus: Bus | None = None
) -> list[logging.Handler]:
    """Configures the `taas` logger tree. Returns the handlers it installed (removed again by `teardown_logging`)."""
    root = logging.getLogger("taas")
    root.setLevel(level.upper())
    root.propagate = False
    handlers: list[logging.Handler] = []

    console = logging.StreamHandler(sys.stderr)
    console.setFormatter(ColorFormatter(color=sys.stderr.isatty()))
    handlers.append(console)

    if log_dir is not None and json_file:
        log_dir.mkdir(parents=True, exist_ok=True)
        file_handler = logging.handlers.RotatingFileHandler(
            log_dir / "taas.jsonl", maxBytes=10 * 1024 * 1024, backupCount=10, encoding="utf-8"
        )
        file_handler.setFormatter(JsonFormatter(clock))
        handlers.append(file_handler)

    if bus is not None:
        handlers.append(BusHandler(bus, clock))

    ctx_filter = ContextFilter()
    for h in handlers:
        h.addFilter(ctx_filter)
        root.addHandler(h)
    return handlers


def teardown_logging(handlers: list[logging.Handler]) -> None:
    root = logging.getLogger("taas")
    for h in handlers:
        root.removeHandler(h)
        h.close()
