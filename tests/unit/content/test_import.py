"""The snapshot builder against the synthetic pack: expected contents, re-import no-op, export override, unknown
recipe types, icons and atlas, resumability and plugin contributions."""

from __future__ import annotations

import json
import shutil
from pathlib import Path
from typing import Any

import pytest
from PIL import Image

from taas.content import (
    STAGES,
    ImportProgress,
    ImportRequest,
    SnapshotBuilder,
    SnapshotInfo,
    SnapshotStore,
    build_snapshot,
)
from taas.core import ContentImportError
from tests.support.contentpack import build_client, write_tree


def request(root: Path, **kw: Any) -> ImportRequest:
    client = root / "client"
    base: dict[str, Any] = {
        "client_path": client,
        "content_dir": root / "content",
        "export_path": client / "taas-export",
        "vanilla_jar": root / "vanilla" / "client.jar",
        "plugin_paths": [root / "plugins"],
        "now_ms": 1234,
    }
    base.update(kw)
    return ImportRequest(**base)


def open_store(root: Path, info: SnapshotInfo) -> SnapshotStore:
    return SnapshotStore(root / "content" / f"{info.id}.sqlite", readonly=True)


def kinds(store: SnapshotStore) -> dict[str, list[Any]]:
    out: dict[str, list[Any]] = {}
    for e in store.report():
        out.setdefault(e.kind, []).append(e)
    return out


@pytest.fixture
def pack(tmp_path: Path) -> Path:
    build_client(tmp_path)
    return tmp_path


def test_import_produces_the_expected_snapshot(pack: Path) -> None:
    events: list[ImportProgress] = []
    info = build_snapshot(request(pack), events.append)
    assert info.complete and info.id.startswith("snap_") and info.created_at == 1234
    assert (info.minecraft, info.loader, info.pack_name, info.has_export) == ("1.21.1", "neoforge", "Test Pack", False)
    assert list(dict.fromkeys(e.stage for e in events)) == list(STAGES)
    st = open_store(pack, info)
    try:
        assert {m.id for m in st.mods()} == {"minecraft", "fakemod", "innerlib", "ftbquests"}
        # recipes: data pack override wins, conditions drop one, the resource pack's data is ignored, nested jar read
        assert st.recipe("minecraft:stick").outputs[0].count == 8  # pyright: ignore[reportOptionalMemberAccess]
        assert st.recipe("fakemod:needs_missing_mod") is None
        assert st.recipe("minecraft:sneaky") is None
        assert st.recipe("innerlib:gear") is not None
        grind = st.recipe("fakemod:grind_iron")
        assert grind is not None and grind.confidence == "heuristic" and grind.duration_ticks == 100
        assert [o.item for o in grind.outputs] == ["fakemod:iron_dust", "minecraft:cobblestone"]
        assert {r.id for r in st.recipes_for("minecraft:torch")} == {"minecraft:torch"}
        assert {r.id for r in st.uses_of("minecraft:coal")} == {"minecraft:torch", "fakemod:grind_coal"}  # via #coals
        assert st.recipe_types()["fakemod:grinding"] == 2
        # tags: merge across jars, replace from the data pack
        assert st.tag_members("item", "minecraft:coals") == [
            "fakemod:coal_dust",
            "minecraft:charcoal",
            "minecraft:coal",
        ]
        assert st.tag_members("item", "minecraft:stone_tool_materials") == ["minecraft:stone"]
        assert st.tags_of("block", "minecraft:iron_ore") == ["minecraft:mineable/pickaxe", "minecraft:ores"]
        # items and blocks
        stone = st.item("minecraft:stone")
        assert stone is not None and stone.name == "Stone" and stone.block == "minecraft:stone"
        assert st.item("minecraft:generated") is None
        assert "minecraft:coals" in st.item("minecraft:coal").tags  # pyright: ignore[reportOptionalMemberAccess]
        assert st.block("minecraft:grass_block").states == {"snowy": ["false", "true"]}  # pyright: ignore[reportOptionalMemberAccess]
        assert set(st.block_states("minecraft:grass_block")) == {"snowy=false", "snowy=true"}
        # loot
        assert {(d.item, d.silk_touch) for d in st.drops_of("minecraft:stone")} == {
            ("minecraft:stone", True),
            ("minecraft:cobblestone", False),
        }
        assert st.dropped_by("minecraft:raw_iron")[0].fortune
        # render descriptors
        assert st.descriptors("minecraft:stone")[""]["kind"] == "cube"
        assert st.descriptors("minecraft:poppy")[""]["kind"] == "cross"
        # progression: advancements, and FTB Quests through the built-in plugin (its mod is installed)
        ids = {n.id for n in st.nodes()}
        assert "advancement:minecraft:story/mine_stone" in ids and "ftbquests:0000000000000BBB" in ids
        assert st.node("advancement:minecraft:story/recipes/misc/stick") is None
        # the report
        rep = kinds(st)
        assert rep["no_export"][0].level == "warning"
        assert (
            rep["unknown_recipe_type"][0].message.startswith("fakemod:grinding")
            and rep["unknown_recipe_type"][0].count == 2
        )
        assert any("broken.json" in e.message for e in rep["unparseable"])
        assert any("iron_ingot" in e.message for e in rep["missing_texture"])
        assert info.stats["recipes"] == 10
    finally:
        st.close()


