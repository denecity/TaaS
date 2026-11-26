"""Where content comes from: the vanilla jar, mod jars (with jar-in-jar), resource packs, data packs and their
loaders, KubeJS virtual packs (IMPLEMENTATION_PLAN 5.1). Each loader is one small `ContentSource` class.
"""

from __future__ import annotations

import contextlib
import hashlib
import json
import logging
import re
import zipfile
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, ClassVar

from taas.content.vfs import DirTree, Layer, Scope, ZipTree

log = logging.getLogger("taas.content")


@dataclass
class PackInfo:
    minecraft: str | None = None
    loader: str | None = None
    loader_version: str | None = None
    name: str | None = None
    version: str | None = None


@dataclass
class SourceContext:
    client_path: Path
    vanilla_jar: Path | None = None
    language: str = "en_us"
    warnings: list[str] = field(default_factory=list)


class ContentSource:
    """Produces layers, lowest precedence first."""

    name: ClassVar[str] = ""
    rank: ClassVar[int] = 0
    """Order between sources (lower loads first, so higher ranks win)."""

    def layers(self, ctx: SourceContext) -> list[Layer]:
        raise NotImplementedError

    def fingerprint(self, ctx: SourceContext) -> list[str]:
        """Strings that change when this source's files change (for the snapshot id)."""
        return [f"{layer.kind}:{layer.name}" for layer in self.layers(ctx)]


def _file_fp(p: Path) -> str:
    st = p.stat()
    return f"{p.name}:{st.st_size}:{_sha1(p)}"


