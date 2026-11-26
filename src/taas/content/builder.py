"""The snapshot builder: sources → VirtualFS → readers → adapters → one snapshot database plus assets
(IMPLEMENTATION_PLAN 5.3).

The pipeline is a fixed list of stages. Each stage commits in one transaction, together with its report entries,
and is recorded in the `stages` table. A re-run skips finished stages (later stages read what they need back
from the database), and icons already on disk are kept, so an interrupted import resumes where it stopped. A
snapshot is complete once every stage has finished. Importing an unchanged client again is a no-op.

Runs in a worker process (`child_main`, spawned by `ContentService`), or in-process for tests. The worker
re-creates the plugin loader itself, because adapters are plain functions that can't cross the process boundary.
"""

from __future__ import annotations

import hashlib
import json
import logging
from collections import Counter
from collections.abc import Callable, Iterable
from dataclasses import dataclass, field
from multiprocessing.connection import Connection
from pathlib import Path
from typing import Any, cast

from taas.content.models import (
    BlockInfo,
    ImportProgress,
    ItemInfo,
    ModInfo,
    ProgressionNode,
    Recipe,
    ReportEntry,
    ReportLevel,
    SnapshotInfo,
    namespace,
    rl,
)
from taas.content.readers.advancements import read_advancements
from taas.content.readers.blockstates import BlockStates, ModelRef, read_blockstates
from taas.content.readers.common import ReadIssue, as_dict, as_list
from taas.content.readers.export import RuntimeExport, read_export
from taas.content.readers.items import derive_items
from taas.content.readers.lang import display_name, read_lang
from taas.content.readers.loot import read_loot
from taas.content.readers.models import ModelResolver, ResolvedModel
from taas.content.readers.mods import read_mods
from taas.content.readers.recipes import read_recipes
from taas.content.readers.tags import read_tags
from taas.content.readers.textures import load_texture
from taas.content.recipes import AdapterContext, RecipeAdapter, normalize
from taas.content.render import (
    FOLIAGE_TINT,
    GRASS_TINT,
    cube_faces,
    describe,
    face_tinted,
    flat_icon,
    iso_icon,
    pack,
    tint,
)
from taas.content.sources import CORE_SOURCES, ContentSource, PackInfo, SourceContext, detect_pack
from taas.content.store import SnapshotStore
from taas.content.vfs import Layer, VirtualFS
from taas.core import ContentImportError
from taas.plugins import PluginLoader, PluginRegistries

IMPORTER_VERSION = 1
PLATFORM_MODS = frozenset({"minecraft", "neoforge", "forge", "fabricloader", "quilt_loader", "java"})
"""Mods the loader provides; their jars aren't in `mods/`, so they don't make an export stale."""
MAX_ISSUES_PER_KIND = 200
log = logging.getLogger("taas.content")

STAGES = (
    "mods",
    "lang",
    "tags",
    "recipes",
    "items",
    "loot",
    "models",
    "atlas",
    "icons",
    "progression",
    "finish",
)


@dataclass
class ImportRequest:
    client_path: Path
    content_dir: Path
    """`data/content/`: snapshots go to `<content_dir>/<snap_id>.sqlite` and `<content_dir>/<snap_id>/assets/`."""
    export_path: Path | None = None
    vanilla_jar: Path | None = None
    language: str = "en_us"
    minecraft_version: str | None = None
    builtin_plugins: str | None = "taas.builtin_plugins"
    plugin_paths: list[Path] = field(default_factory=list[Path])
    disabled_plugins: list[str] = field(default_factory=list[str])
    force: bool = False
    now_ms: int = 0
    """The service clock's time when the import was requested (the worker has no clock of its own)."""
    warnings: list[str] = field(default_factory=list[str])
    """Problems found before the import started (e.g. the vanilla jar could not be downloaded)."""


@dataclass
class ExtraContent:
    """What a plugin content reader (`register_content_reader`) contributes: `reader(vfs, issues) -> ExtraContent`."""

    recipes: dict[str, dict[str, Any]] = field(default_factory=dict[str, dict[str, Any]])
    items: list[ItemInfo] = field(default_factory=list[ItemInfo])
    nodes: list[ProgressionNode] = field(default_factory=list[ProgressionNode])