def test_reimport_is_a_noop_and_changes_make_a_new_snapshot(pack: Path) -> None:
    first = build_snapshot(request(pack))
    db = pack / "content" / f"{first.id}.sqlite"
    before = db.stat().st_mtime_ns
    events: list[ImportProgress] = []
    again = build_snapshot(request(pack, now_ms=9999), events.append)
    assert again == first and db.stat().st_mtime_ns == before
    assert [e.message for e in events] == ["unchanged; reusing the snapshot"]
    write_tree(
        pack / "client" / "datapacks" / "overrides",
        {"data/minecraft/recipe/extra.json": {"type": "minecraft:smelting", "ingredient": "a:b", "result": "a:c"}},
    )
    changed = build_snapshot(request(pack))
    assert changed.id != first.id
    forced = build_snapshot(request(pack, force=True))
    assert forced.id == changed.id


def test_runtime_export_overrides_jar_content(tmp_path: Path) -> None:
    build_client(tmp_path, export=True)
    info = build_snapshot(request(tmp_path))
    assert info.has_export
    st = open_store(tmp_path, info)
    try:
        stick = st.recipe("minecraft:stick")
        assert stick is not None and stick.outputs[0].count == 2 and stick.source == "export"
        assert st.recipe("minecraft:oak_planks_shapeless") is None  # removed "by a script"
        assert st.recipe("kubejs:torch_from_scripts") is not None
        assert st.tag_members("item", "minecraft:coals") == ["minecraft:coal"]
        assert st.item("minecraft:ender_pearl").max_stack == 16  # pyright: ignore[reportOptionalMemberAccess]
        assert st.item("minecraft:raw_iron") is None  # the export's item list is authoritative
        assert st.block("minecraft:grass_block").default_state == {"snowy": "false"}  # pyright: ignore[reportOptionalMemberAccess]
        assert "no_export" not in kinds(st) and "stale_export" not in kinds(st)
    finally:
        st.close()
    manifest = tmp_path / "client" / "taas-export" / "manifest.json"
    doc = json.loads(manifest.read_text())
    doc["mods"] = [m for m in doc["mods"] if m["id"] != "fakemod"] + [{"id": "othermod", "version": "1"}]
    manifest.write_text(json.dumps(doc))
    stale = build_snapshot(request(tmp_path))
    st = open_store(tmp_path, stale)
    try:
        msg = kinds(st)["stale_export"][0].message
        assert "not in export: fakemod" in msg and "only in export: othermod" in msg
    finally:
        st.close()


def test_icons_and_atlas(pack: Path) -> None:
    info = build_snapshot(request(pack))
    st = open_store(pack, info)
    try:
        assets = st.assets_dir
        atlas = json.loads((assets / "atlas" / "atlas.json").read_text())
        assert atlas["pages"] == 1
        stone = atlas["textures"]["minecraft:block/stone"]
        page = Image.open(assets / "atlas" / f"page_{stone['page']}.png").convert("RGBA")
        assert page.getpixel((stone["x"] + 3, stone["y"] + 3)) == (10, 200, 10, 255)  # the resource pack wins
        torch = atlas["textures"]["minecraft:item/torch"]
        assert (torch["w"], torch["h"], torch["frames"]) == (16, 16, 2)
        assert st.texture("minecraft:block/stone") == stone
        assert st.icon("minecraft:stick") == ("icons/minecraft/stick.png", "flat")
        assert st.icon("minecraft:stone") == ("icons/minecraft/stone.png", "iso")
        assert st.icon("minecraft:iron_ingot") is None  # its texture is missing
        assert st.icon("minecraft:poppy") == ("icons/minecraft/poppy.png", "flat")
        iso = Image.open(assets / "icons/minecraft/stone.png").convert("RGBA")
        assert iso.size == (32, 32)
        top = iso.getpixel((16, 6))
        left = iso.getpixel((6, 20))
        right = iso.getpixel((26, 20))
        assert top[3] == left[3] == right[3] == 255
        assert top[1] > left[1] > right[1]  # shaded faces
        assert iso.getpixel((0, 0))[3] == 0
    finally:
        st.close()


