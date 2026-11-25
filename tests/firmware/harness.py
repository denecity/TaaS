"""Python driver for the firmware harness (`harness.lua`): boots the firmware in Lua 5.2 and plays the server."""

from __future__ import annotations

import json
from collections.abc import Callable
from pathlib import Path
from typing import Any

import lupa.lua52 as lua52  # pyright: ignore[reportMissingTypeStubs]

HERE = Path(__file__).parent
REPO = HERE.parent.parent
FIRMWARE = REPO / "firmware" / "kinsky_turtle.lua"
ROM = HERE / "cc_rom"

Msg = dict[str, Any]


class Firmware:
    """One emulated turtle. Time is virtual; `run(ms)` advances it."""

    def __init__(self, *, source: str | None = None) -> None:
        self.lua: Any = lua52.LuaRuntime(encoding="latin-1", unpack_returned_tuples=True)
        self.H: Any = self.lua.execute((HERE / "harness.lua").read_text(encoding="utf-8"))
        for path in ROM.rglob("*.lua"):
            self.H.rom[f"rom/{path.relative_to(ROM).as_posix()}"] = path.read_text(encoding="utf-8")
        self.source = source if source is not None else FIRMWARE.read_text(encoding="utf-8")
        self.world: Any = self.H.world

    # -- lifecycle
    def boot(self, *args: str, run_ms: int = 200) -> Firmware:
        self.H.boot(self.source, *args)
        self.check()
        if run_ms:
            self.run(run_ms)
        return self

    def check(self) -> None:
        if self.H.crash is not None:
            raise AssertionError(f"firmware crashed: {self.H.crash}")

    @property
    def now(self) -> int:
        return int(self.H.now)

    @property
    def exited(self) -> bool:
        return bool(self.H.exited)

    def run(self, ms: int) -> None:
        self.H.run_to(self.H.now + ms)
        self.check()

    def run_until(self, pred: Callable[[], bool], timeout_ms: int = 60_000) -> None:
        deadline = self.now + timeout_ms
        while not pred():
            if self.now >= deadline or not self.H.step():
                if pred():
                    return
                raise AssertionError(f"condition not met within {timeout_ms} ms (virtual)")
            self.check()

    # -- server side
    def send(self, msg: Msg | str) -> None:
        self.H.server_send(msg if isinstance(msg, str) else json.dumps(msg))

    def request(self, **msg: Any) -> None:
        self.send(msg)

    def close_socket(self) -> None:
        self.H.server_close()

    @property
    def raw(self) -> list[str]:
        sent = self.H.sent
        return [str(sent[i]) for i in range(1, len(sent) + 1)]

    @property
    def messages(self) -> list[Msg]:
        return [json.loads(s) for s in self.raw]

    def results(self) -> list[Msg]:
        return [m for m in self.assembled() if m["type"] == "result"]

    def result(self, rid: str) -> Msg | None:
        for m in self.results():
            if m["id"] == rid:
                return m
        return None

    def wait_result(self, rid: str, timeout_ms: int = 60_000) -> Msg:
        self.run_until(lambda: self.result(rid) is not None, timeout_ms)
        r = self.result(rid)
        assert r is not None
        return r

    def call(self, rid: str, timeout_ms: int = 60_000, **msg: Any) -> Msg:
        self.request(id=rid, **msg)
        return self.wait_result(rid, timeout_ms)

    def exec(self, rid: str, src: str, **extra: Any) -> Msg:
        return self.call(rid, type="exec", src=src, **extra)

    def assembled(self) -> list[Msg]:
        """Messages with `chunk` sequences reassembled the way the server does it."""
        out: list[Msg] = []
        parts: dict[str, dict[int, str]] = {}
        for m in self.messages:
            if m["type"] != "chunk":
                out.append(m)
                continue
            got = parts.setdefault(m["chunk_of"], {})
            got[m["seq"]] = m["data"]
            if len(got) == m["total"]:
                out.append(json.loads("".join(got[i] for i in range(1, m["total"] + 1))))
                del parts[m["chunk_of"]]
        return out

    def of_type(self, kind: str) -> list[Msg]:
        return [m for m in self.assembled() if m["type"] == kind]

    def events(self) -> list[Msg]:
        return [e for m in self.of_type("events") for e in m["events"]]

    def output(self) -> str:
        return str(self.H.output_text())

    # -- world helpers
    def block(self, x: int, y: int, z: int, name: str = "minecraft:stone") -> None:
        self.H.set_block(x, y, z, name)

    def queue_event(self, *args: Any) -> None:
        self.H.queue_event(*args)

    def type_line(self, line: str) -> None:
        self.H.type_line(line)

    def lua_table(self, value: dict[str, Any]) -> Any:
        return self.lua.table_from(value)
