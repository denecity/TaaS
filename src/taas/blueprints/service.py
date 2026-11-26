"""BlueprintService (ARCHITECTURE 14): stored blueprints, name mapping, the cells a placement asks for, and the
preview (bill of materials, placeability, conflicts, estimates)."""

from __future__ import annotations

import logging
from collections.abc import Callable, Iterable
from dataclasses import dataclass
from typing import Any

from taas.blueprints.importers import import_blueprint
from taas.blueprints.models import (
    AIR,
    BLUEPRINT_TOPICS,
    Blueprint,
    BlueprintMeta,
    BlueprintUpdated,
    Conflict,
    PaletteReport,
    Placement,
    Preview,
    state_string,
)
from taas.blueprints.rules import PlaceAction, PlacementRule, plan_placement
from taas.content import ContentService
from taas.core import Box, Bus, Clock, NotFound, Vec3, new_id
from taas.db import Repositories
from taas.world import CONTAINER, DANGEROUS, PROTECTED, BlockState, WorldService

log = logging.getLogger("taas.blueprints")
NEVER_CLEAR = frozenset({PROTECTED, DANGEROUS, CONTAINER})
PLACE_S = 0.7
CLEAR_S = 1.0
MAX_CONFLICTS_LISTED = 500


@dataclass(frozen=True)
class TargetCell:
    """One cell a placed blueprint asks for."""

    pos: Vec3
    want: BlockState
    """After name mapping and transform; air for cells to clear."""
    index: int
    action: PlaceAction | None
    """None for air."""
    item: str | None


@dataclass
class _Palette:
    states: list[BlockState]
    actions: list[PlaceAction | None]
    items: list[str | None]
    known: list[bool]


