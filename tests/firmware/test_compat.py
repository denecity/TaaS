"""Static checks: the firmware must run on Cobalt (CC: Tweaked's Lua 5.2 VM) and follow SPEC rules a test can't see."""

from __future__ import annotations

import re
from pathlib import Path

import pytest

from tests.firmware.harness import FIRMWARE, REPO

INSTALLER = REPO / "firmware" / "install.lua"


def strip_lua(src: str) -> str:
    """Removes comments and string literals (long and short), keeping line structure."""
    out: list[str] = []
    i, n = 0, len(src)
    while i < n:
        c = src[i]
        long_open = re.match(r"\[(=*)\[", src[i:])
        if src.startswith("--", i):
            m = re.match(r"--\[(=*)\[", src[i:])
            if m:
                end = src.find("]" + m.group(1) + "]", i)
                chunk = src[i : end + len(m.group(1)) + 2]
                out.append("\n" * chunk.count("\n"))
                i += len(chunk)
            else:
                while i < n and src[i] != "\n":
                    i += 1
        elif long_open:
            end = src.find("]" + long_open.group(1) + "]", i)
            chunk = src[i : end + len(long_open.group(1)) + 2]
            out.append('""' + "\n" * chunk.count("\n"))
            i += len(chunk)
        elif c in "\"'":
            j = i + 1
            while j < n and src[j] != c:
                j += 2 if src[j] == "\\" else 1
            out.append('""')
            i = j + 1
        else:
            out.append(c)
            i += 1
    return "".join(out)


FORBIDDEN = {
    r"//": "integer division (Lua 5.3)",
    r"(?<![~<>=])&|\|": "bitwise operator (Lua 5.3)",
    r"~(?!=)": "bitwise xor/not (Lua 5.3)",
    r"<<|>>": "shift operator (Lua 5.3)",
    r"\butf8\.": "utf8 library (Lua 5.3)",
    r"math\.(tointeger|type|ult)\b": "Lua 5.3 math function",
    r"string\.(pack|unpack|packsize)\b": "Lua 5.3 string packing",
    r"<const>|<close>": "Lua 5.4 attributes",
    r"\b(setfenv|getfenv|loadstring|module)\s*\(": "Lua 5.1 function",
    r"(?<![.\w])unpack\s*\(": "global unpack (use table.unpack)",
    r"table\.getn\b": "Lua 5.0 table.getn",
    r"\bio\.": "io library (use fs)",
    r"\btextutils\.serializeJSON\b": "textutils.serializeJSON (SPEC 6 forbids it)",
}


@pytest.mark.parametrize("path", [FIRMWARE, INSTALLER], ids=["firmware", "installer"])
@pytest.mark.parametrize(("pattern", "why"), list(FORBIDDEN.items()), ids=list(FORBIDDEN.values()))
def test_cobalt_compatible(path: Path, pattern: str, why: str) -> None:
    code = strip_lua(path.read_text(encoding="utf-8"))
    hits = [f"{no}: {line.strip()}" for no, line in enumerate(code.splitlines(), 1) if re.search(pattern, line)]
    assert not hits, f"{why}:\n" + "\n".join(hits)


def test_firmware_never_sleeps() -> None:
    code = strip_lua(FIRMWARE.read_text(encoding="utf-8"))
    assert not re.search(r"(?<![.\w])sleep\s*\(|os\.sleep", code)


def test_constants_are_top_level_locals() -> None:
    src = FIRMWARE.read_text(encoding="utf-8")
    names = [
        "DEFAULT_MAX_MESSAGE",
        "OUTBOX_LIMIT",
        "EVENT_BUFFER_LIMIT",
        "EVENT_FLUSH_S",
        "HOUSEKEEPING_S",
        "HEARTBEAT_MS",
        "CONNECT_TIMEOUT_S",
        "RECONNECT_QUICK_TRIES",
        "MAX_DEPTH",
        "MAX_BATCH_STEPS",
        "CHUNK_ASSEMBLY_TIMEOUT_MS",
        "MAX_ASSEMBLED_BYTES",
    ]
    head = src[: src.index("-- Encoder")]
    for name in names:
        assert re.search(rf"^local {name} = ", head, re.M), name


def test_section_order() -> None:
    src = FIRMWARE.read_text(encoding="utf-8")
    sections = ["Constants", "Encoder", "Outbox and connection", "Events", "Pose", "Command environment"]
    sections += ["Workers", "Handlers", "Housekeeping", "Startup", "Main loop"]
    positions = [src.index(f"-- {s}") for s in sections]
    assert positions == sorted(positions)


def test_strip_lua_handles_strings_and_comments() -> None:
    code = strip_lua("local a = 'x // y' -- c // d\nlocal b = [[ & ]] --[[ | ]] local c = \"\\\"|\"")
    assert "//" not in code
    assert "&" not in code
    assert "|" not in code
    assert "local c" in code
