"""A small synthetic mod pack built in tests: a vanilla-like client jar, a mod jar with a custom recipe type and a
nested jar, a data pack overriding a recipe and replacing a tag, a resource pack, an FTB quest book, and an
optional runtime export. Nothing copyrighted: textures are generated solid colours."""

from __future__ import annotations

import io
import json
import zipfile
from pathlib import Path
from typing import Any

from PIL import Image


def png(rgb: tuple[int, int, int], size: tuple[int, int] = (16, 16)) -> bytes:
    buf = io.BytesIO()
    Image.new("RGBA", size, (*rgb, 255)).save(buf, "PNG")
    return buf.getvalue()


def zip_bytes(files: dict[str, bytes | str | dict[str, Any] | list[Any]]) -> bytes:
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as z:
        for name, data in files.items():
            z.writestr(name, json.dumps(data) if isinstance(data, (dict, list)) else data)
    return buf.getvalue()


def write_tree(root: Path, files: dict[str, bytes | str | dict[str, Any] | list[Any]]) -> None:
    for name, data in files.items():
        p = root / name
        p.parent.mkdir(parents=True, exist_ok=True)
        if isinstance(data, (dict, list)):
            p.write_text(json.dumps(data), encoding="utf-8")
        elif isinstance(data, str):
            p.write_text(data, encoding="utf-8")
        else:
            p.write_bytes(data)


def _cube_all(tex: str) -> dict[str, Any]:
    return {"parent": "minecraft:block/cube_all", "textures": {"all": tex}}


