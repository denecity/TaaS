"""Reader unit tests: VirtualFS precedence, sources, mods, lang, tags, recipes, loot, blockstates, models, textures,
items, advancements, the export reader and SNBT."""

from __future__ import annotations

import io
import json
from pathlib import Path
from typing import Any

import pytest
from PIL import Image

from taas.content import DirTree, Layer, VirtualFS, ZipTree, detect_pack, snbt_loads
from taas.content.readers.advancements import read_advancements
from taas.content.readers.blockstates import parse_blockstates, read_blockstates
from taas.content.readers.common import ReadIssue, load_json
from taas.content.readers.export import read_export
from taas.content.readers.items import derive_items
from taas.content.readers.lang import display_name, read_lang, text_component
from taas.content.readers.loot import parse_block_loot
from taas.content.readers.models import ModelResolver
from taas.content.readers.mods import read_mods
from taas.content.readers.recipes import condition_ok, read_recipes
from taas.content.readers.tags import read_tags, resolve_tags
from taas.content.readers.textures import all_textures, load_texture
from taas.content.snbt import SNBTError
from taas.content.sources import ModJarsSource, ResourcePacksSource, SourceContext, enabled_resource_packs
from tests.support.contentpack import FAKEMOD_JAR, VANILLA, build_client, png, write_tree, zip_bytes


class MemTree:
    def __init__(self, files: dict[str, Any]) -> None:
        self.files = {
            k: (json.dumps(v).encode() if isinstance(v, (dict, list)) else v.encode() if isinstance(v, str) else v)
            for k, v in files.items()
        }

    def names(self) -> list[str]:
        return sorted(self.files)

    def read(self, path: str) -> bytes:
        return self.files[path]


def vfs_of(*layers: dict[str, Any], scopes: tuple[str, ...] = ()) -> VirtualFS:
    vfs = VirtualFS()
    for i, files in enumerate(layers):
        scope: Any = scopes[i] if i < len(scopes) else "all"
        vfs.add(Layer(f"l{i}", "mod", MemTree(files), scope))
    return vfs


def test_vfs_precedence_scope_and_versions() -> None:
    vfs = vfs_of(
        {"data/a/x.json": "low", "assets/a/y.json": "low"},
        {"data/a/x.json": "high", "assets/a/y.json": "data-only layer"},
        scopes=("all", "data"),
    )
    assert vfs.read_text("data/a/x.json") == "high"
    assert vfs.read_text("assets/a/y.json") == "low"  # the data-only layer can't shadow assets
    assert [la.name for la, _ in vfs.versions("data/a/x.json")] == ["l0", "l1"]
    assert list(vfs.glob_data("x", ".json")) == []
    v2 = vfs_of({"data/ns/recipe/a/b.json": "{}", "data/ns/recipes/c.json": "{}"})
    assert list(v2.glob_data("recipe")) == [("ns", "a/b", "data/ns/recipe/a/b.json")]


def test_zip_dir_and_nested_jars(tmp_path: Path) -> None:
    tree = ZipTree(FAKEMOD_JAR, "fakemod.jar")
    nested = tree.nested_jars()
    assert [n for n, _ in nested] == ["META-INF/jarjar/innerlib-0.5.jar"]
    build_client(tmp_path)
    layers = ModJarsSource().layers(SourceContext(tmp_path / "client"))
    assert [la.name for la in layers] == [
        "fakemod-1.2.3.jar!innerlib-0.5.jar",
        "fakemod-1.2.3.jar",
        "ftbquests-2101.1.0.jar",
    ]
    write_tree(tmp_path / "d", {"a/b.txt": "x"})
    assert DirTree(tmp_path / "d", "d").names() == ["a/b.txt"]


def test_resource_packs_from_options(tmp_path: Path) -> None:
    build_client(tmp_path)
    client = tmp_path / "client"
    assert enabled_resource_packs(client / "options.txt") == ["green.zip"]
    layers = ResourcePacksSource().layers(SourceContext(client))
    assert len(layers) == 1 and layers[0].scope == "assets"


