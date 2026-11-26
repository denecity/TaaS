"""Content models: mods, items, blocks, recipes, loot, progression nodes, the import report (IMPLEMENTATION_PLAN 5)."""

from __future__ import annotations

from typing import Any, Literal

from pydantic import Field

from taas.core import TaasModel

ResourceLocation = str
"""`namespace:path`."""
RecipeSource = Literal["jar", "datapack", "export"]
Confidence = Literal["exact", "heuristic"]


def rl(value: str, default_ns: str = "minecraft") -> ResourceLocation:
    """Normalises a resource location (`stone` → `minecraft:stone`, `#forge:ingots` → `forge:ingots`)."""
    v = value.strip().lstrip("#")
    return v if ":" in v else f"{default_ns}:{v}"


def namespace(loc: str) -> str:
    return loc.split(":", 1)[0] if ":" in loc else "minecraft"


class ModInfo(TaasModel):
    id: str
    name: str
    version: str = ""
    authors: str = ""
    description: str = ""
    icon_path: str | None = None
    loader: str = ""
    jar: str = ""


class ItemRef(TaasModel):
    item: ResourceLocation


class TagRef(TaasModel):
    tag: ResourceLocation


class Ingredient(TaasModel):
    """One input slot or requirement: any one of `options` satisfies it."""

    options: list[ItemRef | TagRef] = Field(default_factory=list)
    count: int = 1
    consumed: bool = True
    """False for catalysts and tools (molds, damaged tools)."""

    def refs(self) -> list[str]:
        return [o.item if isinstance(o, ItemRef) else f"#{o.tag}" for o in self.options]


class Output(TaasModel):
    item: ResourceLocation
    count: int = 1
    chance: float = 1.0


class FluidStack(TaasModel):
    fluid: ResourceLocation
    amount_mb: int


class Recipe(TaasModel):
    id: ResourceLocation
    type: ResourceLocation
    inputs: list[Ingredient] = Field(default_factory=list)
    fluid_inputs: list[FluidStack] = Field(default_factory=list)
    outputs: list[Output] = Field(default_factory=list)
    fluid_outputs: list[FluidStack] = Field(default_factory=list)
    shape: list[list[int | None]] | None = None
    """Crafting grid: index into `inputs`, row-major."""
    duration_ticks: int | None = None
    energy: int | None = None
    conditions: dict[str, Any] = Field(default_factory=dict)
    process_type: ResourceLocation = ""
    source: RecipeSource = "jar"
    confidence: Confidence = "exact"
    plannable: bool = True
    """False for special recipes the planner can't use (map cloning, firework stars...)."""
    raw: dict[str, Any] = Field(default_factory=dict)


class ItemInfo(TaasModel):
    id: ResourceLocation
    name: str = ""
    mod: str = ""
    max_stack: int = 64
    tags: list[str] = Field(default_factory=list)
    block: ResourceLocation | None = None
    """The block this item places, if any."""
    model: str | None = None


class BlockInfo(TaasModel):
    id: ResourceLocation
    name: str = ""
    mod: str = ""
    item: ResourceLocation | None = None
    """The item needed to place it (`placed_by`)."""
    states: dict[str, list[str]] = Field(default_factory=dict)
    default_state: dict[str, str] = Field(default_factory=dict)
    tags: list[str] = Field(default_factory=list)


class LootDrop(TaasModel):
    block: ResourceLocation
    item: ResourceLocation
    min: float = 1
    max: float = 1
    chance: float = 1.0
    silk_touch: bool | None = None
    """True: only with silk touch; False: only without; None: either."""
    fortune: bool = False
    """The count goes up with fortune."""
    survives_explosion: bool = False


class ItemTask(TaasModel):
    kind: Literal["item"] = "item"
    item: ResourceLocation | None = None
    tag: ResourceLocation | None = None
    count: int = 1
    consume: bool = False


class AdvancementTask(TaasModel):
    kind: Literal["advancement"] = "advancement"
    advancement: ResourceLocation


class CustomTask(TaasModel):
    kind: Literal["custom"] = "custom"
    type: str = ""
    raw: dict[str, Any] = Field(default_factory=dict)


ProgressionTask = ItemTask | AdvancementTask | CustomTask


class ProgressionNode(TaasModel):
    id: str
    source: str
    """`advancement`, `ftbquests` or `plugin:<id>`."""
    title: str = ""
    description: str = ""
    icon_item: ResourceLocation | None = None
    tasks: list[ProgressionTask] = Field(default_factory=list)
    rewards: list[dict[str, Any]] = Field(default_factory=list)
    dependencies: list[str] = Field(default_factory=list)
    optional: bool = False
    chapter: str | None = None
    x: float | None = None
    y: float | None = None


ReportLevel = Literal["info", "warning", "error"]


class ReportEntry(TaasModel):
    level: ReportLevel = "warning"
    kind: str
    """`unknown_recipe_type`, `unparseable`, `missing_texture`, `stale_export`, `no_export`, ..."""
    message: str
    path: str | None = None
    count: int = 1


class SnapshotInfo(TaasModel):
    id: str
    minecraft: str | None = None
    loader: str | None = None
    loader_version: str | None = None
    pack_name: str | None = None
    pack_version: str | None = None
    created_at: int = 0
    complete: bool = False
    has_export: bool = False
    stats: dict[str, int] = Field(default_factory=dict)


class ImportProgress(TaasModel):
    snapshot_id: str
    stage: str
    done: int = 0
    total: int = 0
    message: str = ""
    finished: bool = False
    error: str | None = None


class SnapshotChanged(TaasModel):
    snapshot_id: str | None
    previous: str | None = None


CONTENT_TOPICS = {"content.import_progress": ImportProgress, "content.snapshot_changed": SnapshotChanged}