VANILLA: dict[str, bytes | str | dict[str, Any] | list[Any]] = {
    # models
    "assets/minecraft/models/block/block.json": {"textures": {}},
    "assets/minecraft/models/block/cube.json": {
        "parent": "block/block",
        "elements": [
            {
                "from": [0, 0, 0],
                "to": [16, 16, 16],
                "faces": {
                    f: {"texture": f"#{f}", "cullface": f} for f in ("down", "up", "north", "south", "west", "east")
                },
            }
        ],
    },
    "assets/minecraft/models/block/cube_all.json": {
        "parent": "block/cube",
        "textures": {
            "particle": "#all",
            **dict.fromkeys(("down", "up", "north", "south", "west", "east"), "#all"),
        },
    },
    "assets/minecraft/models/block/cube_bottom_top.json": {
        "parent": "block/cube",
        "textures": {
            "particle": "#side",
            "down": "#bottom",
            "up": "#top",
            "north": "#side",
            "south": "#side",
            "west": "#side",
            "east": "#side",
        },
    },
    "assets/minecraft/models/block/cross.json": {
        "elements": [{"from": [0.8, 0, 8], "to": [15.2, 16, 8], "rotation": {"angle": 45}}],
        "textures": {"particle": "#cross"},
    },
    "assets/minecraft/models/item/generated.json": {"parent": "builtin/generated"},
    "assets/minecraft/models/block/stone.json": _cube_all("minecraft:block/stone"),
    "assets/minecraft/models/block/cobblestone.json": _cube_all("minecraft:block/cobblestone"),
    "assets/minecraft/models/block/iron_ore.json": _cube_all("minecraft:block/iron_ore"),
    "assets/minecraft/models/block/grass_block.json": {
        "parent": "block/cube_bottom_top",
        "textures": {"top": "block/grass_block_top", "bottom": "block/dirt", "side": "block/grass_block_side"},
    },
    "assets/minecraft/models/block/poppy.json": {"parent": "block/cross", "textures": {"cross": "block/poppy"}},
    "assets/minecraft/models/item/stone.json": {"parent": "minecraft:block/stone"},
    "assets/minecraft/models/item/cobblestone.json": {"parent": "minecraft:block/cobblestone"},
    "assets/minecraft/models/item/iron_ore.json": {"parent": "minecraft:block/iron_ore"},
    "assets/minecraft/models/item/grass_block.json": {"parent": "minecraft:block/grass_block"},
    "assets/minecraft/models/item/poppy.json": {"parent": "item/generated", "textures": {"layer0": "block/poppy"}},
    "assets/minecraft/models/item/stick.json": {"parent": "item/generated", "textures": {"layer0": "item/stick"}},
    "assets/minecraft/models/item/coal.json": {"parent": "item/generated", "textures": {"layer0": "item/coal"}},
    "assets/minecraft/models/item/charcoal.json": {"parent": "item/generated", "textures": {"layer0": "item/charcoal"}},
    "assets/minecraft/models/item/torch.json": {"parent": "item/generated", "textures": {"layer0": "item/torch"}},
    "assets/minecraft/models/item/oak_planks.json": {"parent": "minecraft:block/oak_planks"},
    "assets/minecraft/models/block/oak_planks.json": _cube_all("minecraft:block/oak_planks"),
    "assets/minecraft/models/item/raw_iron.json": {"parent": "item/generated", "textures": {"layer0": "item/raw_iron"}},
    "assets/minecraft/models/item/iron_ingot.json": {
        "parent": "item/generated",
        "textures": {"layer0": "item/iron_ingot"},
    },
    # blockstates
    "assets/minecraft/blockstates/stone.json": {"variants": {"": {"model": "minecraft:block/stone"}}},
    "assets/minecraft/blockstates/cobblestone.json": {"variants": {"": {"model": "minecraft:block/cobblestone"}}},
    "assets/minecraft/blockstates/iron_ore.json": {"variants": {"": {"model": "minecraft:block/iron_ore"}}},
    "assets/minecraft/blockstates/oak_planks.json": {"variants": {"": {"model": "minecraft:block/oak_planks"}}},
    "assets/minecraft/blockstates/poppy.json": {"variants": {"": {"model": "minecraft:block/poppy"}}},
    "assets/minecraft/blockstates/grass_block.json": {
        "variants": {
            "snowy=false": {"model": "minecraft:block/grass_block"},
            "snowy=true": {"model": "minecraft:block/grass_block"},
        }
    },
    # textures (one is animated: 16x32 with an .mcmeta)
    "assets/minecraft/textures/block/stone.png": png((120, 120, 120)),
    "assets/minecraft/textures/block/cobblestone.png": png((100, 100, 100)),
    "assets/minecraft/textures/block/iron_ore.png": png((140, 120, 110)),
    "assets/minecraft/textures/block/oak_planks.png": png((160, 130, 80)),
    "assets/minecraft/textures/block/grass_block_top.png": png((200, 200, 200)),
    "assets/minecraft/textures/block/grass_block_side.png": png((110, 90, 60)),
    "assets/minecraft/textures/block/dirt.png": png((110, 80, 50)),
    "assets/minecraft/textures/block/poppy.png": png((200, 20, 20)),
    "assets/minecraft/textures/item/stick.png": png((120, 90, 50)),
    "assets/minecraft/textures/item/coal.png": png((20, 20, 20)),
    "assets/minecraft/textures/item/charcoal.png": png((40, 30, 20)),
    "assets/minecraft/textures/item/torch.png": png((250, 200, 50), (16, 32)),
    "assets/minecraft/textures/item/torch.png.mcmeta": {"animation": {"frametime": 2}},
    "assets/minecraft/textures/item/raw_iron.png": png((180, 150, 130)),
    # iron_ingot texture intentionally missing → a missing_texture report entry
    # lang
    "assets/minecraft/lang/en_us.json": {
        "block.minecraft.stone": "Stone",
        "block.minecraft.cobblestone": "Cobblestone",
        "block.minecraft.iron_ore": "Iron Ore",
        "block.minecraft.grass_block": "Grass Block",
        "block.minecraft.oak_planks": "Oak Planks",
        "block.minecraft.poppy": "Poppy",
        "item.minecraft.stick": "Stick",
        "item.minecraft.coal": "Coal",
        "item.minecraft.charcoal": "Charcoal",
        "item.minecraft.torch": "Torch",
        "item.minecraft.raw_iron": "Raw Iron",
        "item.minecraft.iron_ingot": "Iron Ingot",
        "advancements.story.root.title": "Minecraft",
        "advancements.story.root.description": "The heart and story of the game",
        "advancements.story.mine_stone.title": "Stone Age",
    },
    # tags
    "data/minecraft/tags/item/coals.json": {"values": ["minecraft:coal", "minecraft:charcoal"]},
    "data/minecraft/tags/item/planks.json": {"values": ["minecraft:oak_planks"]},
    "data/minecraft/tags/item/stone_tool_materials.json": {
        "values": ["minecraft:cobblestone", {"id": "minecraft:blackstone", "required": False}]
    },
    "data/minecraft/tags/block/mineable/pickaxe.json": {"values": ["minecraft:stone", "#minecraft:ores"]},
    "data/minecraft/tags/block/ores.json": {"values": ["minecraft:iron_ore"]},
    # recipes
    "data/minecraft/recipe/stick.json": {
        "type": "minecraft:crafting_shaped",
        "pattern": ["#", "#"],
        "key": {"#": {"tag": "minecraft:planks"}},
        "result": {"id": "minecraft:stick", "count": 4},
    },
    "data/minecraft/recipe/torch.json": {
        "type": "minecraft:crafting_shaped",
        "pattern": ["X", "#"],
        "key": {"X": {"tag": "minecraft:coals"}, "#": {"item": "minecraft:stick"}},
        "result": {"id": "minecraft:torch", "count": 4},
    },
    "data/minecraft/recipe/iron_ingot_from_smelting_raw_iron.json": {
        "type": "minecraft:smelting",
        "ingredient": {"item": "minecraft:raw_iron"},
        "result": {"id": "minecraft:iron_ingot"},
        "experience": 0.7,
        "cookingtime": 200,
    },
    "data/minecraft/recipe/charcoal.json": {
        "type": "minecraft:smelting",
        "ingredient": "#minecraft:planks",
        "result": {"id": "minecraft:charcoal"},
    },
    "data/minecraft/recipe/cobblestone_from_stonecutting.json": {
        "type": "minecraft:stonecutting",
        "ingredient": {"item": "minecraft:stone"},
        "result": {"id": "minecraft:cobblestone", "count": 1},
    },
    "data/minecraft/recipe/map_cloning.json": {"type": "minecraft:crafting_special_mapcloning"},
    "data/minecraft/recipe/oak_planks_shapeless.json": {
        "type": "minecraft:crafting_shapeless",
        "ingredients": [{"item": "minecraft:stick"}, {"item": "minecraft:stick"}],
        "result": {"id": "minecraft:oak_planks"},
    },
    # loot
    "data/minecraft/loot_table/blocks/stone.json": {
        "type": "minecraft:block",
        "pools": [
            {
                "rolls": 1,
                "entries": [
                    {
                        "type": "minecraft:alternatives",
                        "children": [
                            {
                                "type": "minecraft:item",
                                "name": "minecraft:stone",
                                "conditions": [
                                    {
                                        "condition": "minecraft:match_tool",
                                        "predicate": {
                                            "predicates": {
                                                "minecraft:enchantments": [
                                                    {"enchantments": "minecraft:silk_touch", "levels": {"min": 1}}
                                                ]
                                            }
                                        },
                                    }
                                ],
                            },
                            {"type": "minecraft:item", "name": "minecraft:cobblestone"},
                        ],
                    }
                ],
            }
        ],
    },
    "data/minecraft/loot_table/blocks/iron_ore.json": {
        "type": "minecraft:block",
        "pools": [
            {
                "rolls": 1,
                "entries": [
                    {
                        "type": "minecraft:item",
                        "name": "minecraft:raw_iron",
                        "functions": [
                            {
                                "function": "minecraft:apply_bonus",
                                "enchantment": "minecraft:fortune",
                                "formula": "minecraft:ore_drops",
                            },
                            {"function": "minecraft:explosion_decay"},
                        ],
                    }
                ],
            }
        ],
    },
    # advancements
    "data/minecraft/advancement/story/root.json": {
        "display": {
            "icon": {"id": "minecraft:grass_block"},
            "title": {"translate": "advancements.story.root.title"},
            "description": {"translate": "advancements.story.root.description"},
        },
        "criteria": {"crafting_table": {"trigger": "minecraft:inventory_changed", "conditions": {}}},
    },
    "data/minecraft/advancement/story/mine_stone.json": {
        "parent": "minecraft:story/root",
        "display": {"icon": {"id": "minecraft:stone"}, "title": {"translate": "advancements.story.mine_stone.title"}},
        "criteria": {
            "get_stone": {
                "trigger": "minecraft:inventory_changed",
                "conditions": {"items": [{"items": "minecraft:cobblestone"}]},
            }
        },
    },
    "data/minecraft/advancement/recipes/misc/stick.json": {"criteria": {}},
}