@dataclass
class ProgressionSourceContext:
    """Handed to a progression source (`register_progression_source`): `source(ctx) -> list[ProgressionNode]`."""

    client_path: Path
    language: str
    lang: dict[str, str]
    vfs: VirtualFS
    issues: list[str]


Progress = Callable[[ImportProgress], None]


# -- planning


def sources() -> list[ContentSource]:
    return [cls() for cls in sorted(CORE_SOURCES, key=lambda c: c.rank)]


def snapshot_id(req: ImportRequest, pack: PackInfo, loader: PluginLoader) -> str:
    """A hash over everything that changes the result: source files, export manifest, versions, plugins."""
    ctx = SourceContext(req.client_path, req.vanilla_jar, req.language)
    h = hashlib.sha1(usedforsecurity=False)
    parts: list[str] = [f"importer:{IMPORTER_VERSION}", f"mc:{pack.minecraft}", f"lang:{req.language}"]
    for src in sources():
        parts.extend(src.fingerprint(ctx))
    ex = read_export(req.export_path)
    if ex is not None:
        parts.append(f"export:{ex.fingerprint()}")
        for name in ("items", "blocks", "recipes", "tags", "progression"):
            for suffix in (".jsonl", ".json"):
                p = ex.path / f"{name}{suffix}"
                if p.is_file():
                    st = p.stat()
                    parts.append(f"export/{p.name}:{st.st_size}:{int(st.st_mtime)}")
    parts.extend(f"plugin:{m.id}:{m.version}" for m in loader.discover())
    parts.extend(f"disabled:{d}" for d in sorted(req.disabled_plugins))
    for p in parts:
        h.update(p.encode())
        h.update(b"\n")
    return f"snap_{h.hexdigest()[:16]}"


def store_path(content_dir: Path, snap_id: str) -> Path:
    return content_dir / f"{snap_id}.sqlite"


# -- the builder


class _Report:
    def __init__(self) -> None:
        self.entries: list[ReportEntry] = []
        self._per_kind: Counter[str] = Counter()

    def add(
        self, kind: str, message: str, *, level: ReportLevel = "warning", path: str | None = None, count: int = 1
    ) -> None:
        self._per_kind[kind] += 1
        if self._per_kind[kind] <= MAX_ISSUES_PER_KIND:
            self.entries.append(ReportEntry(level=level, kind=kind, message=message, path=path, count=count))
        elif self._per_kind[kind] == MAX_ISSUES_PER_KIND + 1:
            self.entries.append(
                ReportEntry(
                    level="info", kind=kind, message=f"more {kind} entries omitted (limit {MAX_ISSUES_PER_KIND})"
                )
            )

    def issues(self, kind: str, messages: Iterable[str]) -> None:
        for m in messages:
            self.add(kind, m)

    def take(self) -> list[ReportEntry]:
        out, self.entries = self.entries, []
        return out