def test_detect_pack(tmp_path: Path) -> None:
    build_client(tmp_path)
    info = detect_pack(tmp_path / "client")
    assert (info.minecraft, info.loader, info.loader_version, info.name) == (
        "1.21.1",
        "neoforge",
        "21.1.249",
        "Test Pack",
    )
    assert detect_pack(tmp_path / "client", "1.20.1").minecraft == "1.20.1"
    # from the loader metadata in mods/ when nothing else says
    bare = tmp_path / "bare"
    (bare / "mods").mkdir(parents=True)
    (bare / "mods" / "fakemod.jar").write_bytes(FAKEMOD_JAR)
    assert detect_pack(bare).minecraft == "1.21.1"


def test_read_mods_toml_and_fabric() -> None:
    mods = read_mods(ZipTree(FAKEMOD_JAR, "fakemod-1.2.3.jar"), "fakemod-1.2.3.jar")
    assert [(m.id, m.name, m.version, m.loader) for m in mods] == [("fakemod", "Fake Mod", "1.2.3", "neoforge")]
    inner = ZipTree(ZipTree(FAKEMOD_JAR, "f").nested_jars()[0][1], "innerlib-0.5.jar")
    assert read_mods(inner, "innerlib-0.5.jar")[0].version == "0.5"
    fabric = MemTree({"fabric.mod.json": {"id": "fab", "name": "Fab", "version": "2.0", "authors": ["a", "b"]}})
    m = read_mods(fabric, "fab.jar")[0]
    assert (m.id, m.loader, m.authors) == ("fab", "fabric", "a, b")
    with pytest.raises(ReadIssue):
        read_mods(MemTree({"META-INF/neoforge.mods.toml": "[[mods]\nbroken"}), "bad.jar")


def test_lang_and_text_components() -> None:
    vfs = vfs_of(
        {
            "assets/a/lang/en_us.json": {"item.a.x": "X", "block.a.y": "Y"},
            "assets/a/lang/de_de.json": {"item.a.x": "Iks"},
        }
    )
    assert read_lang(vfs)["item.a.x"] == "X"
    lang = read_lang(vfs, "de_de")
    assert lang["item.a.x"] == "Iks" and lang["block.a.y"] == "Y"
    assert display_name(lang, "item", "a:y") == "Y"
    assert display_name(lang, "item", "a:some_thing") == "Some Thing"
    assert text_component([{"translate": "item.a.x"}, {"text": "!", "extra": ["?"]}], lang) == "Iks!?"


def test_load_json_is_tolerant() -> None:
    assert load_json(b'// comment\n{"a": [1, 2,],}', "x") == {"a": [1, 2]}
    with pytest.raises(ReadIssue):
        load_json(b"{nope", "x.json")


def test_tags_merge_replace_nested_and_cycles() -> None:
    vfs = vfs_of(
        {
            "data/m/tags/item/a.json": {"values": ["m:x", "#m:b"]},
            "data/m/tags/item/b.json": {"values": ["m:y", {"id": "m:opt", "required": False}]},
            "data/m/tags/item/c.json": {"values": ["m:z"]},
            "data/m/tags/block/loop1.json": {"values": ["#m:loop2"]},
            "data/m/tags/block/loop2.json": {"values": ["#m:loop1", "m:stone"]},
        },
        {
            "data/m/tags/item/a.json": {"values": ["m:w"]},  # merges
            "data/m/tags/item/c.json": {"replace": True, "values": ["m:q"]},
        },
    )
    issues: list[str] = []
    tags = read_tags(vfs, issues, known={"item": {"m:x", "m:y", "m:z", "m:q", "m:w"}})
    assert tags["item"]["m:a"] == ["m:w", "m:x", "m:y"]  # optional m:opt dropped, it doesn't exist
    assert tags["item"]["m:c"] == ["m:q"]
    assert any("cycle" in i for i in issues)
    assert "m:stone" in tags["block"]["m:loop2"]
    missing: list[str] = []
    resolve_tags({"item": {"m:t": [("#m:nope", True)]}}, missing)
    assert missing and "missing tag" in missing[0]