def _sha1(p: Path) -> str:
    h = hashlib.sha1(usedforsecurity=False)
    with p.open("rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def _dir_fp(root: Path) -> list[str]:
    out: list[str] = []
    for p in sorted(root.rglob("*")):
        if p.is_file():
            st = p.stat()
            out.append(f"{p.relative_to(root).as_posix()}:{st.st_size}:{int(st.st_mtime)}")
    return out


def _pack_layer(path: Path, kind: str, scope: Scope) -> Layer | None:
    """A pack as a zip or a folder (with `pack.mcmeta`)."""
    try:
        if path.is_file() and path.suffix.lower() in (".zip", ".jar"):
            return Layer(path.name, kind, ZipTree(path, path.name), scope)
        if path.is_dir():
            return Layer(path.name, kind, DirTree(path, path.name), scope)
    except zipfile.BadZipFile:
        log.warning("not a zip: %s", path)
    return None


class VanillaSource(ContentSource):
    name = "vanilla"
    rank = 0

    def layers(self, ctx: SourceContext) -> list[Layer]:
        if ctx.vanilla_jar is None or not ctx.vanilla_jar.exists():
            return []
        return [Layer("minecraft", "vanilla", ZipTree(ctx.vanilla_jar, "minecraft"), "all", mod_id="minecraft")]

    def fingerprint(self, ctx: SourceContext) -> list[str]:
        return [f"vanilla:{ctx.vanilla_jar.name}"] if ctx.vanilla_jar and ctx.vanilla_jar.exists() else []


class ModJarsSource(ContentSource):
    """`mods/*.jar` plus their nested jars."""

    name = "mods"
    rank = 10

    def jars(self, ctx: SourceContext) -> list[Path]:
        d = ctx.client_path / "mods"
        return sorted(p for p in d.glob("*.jar") if p.is_file()) if d.is_dir() else []

    def layers(self, ctx: SourceContext) -> list[Layer]:
        out: list[Layer] = []
        for jar in self.jars(ctx):
            try:
                tree = ZipTree(jar, jar.name)
            except zipfile.BadZipFile:
                ctx.warnings.append(f"not a jar: {jar.name}")
                continue
            for inner_name, data in self._nested(tree):
                try:
                    out.append(Layer(f"{jar.name}!{inner_name}", "mod", ZipTree(data, inner_name)))
                except zipfile.BadZipFile:
                    ctx.warnings.append(f"bad nested jar {inner_name} in {jar.name}")
            out.append(Layer(jar.name, "mod", tree))
        return out

    def _nested(self, tree: ZipTree, depth: int = 0) -> list[tuple[str, bytes]]:
        out: list[tuple[str, bytes]] = []
        for name, data in tree.nested_jars():
            if depth < 3:
                with contextlib.suppress(zipfile.BadZipFile):
                    out.extend(self._nested(ZipTree(data, name), depth + 1))
            out.append((name.rsplit("/", 1)[-1], data))
        return out

    def fingerprint(self, ctx: SourceContext) -> list[str]:
        return [f"mod:{_file_fp(p)}" for p in self.jars(ctx)]


def enabled_resource_packs(options_txt: Path) -> list[str]:
    """`resourcePacks:[...]` from options.txt, lowest precedence first. Only `file/` entries are folders/zips."""
    if not options_txt.is_file():
        return []
    for line in options_txt.read_text(encoding="utf-8", errors="replace").splitlines():
        if line.startswith("resourcePacks:"):
            try:
                packs: Any = json.loads(line.split(":", 1)[1])
            except json.JSONDecodeError:
                return []
            return [str(p)[5:] for p in packs if isinstance(p, str) and p.startswith("file/")]
    return []


class ResourcePacksSource(ContentSource):
    name = "resourcepacks"
    rank = 20

    def paths(self, ctx: SourceContext) -> list[Path]:
        root = ctx.client_path / "resourcepacks"
        return [root / n for n in enabled_resource_packs(ctx.client_path / "options.txt") if (root / n).exists()]

    def layers(self, ctx: SourceContext) -> list[Layer]:
        return [la for p in self.paths(ctx) if (la := _pack_layer(p, "resourcepack", "assets")) is not None]

    def fingerprint(self, ctx: SourceContext) -> list[str]:
        return [f"rp:{p.name}:{p.stat().st_size}" for p in self.paths(ctx)]


class _FolderOfPacks(ContentSource):
    folder: ClassVar[str] = ""
    scope: ClassVar[Scope] = "data"
    kind: ClassVar[str] = "datapack"

    def paths(self, ctx: SourceContext) -> list[Path]:
        root = ctx.client_path / self.folder
        if not root.is_dir():
            return []
        return sorted(p for p in root.iterdir() if p.is_dir() or p.suffix.lower() in (".zip", ".jar"))

    def layers(self, ctx: SourceContext) -> list[Layer]:
        return [la for p in self.paths(ctx) if (la := _pack_layer(p, self.kind, self.scope)) is not None]

    def fingerprint(self, ctx: SourceContext) -> list[str]:
        out: list[str] = []
        for p in self.paths(ctx):
            out.extend(f"{self.name}:{p.name}:{x}" for x in ([_file_fp(p)] if p.is_file() else _dir_fp(p)))
        return out


class DatapacksSource(_FolderOfPacks):
    name = "datapacks"
    rank = 30
    folder = "datapacks"


class OpenLoaderSource(_FolderOfPacks):
    """OpenLoader: `config/openloader/packs/` (both data and assets) and the older `config/openloader/data/`."""

    name = "openloader"
    rank = 31
    folder = "config/openloader/packs"
    scope = "all"

    def paths(self, ctx: SourceContext) -> list[Path]:
        out = super().paths(ctx)
        legacy = ctx.client_path / "config/openloader/data"
        if legacy.is_dir():
            out.extend(sorted(p for p in legacy.iterdir() if p.is_dir() or p.suffix.lower() == ".zip"))
        return out


class PaxiSource(_FolderOfPacks):
    name = "paxi"
    rank = 32
    folder = "config/paxi/datapacks"


class MoonlightSource(_FolderOfPacks):
    name = "moonlight"
    rank = 33
    folder = "moonlight-global-datapacks"


class KubeJSSource(ContentSource):
    """KubeJS virtual packs: `kubejs/data/` (data) and `kubejs/assets/` (assets, above the mods)."""

    name = "kubejs"
    rank = 40

    def layers(self, ctx: SourceContext) -> list[Layer]:
        out: list[Layer] = []
        root = ctx.client_path / "kubejs"
        for sub in ("assets", "data"):
            d = root / sub
            if d.is_dir():
                out.append(Layer(f"kubejs/{sub}", "kubejs", _Prefixed(DirTree(d, sub), sub), sub))  # pyright: ignore[reportArgumentType]
        return out

    def fingerprint(self, ctx: SourceContext) -> list[str]:
        out: list[str] = []
        for sub in ("assets", "data"):
            d = ctx.client_path / "kubejs" / sub
            if d.is_dir():
                out.extend(f"kubejs/{sub}/{x}" for x in _dir_fp(d))
        return out


class _Prefixed:
    """A folder whose files appear under `prefix/` (kubejs/data/... → data/...)."""

    def __init__(self, tree: DirTree, prefix: str) -> None:
        self.tree = tree
        self.prefix = prefix

    def names(self) -> list[str]:
        return [f"{self.prefix}/{n}" for n in self.tree.names()]

    def read(self, path: str) -> bytes:
        return self.tree.read(path[len(self.prefix) + 1 :])


CORE_SOURCES: tuple[type[ContentSource], ...] = (
    VanillaSource,
    ModJarsSource,
    ResourcePacksSource,
    DatapacksSource,
    OpenLoaderSource,
    PaxiSource,
    MoonlightSource,
    KubeJSSource,
)


# -- version and pack detection

_NEOFORGE_MC = re.compile(r"^(\d+)\.(\d+)\.")


def detect_pack(client_path: Path, setting: str | None = None) -> PackInfo:
    """Minecraft version and pack identity; the first source that knows wins (IMPLEMENTATION_PLAN 5.1)."""
    info = PackInfo(minecraft=setting)
    manifest = _json(client_path / "manifest.json")
    if manifest:
        mc = manifest.get("minecraft") or {}
        info.minecraft = info.minecraft or mc.get("version")
        for ml in mc.get("modLoaders") or []:
            if isinstance(ml, dict) and ml.get("primary", True) and isinstance(ml.get("id"), str):  # pyright: ignore[reportUnknownMemberType]
                loader, _, ver = str(ml["id"]).partition("-")  # pyright: ignore[reportUnknownArgumentType]
                info.loader, info.loader_version = loader, ver
                break
        info.name = manifest.get("name")
        info.version = manifest.get("version")
    inst = _json(client_path / "minecraftinstance.json")
    if inst:
        info.minecraft = info.minecraft or inst.get("gameVersion")
        base = inst.get("baseModLoader") or {}
        if not info.loader and isinstance(base, dict):
            name = str(base.get("name") or "")  # pyright: ignore[reportUnknownArgumentType]
            loader, _, ver = name.partition("-")
            info.loader, info.loader_version = loader or None, ver or None
        info.name = info.name or inst.get("name")
    mmc = _json(client_path.parent / "mmc-pack.json")
    if mmc:
        for comp in mmc.get("components") or []:
            if not isinstance(comp, dict):
                continue
            uid, ver = comp.get("uid"), comp.get("version")  # pyright: ignore[reportUnknownMemberType, reportUnknownVariableType]
            if uid == "net.minecraft":
                info.minecraft = info.minecraft or str(ver)  # pyright: ignore[reportUnknownArgumentType]
            elif uid in ("net.neoforged", "net.fabricmc.fabric-loader") and not info.loader:
                info.loader = "neoforge" if uid == "net.neoforged" else "fabric"
                info.loader_version = str(ver)  # pyright: ignore[reportUnknownArgumentType]
    vi = _json(client_path / "version_info.json")
    if vi and not info.version:
        info.version = vi.get("version")
    if info.minecraft is None:
        info.minecraft = _from_loader_jars(client_path / "mods")
    return info


def _from_loader_jars(mods: Path) -> str | None:
    """NeoForge 21.1.x → Minecraft 1.21.1 (NeoForge versions are `<minor>.<patch>.<build>`)."""
    if not mods.is_dir():
        return None
    for jar in mods.glob("*.jar"):
        try:
            with zipfile.ZipFile(jar) as z:
                if "META-INF/neoforge.mods.toml" not in z.namelist():
                    continue
                text = z.read("META-INF/neoforge.mods.toml").decode("utf-8", errors="replace")
        except (zipfile.BadZipFile, OSError):
            continue
        m = re.search(r'modId\s*=\s*"minecraft"[^\[]*?versionRange\s*=\s*"\[([0-9.]+)', text, re.S)
        if m:
            return m.group(1)
    return None


def _json(p: Path) -> dict[str, Any] | None:
    if not p.is_file():
        return None
    try:
        v = json.loads(p.read_text(encoding="utf-8-sig"))
    except (json.JSONDecodeError, OSError):
        return None
    return v if isinstance(v, dict) else None  # pyright: ignore[reportUnknownVariableType]
