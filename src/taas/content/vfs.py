"""VirtualFS: a merged, read-only view over jars and folders, with precedence (IMPLEMENTATION_PLAN 5.1, 5.2).

Layers are added lowest precedence first. A layer may be limited to `data/` or `assets/` (data packs carry only
data, resource packs only assets). Jar-in-jar files are opened from memory.
"""

from __future__ import annotations

import io
import zipfile
from collections.abc import Iterator
from dataclasses import dataclass, field
from pathlib import Path
from typing import Literal, Protocol

Scope = Literal["all", "data", "assets"]


class FileTree(Protocol):
    def names(self) -> list[str]: ...

    def read(self, path: str) -> bytes: ...


class ZipTree:
    """A zip (jar) file, from disk or from bytes."""

    def __init__(self, source: Path | bytes, label: str) -> None:
        self.label = label
        self._zip = zipfile.ZipFile(io.BytesIO(source) if isinstance(source, bytes) else source)
        self._names = [n for n in self._zip.namelist() if not n.endswith("/")]

    def names(self) -> list[str]:
        return self._names

    def read(self, path: str) -> bytes:
        return self._zip.read(path)

    def nested_jars(self) -> list[tuple[str, bytes]]:
        """Jar-in-jar: `META-INF/jarjar/*.jar` (NeoForge/Forge) and `META-INF/jars/*.jar` (Fabric)."""
        return [
            (n, self._zip.read(n))
            for n in self._names
            if n.endswith(".jar") and (n.startswith(("META-INF/jarjar/", "META-INF/jars/")))
        ]

    def close(self) -> None:
        self._zip.close()


class DirTree:
    """A folder on disk."""

    def __init__(self, root: Path, label: str) -> None:
        self.root = root
        self.label = label
        self._names: list[str] | None = None

    def names(self) -> list[str]:
        if self._names is None:
            self._names = sorted(p.relative_to(self.root).as_posix() for p in self.root.rglob("*") if p.is_file())
        return self._names

    def read(self, path: str) -> bytes:
        return (self.root / path).read_bytes()


@dataclass
class Layer:
    name: str
    kind: str
    """`vanilla`, `mod`, `resourcepack`, `datapack`, `kubejs`, `plugin`..."""
    tree: FileTree
    scope: Scope = "all"
    mod_id: str | None = None

    def visible(self, path: str) -> bool:
        if self.scope == "all":
            return True
        return path.startswith(f"{self.scope}/")


@dataclass
class VirtualFS:
    layers: list[Layer] = field(default_factory=list)
    _index: dict[str, list[int]] | None = None

    def add(self, layer: Layer) -> None:
        self.layers.append(layer)
        self._index = None

    def _build(self) -> dict[str, list[int]]:
        if self._index is None:
            idx: dict[str, list[int]] = {}
            for i, layer in enumerate(self.layers):
                for n in layer.tree.names():
                    if layer.visible(n):
                        idx.setdefault(n, []).append(i)
            self._index = idx
        return self._index

    def exists(self, path: str) -> bool:
        return path in self._build()

    def read(self, path: str) -> bytes:
        """The highest-precedence version of a file."""
        idx = self._build().get(path)
        if not idx:
            raise FileNotFoundError(path)
        return self.layers[idx[-1]].tree.read(path)

    def read_text(self, path: str) -> str:
        return self.read(path).decode("utf-8-sig", errors="replace")

    def versions(self, path: str) -> list[tuple[Layer, bytes]]:
        """Every layer's version of a file, lowest precedence first (tags merge across them)."""
        return [(self.layers[i], self.layers[i].tree.read(path)) for i in self._build().get(path, [])]

    def layer_of(self, path: str) -> Layer | None:
        idx = self._build().get(path)
        return self.layers[idx[-1]] if idx else None

    def files(self, prefix: str = "", suffix: str = "") -> Iterator[str]:
        for n in sorted(self._build()):
            if n.startswith(prefix) and n.endswith(suffix):
                yield n

    def glob_data(self, folder: str, suffix: str = ".json") -> Iterator[tuple[str, str, str]]:
        """`data/<ns>/<folder>/<path><suffix>` → `(namespace, path, file)`."""
        for n in self.files("data/", suffix):
            parts = n.split("/", 2)
            if len(parts) == 3 and parts[2].startswith(f"{folder}/"):
                yield parts[1], parts[2][len(folder) + 1 : -len(suffix)], n