def test_recipe_conditions_and_folders() -> None:
    assert condition_ok({"type": "neoforge:mod_loaded", "modid": "a"}, {"a"})
    assert not condition_ok({"type": "neoforge:not", "value": {"type": "neoforge:mod_loaded", "modid": "a"}}, {"a"})
    assert condition_ok({"type": "neoforge:or", "values": [{"type": "neoforge:false"}, {"type": "x:unknown"}]}, set())
    vfs = vfs_of(
        {
            "data/m/recipes/old.json": {"type": "minecraft:smelting"},
            "data/m/recipe/old.json": {"type": "minecraft:blasting"},
            "data/m/recipe/off.json": {
                "type": "a",
                "fabric:load_conditions": [{"condition": "fabric:all_mods_loaded", "values": ["zz"]}],
            },
            "data/m/recipe/notype.json": {"x": 1},
        }
    )
    raw = read_recipes(vfs, {"m"}, [])
    assert set(raw) == {"m:old"} and raw["m:old"].json["type"] == "minecraft:blasting"


def test_loot_conditions() -> None:
    drops = parse_block_loot(
        "minecraft:stone", json.loads(json.dumps(VANILLA["data/minecraft/loot_table/blocks/stone.json"]))
    )
    assert [(d.item, d.silk_touch) for d in drops] == [("minecraft:stone", True), ("minecraft:cobblestone", False)]
    ore = parse_block_loot(
        "minecraft:iron_ore", json.loads(json.dumps(VANILLA["data/minecraft/loot_table/blocks/iron_ore.json"]))
    )
    assert ore[0].item == "minecraft:raw_iron" and ore[0].fortune
    chance = parse_block_loot(
        "m:leaves",
        {
            "pools": [
                {
                    "rolls": 1,
                    "entries": [
                        {
                            "type": "minecraft:item",
                            "name": "m:sapling",
                            "conditions": [{"condition": "minecraft:random_chance", "chance": 0.05}],
                        }
                    ],
                }
            ]
        },
    )
    assert chance[0].chance == pytest.approx(0.05)


def test_blockstates_variants_and_multipart() -> None:
    bs = parse_blockstates(
        "m:log",
        {"variants": {"axis=y": {"model": "m:block/log"}, "axis=x": {"model": "m:block/log_h", "x": 90, "y": 90}}},
    )
    assert bs.properties == {"axis": ["x", "y"]}
    assert bs.model_for({"axis": "x"})[0].x == 90
    fence = parse_blockstates(
        "m:fence",
        {
            "multipart": [
                {"apply": {"model": "m:block/post"}},
                {"when": {"north": "true"}, "apply": {"model": "m:block/side", "uvlock": True}},
                {"when": {"OR": [{"east": "true"}, {"west": "true|low"}]}, "apply": {"model": "m:block/side2"}},
            ]
        },
    )
    assert fence.properties["west"] == ["low", "true"]
    assert [r.model for r in fence.model_for({"north": "true", "west": "low"})] == [
        "m:block/post",
        "m:block/side",
        "m:block/side2",
    ]
    assert set(read_blockstates(vfs_of(VANILLA), [])) >= {"minecraft:stone", "minecraft:grass_block"}


def test_model_resolution() -> None:
    vfs = vfs_of(
        VANILLA,
        {
            "assets/m/models/block/loop.json": {"parent": "m:block/loop2"},
            "assets/m/models/block/loop2.json": {"parent": "m:block/loop"},
        },
    )
    issues: list[str] = []
    r = ModelResolver(vfs, issues)
    stone = r.resolve("minecraft:block/stone")
    assert stone.parents == ["minecraft:block/cube_all", "minecraft:block/cube", "minecraft:block/block"]
    assert stone.textures["north"] == "minecraft:block/stone" and len(stone.elements) == 1
    stick = r.resolve("minecraft:item/stick")
    assert stick.builtin == "generated" and stick.textures["layer0"] == "minecraft:item/stick"
    assert r.resolve("m:block/nope").missing
    r.resolve("m:block/loop")
    assert any("cycle" in i for i in issues)