MODS_TOML = """
modLoader = "javafml"
loaderVersion = "[1,)"
license = "MIT"

[[mods]]
modId = "fakemod"
version = "1.2.3"
displayName = "Fake Mod"
authors = "Tester"
description = '''A mod made up for tests.'''

[[dependencies.fakemod]]
modId = "minecraft"
type = "required"
versionRange = "[1.21.1,1.21.2)"
"""

INNER_TOML = """
modLoader = "javafml"
loaderVersion = "[1,)"
license = "MIT"

[[mods]]
modId = "innerlib"
version = "${file.jarVersion}"
displayName = "Inner Lib"
"""

INNER_JAR = zip_bytes(
    {
        "META-INF/neoforge.mods.toml": INNER_TOML,
        "data/innerlib/recipe/gear.json": {
            "type": "minecraft:crafting_shapeless",
            "ingredients": ["minecraft:stick", "minecraft:stick", "minecraft:stick", "minecraft:stick"],
            "result": {"id": "innerlib:gear"},
        },
        "assets/innerlib/lang/en_us.json": {"item.innerlib.gear": "Gear"},
    }
)

FAKEMOD_JAR = zip_bytes(
    {
        "META-INF/neoforge.mods.toml": MODS_TOML,
        "META-INF/jarjar/innerlib-0.5.jar": INNER_JAR,
        "data/fakemod/recipe/grind_iron.json": {
            "type": "fakemod:grinding",
            "input": {"item": "minecraft:raw_iron"},
            "output": [{"id": "fakemod:iron_dust", "count": 2}, {"id": "minecraft:cobblestone", "chance": 0.25}],
            "processingTime": 100,
        },
        "data/fakemod/recipe/grind_coal.json": {
            "type": "fakemod:grinding",
            "input": {"tag": "minecraft:coals"},
            "output": [{"id": "fakemod:coal_dust"}],
        },
        "data/fakemod/recipe/needs_missing_mod.json": {
            "neoforge:conditions": [{"type": "neoforge:mod_loaded", "modid": "missingmod"}],
            "type": "minecraft:crafting_shapeless",
            "ingredients": ["minecraft:stick"],
            "result": {"id": "fakemod:never"},
        },
        "data/fakemod/recipe/broken.json": "{ this is not json",
        "data/minecraft/tags/item/coals.json": {"values": ["fakemod:coal_dust"]},
        "assets/fakemod/lang/en_us.json": {
            "item.fakemod.iron_dust": "Iron Dust",
            "item.fakemod.coal_dust": "Coal Dust",
        },
        "assets/fakemod/models/item/iron_dust.json": {
            "parent": "minecraft:item/generated",
            "textures": {"layer0": "fakemod:item/iron_dust"},
        },
        "assets/fakemod/textures/item/iron_dust.png": png((200, 190, 180)),
        "assets/fakemod/models/item/mystery.json": {"parent": "fakemod:item/does_not_exist"},
    }
)