def test_interrupted_import_resumes(pack: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    def boom(self: SnapshotBuilder, store: SnapshotStore) -> None:
        raise RuntimeError("power cut")

    monkeypatch.setattr(SnapshotBuilder, "_stage_icons", boom)
    with pytest.raises(RuntimeError):
        build_snapshot(request(pack))
    monkeypatch.undo()
    events: list[ImportProgress] = []
    info = build_snapshot(request(pack), events.append)
    stages = {e.stage for e in events}
    assert "recipes" not in stages and "icons" in stages and info.complete
    st = open_store(pack, info)
    try:
        assert len(kinds(st)["no_export"]) == 1  # report entries are not duplicated by the resumed run
        assert st.recipe("minecraft:torch") is not None
    finally:
        st.close()


PLUGIN = """
from taas.content import ExtraContent, ItemInfo, Recipe, parse_ingredient, parse_output


def grinding(rid, doc, ctx):
    return Recipe(
        id=rid,
        type="fakemod:grinding",
        inputs=[parse_ingredient(doc["input"])],
        outputs=[parse_output(o) for o in doc["output"]],
        duration_ticks=doc.get("processingTime", 200),
        process_type="fakemod:grinder",
    )


def extra(vfs, issues):
    issues.append("extra reader ran")
    return ExtraContent(items=[ItemInfo(id="fakemod:secret", name="Secret")])


def broken(vfs, issues):
    raise ValueError("plugin bug")


broken.id = "broken_reader"


def register(ctx):
    ctx.register_recipe_adapter("fakemod:grinding", grinding)
    ctx.register_content_reader(extra)
    ctx.register_content_reader(broken)
    ctx.register_icon_hint("fakemod:coal_dust", {"texture": "minecraft:item/coal", "tint": [255, 0, 0]})
"""


def test_plugin_adapters_readers_and_hints(pack: Path) -> None:
    plugin = pack / "plugins" / "fakemod_support"
    write_tree(
        plugin,
        {
            "plugin.toml": (
                'id = "fakemod_support"\nname = "Fake"\nversion = "1"\napi = 1\nrequires_mods = ["fakemod"]\n'
            ),
            "__init__.py": PLUGIN,
        },
    )
    info = build_snapshot(request(pack))
    st = open_store(pack, info)
    try:
        grind = st.recipe("fakemod:grind_iron")
        assert grind is not None and grind.confidence == "exact" and grind.process_type == "fakemod:grinder"
        rep = kinds(st)
        assert "unknown_recipe_type" not in rep
        assert any("plugin bug" in e.message for e in rep["plugin"])
        assert st.item("fakemod:secret") is not None
        assert st.icon("fakemod:coal_dust") == ("icons/fakemod/coal_dust.png", "hint")
    finally:
        st.close()
    # without fakemod the plugin stays inactive (and the snapshot id differs since the client changed)
    (pack / "client" / "mods" / "fakemod-1.2.3.jar").unlink()
    info2 = build_snapshot(request(pack))
    st = open_store(pack, info2)
    try:
        assert st.recipe("fakemod:grind_iron") is None and st.item("fakemod:secret") is None
    finally:
        st.close()


def test_missing_client_folder(tmp_path: Path) -> None:
    with pytest.raises(ContentImportError):
        build_snapshot(request(tmp_path))


def test_without_vanilla_jar_still_imports(pack: Path) -> None:
    shutil.rmtree(pack / "vanilla")
    info = build_snapshot(request(pack, warnings=["could not download the jar"]))
    st = open_store(pack, info)
    try:
        assert "minecraft" not in st.mod_ids()
        assert any("could not download" in e.message for e in kinds(st)["source"])
    finally:
        st.close()