def test_textures_first_frame() -> None:
    vfs = vfs_of(VANILLA)
    torch = load_texture(vfs, "minecraft:item/torch")
    assert torch is not None and torch.frames == 2 and torch.image.size == (16, 16)
    assert load_texture(vfs, "minecraft:item/iron_ingot") is None
    assert "minecraft:block/stone" in all_textures(vfs)
    img = Image.open(io.BytesIO(png((1, 2, 3))))
    assert img.size == (16, 16)


def test_derive_items_without_export() -> None:
    vfs = vfs_of(VANILLA)
    lang = read_lang(vfs)
    items, blocks = derive_items(vfs, lang, read_blockstates(vfs, []), {"minecraft:iron_ingot"}, {"minecraft"})
    assert "minecraft:generated" not in items  # a parent template, not an item
    assert items["minecraft:stone"].block == "minecraft:stone" and items["minecraft:stone"].name == "Stone"
    assert "minecraft:iron_ingot" in items
    assert blocks["minecraft:grass_block"].states == {"snowy": ["false", "true"]}


def test_advancements() -> None:
    vfs = vfs_of(VANILLA)
    nodes = {n.id: n for n in read_advancements(vfs, read_lang(vfs), [])}
    assert set(nodes) == {"advancement:minecraft:story/root", "advancement:minecraft:story/mine_stone"}
    stone = nodes["advancement:minecraft:story/mine_stone"]
    assert stone.title == "Stone Age" and stone.dependencies == ["advancement:minecraft:story/root"]
    assert stone.tasks[0].kind == "item" and stone.tasks[0].item == "minecraft:cobblestone"  # pyright: ignore[reportAttributeAccessIssue]


def test_export_reader_jsonl_and_json(tmp_path: Path) -> None:
    build_client(tmp_path, export=True)
    ex = read_export(tmp_path / "client" / "taas-export")
    assert ex is not None
    assert len(ex.items) == 8 and len(ex.blocks) == 2 and len(ex.recipes) == 2  # jsonl, {"values"} and array
    assert ex.tags["item"]["minecraft:coals"] == ["minecraft:coal"]
    assert ex.mods["fakemod"] == "1.2.3"
    assert read_export(tmp_path / "nope") is None
    (tmp_path / "bad").mkdir()
    (tmp_path / "bad" / "manifest.json").write_text('{"format": "other", "version": 1}')
    assert read_export(tmp_path / "bad") is None


def test_snbt_ftb_style() -> None:
    doc = snbt_loads(
        """{
        id: "ABC"
        x: 1.5d
        n: 16L
        b: 1b
        flag: true
        list: [I; 1, 2, 3]
        mixed: ["a" "b", c]
        nested: { k.with.dots: "v", 'single': 'q\\'s' }
        neg: -2.0f
        ns: minecraft:stone
    }"""
    )
    assert doc == {
        "id": "ABC",
        "x": 1.5,
        "n": 16,
        "b": 1,
        "flag": True,
        "list": [1, 2, 3],
        "mixed": ["a", "b", "c"],
        "nested": {"k.with.dots": "v", "single": "q's"},
        "neg": -2.0,
        "ns": "minecraft:stone",
    }
    with pytest.raises(SNBTError):
        snbt_loads("{ a: [1, 2 }")
    with pytest.raises(SNBTError):
        snbt_loads('{ a: "unterminated }')


def test_zip_bytes_helper_roundtrip() -> None:
    z = ZipTree(zip_bytes({"a.json": {"x": 1}}), "z")
    assert json.loads(z.read("a.json")) == {"x": 1}