FTBQUESTS_JAR = zip_bytes(
    {
        "META-INF/neoforge.mods.toml": """
modLoader = "javafml"
loaderVersion = "[1,)"
license = "x"

[[mods]]
modId = "ftbquests"
version = "2101.1.0"
displayName = "FTB Quests"
"""
    }
)

DATAPACK: dict[str, bytes | str | dict[str, Any] | list[Any]] = {
    "pack.mcmeta": {"pack": {"pack_format": 48, "description": "test overrides"}},
    "data/minecraft/recipe/stick.json": {
        "type": "minecraft:crafting_shaped",
        "pattern": ["#", "#"],
        "key": {"#": {"tag": "minecraft:planks"}},
        "result": {"id": "minecraft:stick", "count": 8},
    },
    "data/minecraft/tags/item/stone_tool_materials.json": {"replace": True, "values": ["minecraft:stone"]},
}

RESOURCE_PACK: dict[str, bytes | str | dict[str, Any] | list[Any]] = {
    "pack.mcmeta": {"pack": {"pack_format": 34, "description": "test textures"}},
    "assets/minecraft/textures/block/stone.png": png((10, 200, 10)),
    "data/minecraft/recipe/sneaky.json": {
        "type": "minecraft:crafting_shapeless",
        "ingredients": ["minecraft:stick"],
        "result": {"id": "minecraft:diamond"},
    },
}

FTB_CHAPTER = """{
	default_quest_shape: ""
	filename: "getting_started"
	group: ""
	id: "1A2B3C4D5E6F7081"
	order_index: 0
	quests: [
		{
			id: "0000000000000AAA"
			tasks: [{
				id: "00000000000000A1"
				item: { count: 1, id: "minecraft:stone" }
				type: "item"
			}]
			x: 0.0d
			y: 0.0d
		}
		{
			dependencies: ["0000000000000AAA"]
			description: ["&aMake &rsome torches"]
			id: "0000000000000BBB"
			rewards: [{ id: "00000000000000R1", type: "xp", xp: 10 }]
			tasks: [
				{ count: 16L, id: "00000000000000B1", item: "minecraft:torch", type: "item" }
				{
					id: "00000000000000B2"
					item: {
						components: { "ftbfiltersystem:filter": "item_tag(minecraft:coals)" }
						count: 1
						id: "ftbfiltersystem:smart_filter"
					}
					type: "item"
				}
			]
			title: "Inline title"
			x: 1.5d
			y: 0.0d
		}
		{
			id: "0000000000000CCC"
			tasks: [{ id: "00000000000000C1", type: "checkmark" }]
			x: 3.0d
			y: 0.0d
		}
	]
	title: "Fallback chapter"
}
"""

