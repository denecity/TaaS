"""Repository-wide rules from IMPLEMENTATION_PLAN sections 0 and 3 that are checked by scanning source files."""

from __future__ import annotations

import ast
import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SRC = ROOT / "src" / "taas"
BACKLOG = ROOT / "docs" / "BACKLOG.md"

TODO_RE = re.compile(r"\b(TODO|FIXME)\b")
BACKLOG_REF_RE = re.compile(r"BACKLOG-(\d+)")


def _source_files() -> list[Path]:
    files: list[Path] = []
    files += SRC.rglob("*.py")
    files += (ROOT / "firmware").glob("*.lua")
    frontend_src = ROOT / "frontend" / "src"
    if frontend_src.exists():
        files += [p for p in frontend_src.rglob("*") if p.suffix in {".ts", ".tsx"} and p.name != "generated.ts"]
    files += (ROOT / "scripts").glob("*.py")
    return files


def test_todos_reference_backlog_entries() -> None:
    known = set(BACKLOG_REF_RE.findall(BACKLOG.read_text(encoding="utf-8")))
    offenders: list[str] = []
    for path in _source_files():
        for lineno, line in enumerate(path.read_text(encoding="utf-8").splitlines(), 1):
            if TODO_RE.search(line):
                refs = BACKLOG_REF_RE.findall(line)
                if not refs or any(r not in known for r in refs):
                    offenders.append(f"{path.relative_to(ROOT)}:{lineno}: {line.strip()}")
    assert not offenders, "TODO/FIXME without a known BACKLOG-<n> reference:\n" + "\n".join(offenders)


# Direct time access is only allowed inside core/clock.py (plan 3.4).
CLOCK_RE = re.compile(r"\btime\.time\(|\btime\.monotonic\(|\basyncio\.sleep\(|\.call_later\(|\bdatetime\.now\(")


def test_only_core_clock_reads_time() -> None:
    offenders: list[str] = []
    for path in SRC.rglob("*.py"):
        if path == SRC / "core" / "clock.py":
            continue
        for lineno, line in enumerate(path.read_text(encoding="utf-8").splitlines(), 1):
            code = line.split("#", 1)[0]
            if CLOCK_RE.search(code):
                offenders.append(f"{path.relative_to(ROOT)}:{lineno}: {line.strip()}")
    assert not offenders, "direct clock access outside core.clock:\n" + "\n".join(offenders)


def _module_of(path: Path) -> str | None:
    rel = path.relative_to(SRC).parts
    return rel[0] if len(rel) > 1 else None


def test_cross_module_imports_use_public_api() -> None:
    """A module imports another module only through its package (`from taas.world import X`), plan 3.1."""
    offenders: list[str] = []
    for path in SRC.rglob("*.py"):
        own = _module_of(path)
        tree = ast.parse(path.read_text(encoding="utf-8"))
        for node in ast.walk(tree):
            names: list[str] = []
            if isinstance(node, ast.ImportFrom) and node.module and node.level == 0:
                names = [node.module]
            elif isinstance(node, ast.Import):
                names = [a.name for a in node.names]
            for name in names:
                parts = name.split(".")
                if len(parts) >= 3 and parts[0] == "taas" and parts[1] != own:
                    offenders.append(f"{path.relative_to(ROOT)}: imports {name}")
    assert not offenders, "cross-module imports must go through the package __init__:\n" + "\n".join(offenders)