class SnapshotBuilder:
    def __init__(self, req: ImportRequest, progress: Progress | None = None) -> None:
        self.req = req
        self._progress = progress or (lambda _p: None)
        self.pack = detect_pack(req.client_path, req.minecraft_version)
        self.loader = PluginLoader(
            builtin_package=req.builtin_plugins, paths=req.plugin_paths, disabled=req.disabled_plugins
        )
        self.snap_id = snapshot_id(req, self.pack, self.loader)
        self.path = store_path(req.content_dir, self.snap_id)
        self.report = _Report()
        self.vfs = VirtualFS()
        self.export: RuntimeExport | None = None
        self.registries = PluginRegistries()
        self._layers: list[Layer] = []
        self._resolver: ModelResolver | None = None
        self._blockstates: dict[str, BlockStates] | None = None
        self._model_issues: list[str] = []

    def emit(self, stage: str, done: int = 0, total: int = 0, message: str = "") -> None:
        self._progress(ImportProgress(snapshot_id=self.snap_id, stage=stage, done=done, total=total, message=message))

    # -- entry point
    def run(self) -> SnapshotInfo:
        existing = self._existing()
        if existing is not None:
            self.emit("finish", len(STAGES), len(STAGES), "unchanged; reusing the snapshot")
            return existing
        if self.req.force and self.path.exists():
            self.path.unlink()
        store = SnapshotStore(self.path)
        try:
            self._open_sources()
            done = store.stages_done()
            if "mods" in done:
                self._activate(store.mod_ids())
            for i, stage in enumerate(STAGES):
                if stage in done:
                    continue
                self.emit(stage, i, len(STAGES))
                getattr(self, f"_stage_{stage}")(store)
                with store.tx() as conn:
                    store.put_report(conn, self.report.take())
                    store.mark_stage(conn, stage, self.req.now_ms)
            info = store.info()
            assert info is not None
            self.emit("finish", len(STAGES), len(STAGES), "complete")
            return info
        finally:
            store.close()
            self._close_sources()

    def _existing(self) -> SnapshotInfo | None:
        if self.req.force or not self.path.is_file():
            return None
        store = SnapshotStore(self.path, readonly=True)
        try:
            info = store.info()
        finally:
            store.close()
        return info if info is not None and info.complete else None

    def _open_sources(self) -> None:
        ctx = SourceContext(self.req.client_path, self.req.vanilla_jar, self.req.language)
        for src in sources():
            for layer in src.layers(ctx):
                self.vfs.add(layer)
                self._layers.append(layer)
        for w in [*self.req.warnings, *ctx.warnings]:
            self.report.add("source", w)
        self.export = read_export(self.req.export_path)
        if self.export is not None:
            self.report.issues("export_unreadable", self.export.issues)

    def _close_sources(self) -> None:
        for layer in self._layers:
            close = getattr(layer.tree, "close", None)
            if callable(close):
                close()

    def _activate(self, mods: set[str]) -> None:
        self.registries = self.loader.activate(mods)
        for st in self.loader.statuses:
            if not st.active and st.reason and not st.reason.startswith("mods not in"):
                self.report.add("plugin", f"plugin {st.id}: {st.reason}")

    @property
    def adapters(self) -> dict[str, RecipeAdapter]:
        out: dict[str, RecipeAdapter] = {}
        for key, value in self.registries.recipe_adapters.items():
            if callable(value):
                out[key] = cast(RecipeAdapter, value)
            else:
                self.report.add("plugin", f"recipe adapter for {key} is not callable", level="error")
        return out

    def _extra(self) -> list[ExtraContent]:
        out: list[ExtraContent] = []
        for reg in self.registries.content_readers.registrations():
            issues: list[str] = []
            try:
                res = reg.value(self.vfs, issues)
            except Exception as e:  # a plugin bug must not abort the import
                self.report.add("plugin", f"content reader {reg.key} ({reg.plugin_id}) failed: {e}", level="error")
                continue
            self.report.issues("plugin", issues)
            if isinstance(res, ExtraContent):
                out.append(res)
        return out

    # -- stages
    def _stage_mods(self, store: SnapshotStore) -> None:
        mods: dict[str, ModInfo] = {}
        if any(la.kind == "vanilla" for la in self._layers):
            mods["minecraft"] = ModInfo(
                id="minecraft", name="Minecraft", version=self.pack.minecraft or "", jar="client.jar"
            )
        for layer in self._layers:
            if layer.kind != "mod":
                continue
            try:
                found = read_mods(layer.tree, layer.name)
            except ReadIssue as e:
                self.report.add("unparseable", str(e), path=layer.name)
                continue
            for m in found:
                mods.setdefault(m.id, m)
            if found:
                layer.mod_id = found[0].id
        if self.export is not None:
            jar = {k: v.version for k, v in mods.items()}
            ex = self.export.mods
            missing = sorted(set(jar) - set(ex) - PLATFORM_MODS)
            extra = sorted(set(ex) - set(jar) - PLATFORM_MODS)
            changed = sorted(k for k in set(jar) & set(ex) - PLATFORM_MODS if ex[k] and jar[k] and ex[k] != jar[k])
            if missing or extra or changed:
                parts = []
                if missing:
                    parts.append(f"not in export: {', '.join(missing[:20])}")
                if extra:
                    parts.append(f"only in export: {', '.join(extra[:20])}")
                if changed:
                    parts.append(f"version differs: {', '.join(changed[:20])}")
                self.report.add(
                    "stale_export", "the runtime export was made with a different mod list; " + "; ".join(parts)
                )
        else:
            self.report.add(
                "no_export",
                "no runtime export: recipes may differ from the running game (scripts and data packs loaded at "
                "runtime are not seen)",
            )
        with store.tx() as conn:
            store.clear(conn, "mods")
            store.put_mods(conn, mods.values())
        self._activate(set(mods))

    def _stage_lang(self, store: SnapshotStore) -> None:
        issues: list[str] = []
        lang = read_lang(self.vfs, self.req.language, issues)
        self.report.issues("unparseable", issues)
        with store.tx() as conn:
            store.clear(conn, "translations")
            store.put_translations(conn, lang)

    def _stage_tags(self, store: SnapshotStore) -> None:
        issues: list[str] = []
        tags = read_tags(self.vfs, issues)
        self.report.issues("tags", issues)
        if self.export is not None and self.export.tags:
            for registry, by_tag in self.export.tags.items():
                if not by_tag:
                    continue
                tags[_registry(registry)] = {rl(t): sorted({rl(m) for m in ms}) for t, ms in by_tag.items()}
        with store.tx() as conn:
            store.clear(conn, "tags", "tag_members")
            store.put_tags(conn, tags)

    def _stage_recipes(self, store: SnapshotStore) -> None:
        issues: list[str] = []
        mods = store.mod_ids()
        raw: list[tuple[str, dict[str, Any], str]] = []
        if self.export is not None and self.export.recipes:
            for rec in self.export.recipes:
                doc = as_dict(rec.get("json"))
                if "type" not in doc and isinstance(rec.get("type"), str):
                    doc = {**doc, "type": rec["type"]}
                if isinstance(rec.get("id"), str) and doc:
                    raw.append((rl(str(rec["id"])), doc, "export"))
        else:
            for r in read_recipes(self.vfs, mods, issues).values():
                raw.append((r.id, r.json, r.source))
            for extra in self._extra():
                raw.extend((rl(k), v, "datapack") for k, v in extra.recipes.items())
        self.report.issues("unparseable", issues)
        adapters = self.adapters
        item_tags = store.tags("item").get("item", {})
        unknown: Counter[str] = Counter()
        recipes: list[Recipe] = []
        for i, (rid, doc, source) in enumerate(raw):
            ctx = AdapterContext(source=source, tags=item_tags)  # pyright: ignore[reportArgumentType]
            res = normalize(rid, doc, adapters, ctx)
            if res.unknown_type:
                unknown[res.unknown_type] += 1
            if res.error:
                self.report.add("recipe_error", res.error)
            recipes.extend(res.recipes)
            if i % 2000 == 0:
                self.emit("recipes", i, len(raw))
        for t, n in unknown.most_common():
            self.report.add(
                "unknown_recipe_type",
                f"{t}: {n} recipe(s) read heuristically; an adapter plugin would make them exact",
                count=n,
            )
        with store.tx() as conn:
            store.clear(conn, "recipes", "recipe_inputs", "recipe_outputs")
            store.put_recipes(conn, recipes)

    def _blockstates_cached(self) -> dict[str, BlockStates]:
        if self._blockstates is None:
            issues: list[str] = []
            self._blockstates = read_blockstates(self.vfs, issues)
            self.report.issues("unparseable", issues)
        return self._blockstates

    def _stage_items(self, store: SnapshotStore) -> None:
        lang = store.translations()
        mods = store.mod_ids()
        blockstates = self._blockstates_cached()
        tags = store.tags()
        items: dict[str, ItemInfo]
        blocks: dict[str, BlockInfo]
        if self.export is not None and self.export.items:
            items, blocks = self._export_items(lang, blockstates)
        else:
            outputs = {o.item for r in store.recipes() for o in r.outputs}
            items, blocks = derive_items(self.vfs, lang, blockstates, outputs, mods)
            for extra in self._extra():
                for it in extra.items:
                    items.setdefault(it.id, it)
        item_tags = _reverse(tags.get("item", {}))
        block_tags = _reverse(tags.get("block", {}))
        for it in items.values():
            it.tags = sorted(set(it.tags) | set(item_tags.get(it.id, ())))
        for b in blocks.values():
            b.tags = sorted(set(b.tags) | set(block_tags.get(b.id, ())))
        rows: list[tuple[str, str, list[dict[str, Any]]]] = []
        for block_id, bs in blockstates.items():
            if block_id not in blocks:
                continue
            for key, refs in bs.variants.items():
                rows.append((block_id, key, [_ref_doc(r) for r in refs]))
            if bs.multipart:
                rows.append(
                    (
                        block_id,
                        "multipart",
                        [{"when": when, "apply": [_ref_doc(r) for r in refs]} for when, refs in bs.multipart],
                    )
                )
        with store.tx() as conn:
            store.clear(conn, "items", "blocks", "block_states")
            store.put_items(conn, items.values())
            store.put_blocks(conn, blocks.values())
            store.put_block_states(conn, rows)

    def _export_items(
        self, lang: dict[str, str], blockstates: dict[str, BlockStates]
    ) -> tuple[dict[str, ItemInfo], dict[str, BlockInfo]]:
        assert self.export is not None
        items: dict[str, ItemInfo] = {}
        for rec in self.export.items:
            if not isinstance(rec.get("id"), str):
                continue
            iid = rl(str(rec["id"]))
            items[iid] = ItemInfo(
                id=iid,
                name=display_name(lang, "item", iid),
                mod=namespace(iid),
                max_stack=int(rec.get("max_stack", 64) or 64),
                tags=[rl(str(t)) for t in as_list(rec.get("tags"))],
                model=f"{namespace(iid)}:item/{iid.split(':', 1)[1]}",
            )
        blocks: dict[str, BlockInfo] = {}
        for rec in self.export.blocks:
            if not isinstance(rec.get("id"), str):
                continue
            bid = rl(str(rec["id"]))
            states = {str(k): [str(v) for v in as_list(vs)] for k, vs in as_dict(rec.get("states")).items()}
            if not states and bid in blockstates:
                states = blockstates[bid].properties
            item = rec.get("item")
            item_id = rl(str(item)) if isinstance(item, str) and item not in ("minecraft:air", "air") else None
            blocks[bid] = BlockInfo(
                id=bid,
                name=display_name(lang, "block", bid),
                mod=namespace(bid),
                item=item_id,
                states=states,
                default_state={str(k): str(v) for k, v in as_dict(rec.get("default_state")).items()}
                or {k: v[0] for k, v in states.items() if v},
                tags=[rl(str(t)) for t in as_list(rec.get("tags"))],
            )
            if item_id and item_id in items:
                items[item_id].block = bid
        return items, blocks

    def _stage_loot(self, store: SnapshotStore) -> None:
        issues: list[str] = []
        drops = read_loot(self.vfs, issues, store.tags("item").get("item", {}))
        self.report.issues("unparseable", issues)
        with store.tx() as conn:
            store.clear(conn, "loot_drops")
            store.put_loot(conn, drops)

    def _resolver_cached(self) -> ModelResolver:
        if self._resolver is None:
            self._resolver = ModelResolver(self.vfs, self._model_issues)
        return self._resolver

    def _stage_models(self, store: SnapshotStore) -> None:
        resolver = self._resolver_cached()
        rows: list[tuple[str, str, dict[str, Any]]] = []
        blockstates = self._blockstates_cached()
        missing: Counter[str] = Counter()
        for block_id, bs in blockstates.items():
            for key, refs in bs.variants.items():
                if refs:
                    m = resolver.resolve(refs[0].model)
                    if m.missing:
                        missing[m.id] += 1
                    rows.append((block_id, key, describe(m, refs[0])))
            if bs.multipart:
                parts: list[dict[str, Any]] = []
                for when, refs in bs.multipart:
                    if refs:
                        m = resolver.resolve(refs[0].model)
                        if m.missing:
                            missing[m.id] += 1
                        parts.append({"when": when, "descriptor": describe(m, refs[0])})
                rows.append((block_id, "multipart", {"kind": "multipart", "parts": parts}))
        for model_id, n in missing.most_common():
            self.report.add("missing_model", f"model {model_id} is missing ({n} block state(s))", count=n)
        self.report.issues("models", self._model_issues)
        self._model_issues.clear()
        with store.tx() as conn:
            store.clear(conn, "models_resolved")
            store.put_descriptors(conn, rows)

    def _used_textures(self, store: SnapshotStore) -> set[str]:
        resolver = self._resolver_cached()
        used: set[str] = set()
        for bs in self._blockstates_cached().values():
            refs = [r for rs in bs.variants.values() for r in rs[:1]] + [r for _, rs in bs.multipart for r in rs[:1]]
            for ref in refs:
                used.update(resolver.resolve(ref.model).textures.values())
        for it in store.items():
            used.update(self._item_model(it).textures.values())
        return {t for t in used if not t.startswith("#")}

    def _item_model(self, item: ItemInfo) -> ResolvedModel:
        model_id = item.model or f"{namespace(item.id)}:item/{item.id.split(':', 1)[1]}"
        return self._resolver_cached().resolve(model_id)

    def _stage_atlas(self, store: SnapshotStore) -> None:
        used = sorted(self._used_textures(store))
        loaded: list[tuple[str, Any, int]] = []
        missing: list[str] = []
        for i, tex_id in enumerate(used):
            tex = load_texture(self.vfs, tex_id)
            if tex is None:
                missing.append(tex_id)
                continue
            loaded.append((tex.id, tex.image, tex.frames))
            if i % 2000 == 0:
                self.emit("atlas", i, len(used))
        for t in missing:
            self.report.add("missing_texture", f"texture {t} is missing", path=t)
        atlas = pack(loaded)
        out = store.assets_dir / "atlas"
        out.mkdir(parents=True, exist_ok=True)
        for old in out.glob("page_*.png"):
            old.unlink()
        for n, img in enumerate(atlas.trimmed()):
            img.save(out / f"page_{n}.png")
        (out / "atlas.json").write_text(
            json.dumps({"pages": len(atlas.pages), "size": atlas.size, "textures": atlas.mapping()}), encoding="utf-8"
        )
        with store.tx() as conn:
            store.clear(conn, "textures")
            store.put_textures(conn, [(t, *e) for t, e in atlas.entries.items()])
        self._model_issues.clear()

    def _stage_icons(self, store: SnapshotStore) -> None:
        items = store.items()
        hints = dict(self.registries.icon_hints.items())
        icons_dir = store.assets_dir / "icons"
        done = store.icon_items()
        written: list[tuple[str, str, str]] = []
        for i, it in enumerate(items):
            if i % 1000 == 0:
                self.emit("icons", i, len(items))
            ns, path = it.id.split(":", 1)
            rel = f"icons/{ns}/{path}.png"
            if it.id in done and (store.assets_dir / rel).is_file():
                continue
            try:
                kind = self._render_icon(store, it, hints.get(it.id), icons_dir / ns / f"{path}.png")
            except (OSError, ValueError) as e:
                self.report.add("icon", f"icon for {it.id} failed: {e}")
                continue
            if kind is not None:
                written.append((it.id, rel, kind))
            if len(written) >= 500:
                self._flush_icons(store, written)
        self._flush_icons(store, written)

    @staticmethod
    def _flush_icons(store: SnapshotStore, rows: list[tuple[str, str, str]]) -> None:
        with store.tx() as conn:
            for item, rel, kind in rows:
                store.put_icon(conn, item, rel, kind)
        rows.clear()

    def _render_icon(self, store: SnapshotStore, item: ItemInfo, hint: Any, target: Path) -> str | None:
        hint_d = as_dict(hint)
        if isinstance(hint_d.get("texture"), str):
            tex = load_texture(self.vfs, str(hint_d["texture"]))
            if tex is None:
                return None
            img = flat_icon([tex.image])
            return self._save(img, target, "hint")
        model = self._item_model(item)
        if model.builtin == "generated" or ("layer0" in model.textures and not model.elements):
            layers: list[Any] = []
            n = 0
            while f"layer{n}" in model.textures:
                tex = load_texture(self.vfs, model.textures[f"layer{n}"])
                if tex is not None:
                    img = tex.image
                    tint_hint = hint_d.get("tint")
                    if n == 0 and isinstance(tint_hint, list) and len(tint_hint) == 3:  # pyright: ignore[reportUnknownArgumentType]
                        img = tint(img, (int(tint_hint[0]), int(tint_hint[1]), int(tint_hint[2])))  # pyright: ignore[reportUnknownArgumentType]
                    layers.append(img)
                n += 1
            if not layers:
                return None
            return self._save(flat_icon(layers), target, "flat")
        desc = describe(model) if model.elements else None
        if (desc is None or desc.get("kind") != "cube") and item.block:
            default = store.descriptors(item.block)
            desc = next(iter(default.values()), None) if default else None
        faces = cube_faces(desc) if desc else None
        if desc is None or faces is None:
            return None
        imgs: list[Any] = []
        for face, tex_id in zip(("up", "south", "east"), faces, strict=True):
            tex = load_texture(self.vfs, tex_id)
            if tex is None:
                return None
            img = tex.image
            if face_tinted(desc, face):
                img = tint(img, FOLIAGE_TINT if "leaves" in item.id else GRASS_TINT)
            imgs.append(img)
        return self._save(iso_icon(imgs[0], imgs[1], imgs[2]), target, "iso")

    @staticmethod
    def _save(img: Any, target: Path, kind: str) -> str:
        target.parent.mkdir(parents=True, exist_ok=True)
        img.save(target)
        return kind

    def _stage_progression(self, store: SnapshotStore) -> None:
        issues: list[str] = []
        lang = store.translations()
        nodes: dict[str, ProgressionNode] = {n.id: n for n in read_advancements(self.vfs, lang, issues)}
        self.report.issues("progression", issues)
        ctx = ProgressionSourceContext(self.req.client_path, self.req.language, lang, self.vfs, [])
        for reg in self.registries.progression_sources.registrations():
            try:
                found = reg.value(ctx)
            except Exception as e:  # a plugin bug must not abort the import
                self.report.add("plugin", f"progression source {reg.key} ({reg.plugin_id}) failed: {e}", level="error")
                continue
            for n in as_list(found):
                if isinstance(n, ProgressionNode):
                    nodes[n.id] = n
        self.report.issues("progression", ctx.issues)
        for extra in self._extra():
            nodes.update({n.id: n for n in extra.nodes})
        if self.export is not None:
            for rec in self.export.progression:
                try:
                    n = ProgressionNode.model_validate({"source": "export", **rec})
                except ValueError as e:
                    self.report.add("export_unreadable", f"progression record: {e}")
                    continue
                nodes[n.id] = n
        with store.tx() as conn:
            store.clear(conn, "progression_nodes", "progression_edges")
            store.put_nodes(conn, nodes.values())

    def _stage_finish(self, store: SnapshotStore) -> None:
        info = SnapshotInfo(
            id=self.snap_id,
            minecraft=self.pack.minecraft,
            loader=self.pack.loader,
            loader_version=self.pack.loader_version,
            pack_name=self.pack.name,
            pack_version=self.pack.version,
            created_at=self.req.now_ms,
            complete=True,
            has_export=self.export is not None,
            stats=store.counts(),
        )
        with store.tx() as conn:
            store.set_meta(conn, "info", info.model_dump(mode="json"))
            store.set_meta(conn, "schema_version", 1)