FTB_LANG = """{
	chapter.1A2B3C4D5E6F7081.title: "Getting Started"
	quest.0000000000000AAA.title: "Rock Solid"
	quest.0000000000000BBB.title: "Let there be light"
	quest.0000000000000BBB.quest_desc: ["Craft 16 torches."]
}
"""


def export_files(mods: dict[str, str]) -> dict[str, bytes | str | dict[str, Any] | list[Any]]:
    """A runtime export whose stick recipe yields 2 and which drops the shapeless planks recipe (as a script
    would)."""
    return {
        "manifest.json": {
            "format": "taas-export",
            "version": 1,
            "minecraft": "1.21.1",
            "loader": "neoforge",
            "loader_version": "21.1.249",
            "exported_at": 0,
            "mods": [{"id": k, "version": v} for k, v in mods.items()],
        },
        "items.jsonl": "\n".join(
            json.dumps(x)
            for x in [
                {"id": "minecraft:stick", "max_stack": 64, "tags": []},
                {"id": "minecraft:torch", "max_stack": 64},
                {"id": "minecraft:stone", "max_stack": 64},
                {"id": "minecraft:cobblestone", "max_stack": 64},
                {"id": "minecraft:oak_planks", "max_stack": 64},
                {"id": "minecraft:coal", "max_stack": 64},
                {"id": "minecraft:ender_pearl", "max_stack": 16},
                {"id": "fakemod:iron_dust", "max_stack": 64},
            ]
        ),
        "blocks.json": {
            "values": [
                {"id": "minecraft:stone", "item": "minecraft:stone", "states": {}, "default_state": {}},
                {
                    "id": "minecraft:grass_block",
                    "item": "minecraft:grass_block",
                    "states": {"snowy": ["false", "true"]},
                    "default_state": {"snowy": "false"},
                },
            ]
        },
        "tags.json": {"item": {"minecraft:coals": ["minecraft:coal"]}, "block": {}},
        "recipes.json": [
            {
                "id": "minecraft:stick",
                "type": "minecraft:crafting_shaped",
                "json": {
                    "type": "minecraft:crafting_shaped",
                    "pattern": ["#", "#"],
                    "key": {"#": "#minecraft:planks"},
                    "result": {"id": "minecraft:stick", "count": 2},
                },
            },
            {
                "id": "kubejs:torch_from_scripts",
                "type": "minecraft:crafting_shapeless",
                "json": {
                    "type": "minecraft:crafting_shapeless",
                    "ingredients": ["minecraft:coal", "minecraft:stick"],
                    "result": {"id": "minecraft:torch", "count": 1},
                },
            },
        ],
    }


EXPORT_MODS = {
    "minecraft": "1.21.1",
    "neoforge": "21.1.249",
    "fakemod": "1.2.3",
    "innerlib": "0.5",
    "ftbquests": "2101.1.0",
}


def build_client(root: Path, *, export: bool = False) -> Path:
    """Writes the synthetic client folder to `root/client` and the vanilla jar to `root/vanilla/client.jar`.
    Returns the vanilla jar path."""
    client = root / "client"
    (client / "mods").mkdir(parents=True, exist_ok=True)
    (client / "mods" / "fakemod-1.2.3.jar").write_bytes(FAKEMOD_JAR)
    (client / "mods" / "ftbquests-2101.1.0.jar").write_bytes(FTBQUESTS_JAR)
    (client / "mods" / "readme.txt").write_text("not a jar", encoding="utf-8")
    write_tree(client / "datapacks" / "overrides", DATAPACK)
    (client / "resourcepacks").mkdir(parents=True, exist_ok=True)
    (client / "resourcepacks" / "green.zip").write_bytes(zip_bytes(RESOURCE_PACK))
    (client / "options.txt").write_text('version:3955\nresourcePacks:["vanilla","file/green.zip"]\n', encoding="utf-8")
    write_tree(
        client,
        {
            "manifest.json": {
                "minecraft": {"version": "1.21.1", "modLoaders": [{"id": "neoforge-21.1.249", "primary": True}]},
                "name": "Test Pack",
                "version": "0.1.0",
            },
            "config/ftbquests/quests/chapters/getting_started.snbt": FTB_CHAPTER,
            "config/ftbquests/quests/lang/en_us.snbt": FTB_LANG,
        },
    )
    if export:
        write_tree(
            client / "taas-export",
            export_files(EXPORT_MODS),
        )
    jar = root / "vanilla" / "client.jar"
    jar.parent.mkdir(parents=True, exist_ok=True)
    jar.write_bytes(zip_bytes(VANILLA))
    return jar