class BlueprintService:
    def __init__(
        self,
        clock: Clock,
        bus: Bus,
        repos: Repositories | None,
        content: ContentService | None,
        world: WorldService,
        *,
        rules: Callable[[], Iterable[Any]] = list,
    ) -> None:
        self.clock = clock
        self.bus = bus
        self.repos = repos
        self.content = content
        self.world = world
        self._rules = rules
        self.metas: dict[str, BlueprintMeta] = {}
        self._cache: dict[str, Blueprint] = {}
        self._memory: dict[str, bytes] = {}
        bus.register_topics(BLUEPRINT_TOPICS)

    async def start(self) -> None:
        if self.repos is not None:
            for doc in await self.repos.blueprints.list_meta():
                m = BlueprintMeta.model_validate(doc)
                self.metas[m.id] = m

    async def stop(self) -> None:
        return None

    def rules(self) -> list[PlacementRule]:
        out: list[PlacementRule] = []
        for r in self._rules():
            if isinstance(r, PlacementRule):
                out.append(r)
            elif isinstance(r, (list, tuple)):
                out.extend(x for x in r if isinstance(x, PlacementRule))  # pyright: ignore[reportUnknownVariableType]
        return out

    # -- storage

    def list(self) -> list[BlueprintMeta]:
        return sorted(self.metas.values(), key=lambda m: (m.created_at, m.id))

    def meta(self, bp_id: str) -> BlueprintMeta:
        m = self.metas.get(bp_id)
        if m is None:
            raise NotFound(f"blueprint {bp_id} not found", details={"blueprint_id": bp_id})
        return m

    async def import_file(self, data: bytes, filename: str, name: str | None = None) -> BlueprintMeta:
        bp = await self.clock.run_sync(import_blueprint, data, filename, name)
        return await self.add(bp)

    async def add(self, bp: Blueprint) -> BlueprintMeta:
        bp.id = bp.id or new_id("bp")
        meta = bp.meta().model_copy(update={"created_at": self.clock.now_ms()})
        await self._store(meta, bp.data())
        self._cache[bp.id] = bp
        return meta

    async def _store(self, meta: BlueprintMeta, data: bytes | None) -> None:
        self.metas[meta.id] = meta
        if self.repos is not None:
            if data is None:
                data = await self.repos.blueprints.get_data(meta.id) or b""
            await self.repos.blueprints.put(
                meta.id, name=meta.name, created_at=meta.created_at, meta=meta.model_dump(mode="json"), data=data
            )
        elif data is not None:
            self._memory[meta.id] = data
        self.bus.publish("blueprint.updated", BlueprintUpdated(blueprint_id=meta.id, meta=meta))

    async def get(self, bp_id: str) -> Blueprint:
        bp = self._cache.get(bp_id)
        if bp is not None:
            return bp
        meta = self.meta(bp_id)
        data = await self.repos.blueprints.get_data(bp_id) if self.repos is not None else self._memory.get(bp_id)
        if data is None:
            raise NotFound(f"blueprint {bp_id} has no data")
        bp = await self.clock.run_sync(Blueprint.load, meta, data)
        self._cache[bp_id] = bp
        return bp

    async def delete(self, bp_id: str) -> None:
        self.meta(bp_id)
        self.metas.pop(bp_id, None)
        self._cache.pop(bp_id, None)
        self._memory.pop(bp_id, None)
        if self.repos is not None:
            await self.repos.blueprints.delete(bp_id)
        self.bus.publish("blueprint.updated", BlueprintUpdated(blueprint_id=bp_id, deleted=True))

    async def set_mapping(self, bp_id: str, mapping: dict[str, str]) -> BlueprintMeta:
        """Renames block names (source name → pack name); an empty target removes an entry."""
        meta = self.meta(bp_id)
        merged = {**meta.mapping, **mapping}
        merged = {k: v for k, v in merged.items() if v}
        updated = meta.model_copy(update={"mapping": merged})
        await self._store(updated, None)
        return updated

    # -- analysis

    async def _block_item(self, name: str) -> tuple[str | None, bool]:
        """The item that places a block and whether the active snapshot knows the block."""
        if self.content is None or self.content.active_id is None:
            return name, True
        try:
            info = await self.content.block(name)
        except NotFound:
            # snapshots without block data (or a block the export missed): an item of the same id places it
            if any(i.id == name for i in await self.content.items([name])):
                return name, True
            return None, False
        return info.item or name, True

    async def _palette(self, bp: Blueprint, meta: BlueprintMeta, placement: Placement) -> _Palette:
        rules = self.rules()
        states: list[BlockState] = []
        actions: list[PlaceAction | None] = []
        items: list[str | None] = []
        known: list[bool] = []
        for b in bp.palette:
            if b.name is None:
                states.append(b)
                actions.append(None)
                items.append(None)
                known.append(True)
                continue
            mapped = BlockState(meta.mapping.get(b.name, b.name), b.state)
            st = placement.state(mapped)
            action = plan_placement(st, rules)
            item, ok = await self._block_item(action.block)
            if not ok and action.placeability != "impossible":
                action = action.model_copy(
                    update={"placeability": "impossible", "reason": "unknown block: map it to a block of this pack"}
                )
            states.append(st)
            actions.append(action)
            items.append(item)
            known.append(ok)
        return _Palette(states, actions, items, known)

    async def targets(
        self, bp_id: str, placement: Placement, *, y: int | None = None, area: Box | None = None
    ) -> list[TargetCell]:
        """The cells a placement asks for (optionally one world layer and/or an area), bottom-up."""
        bp = await self.get(bp_id)
        pal = await self._palette(bp, self.meta(bp_id), placement)
        out: list[TargetCell] = []
        for rel, idx in bp.cells():
            pos = placement.to_world(rel)
            if (y is not None and pos.y != y) or (area is not None and not area.contains(pos)):
                continue
            out.append(TargetCell(pos, pal.states[idx], idx, pal.actions[idx], pal.items[idx]))
        out.sort(key=lambda t: (t.pos.y, t.pos.z, t.pos.x))
        return out

    def box(self, bp: Blueprint, placement: Placement) -> Box:
        return placement.box(bp.size)

    async def preview(self, bp_id: str, placement: Placement) -> Preview:
        bp = await self.get(bp_id)
        meta = self.meta(bp_id)
        pal = await self._palette(bp, meta, placement)
        counts = bp.counts()
        reports: list[PaletteReport] = []
        bom: dict[str, int] = {}
        for i, st in enumerate(pal.states):
            if i == AIR or i not in counts:
                continue
            action = pal.actions[i]
            assert action is not None
            reports.append(
                PaletteReport(
                    index=i,
                    block=state_string(st),
                    item=pal.items[i],
                    count=counts[i],
                    placeability=action.placeability,
                    reason=action.reason,
                    known=pal.known[i],
                )
            )
            item = pal.items[i]
            if action.placeability != "impossible" and item:
                bom[item] = bom.get(item, 0) + counts[i]
        conflicts: list[Conflict] = []
        total = unknown = to_clear = placed = 0
        for t in await self.targets(bp_id, placement):
            cell = self.world.cell_at(t.pos, placement.dim)
            if t.want.name is not None and t.action is not None and t.action.placeability != "impossible":
                placed += 1
            if not cell.known:
                unknown += 1
                continue
            if cell.block.is_air or cell.block.name == (t.action.block if t.action else None):
                continue
            total += 1
            to_clear += 1
            if len(conflicts) < MAX_CONFLICTS_LISTED:
                conflicts.append(
                    Conflict(
                        x=t.pos.x,
                        y=t.pos.y,
                        z=t.pos.z,
                        found=state_string(cell.block),
                        wanted=state_string(t.want),
                        protected=self.world.category(cell) in NEVER_CLEAR,
                    )
                )
        box = placement.box(bp.size)
        return Preview(
            blueprint_id=bp_id,
            placement=placement,
            box=box,
            palette=reports,
            bom=dict(sorted(bom.items())),
            conflicts=conflicts,
            conflicts_total=total,
            unknown_cells=unknown,
            unknown_blocks=sorted({r.block.split("[")[0] for r in reports if not r.known}),
            est_time_s=round(placed * PLACE_S + to_clear * CLEAR_S, 1),
            est_fuel=placed
            + to_clear
            + 2 * (box.max.y - box.min.y + 1) * max(box.max.x - box.min.x, box.max.z - box.min.z),
        )


__all__ = ["BlueprintService", "TargetCell"]