def _registry(name: str) -> str:
    return {"blocks": "block", "items": "item", "fluids": "fluid", "entity_types": "entity_type"}.get(name, name).split(
        ":"
    )[-1]


def _reverse(tags: dict[str, list[str]]) -> dict[str, list[str]]:
    out: dict[str, list[str]] = {}
    for tag, members in tags.items():
        for m in members:
            out.setdefault(m, []).append(tag)
    return out


def _ref_doc(r: ModelRef) -> dict[str, Any]:
    return {"model": r.model, "x": r.x, "y": r.y, "uvlock": r.uvlock}


def build_snapshot(req: ImportRequest, progress: Progress | None = None) -> SnapshotInfo:
    """Runs the import in this process. Raises `ContentImportError`."""
    if not req.client_path.is_dir():
        raise ContentImportError(f"client folder not found: {req.client_path}")
    return SnapshotBuilder(req, progress).run()


def child_main(req: ImportRequest, conn: Connection) -> None:
    """Worker-process entry point: progress, then `{"result": info}` or `{"error": message}` over the pipe."""
    logging.basicConfig(level=logging.INFO)
    try:
        info = build_snapshot(req, lambda p: conn.send({"progress": p.model_dump(mode="json")}))
        conn.send({"result": info.model_dump(mode="json")})
    except ContentImportError as e:
        conn.send({"error": e.message})
    except Exception as e:  # report anything to the parent instead of dying silently
        log.exception("content import failed")
        conn.send({"error": f"{type(e).__name__}: {e}"})
    finally:
        conn.close()
