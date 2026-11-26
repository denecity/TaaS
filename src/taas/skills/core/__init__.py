"""The core skills (ARCHITECTURE 8.4)."""

from taas.skills.core.building import build_layer, clear_area, placed_ok, verify_build
from taas.skills.core.logistics import deliver, fetch_items, refuel, unload
from taas.skills.core.mining import (
    layer_groups,
    mine_box,
    mine_connected,
    mine_region,
    mine_resource,
    mine_vein,
    serpentine,
    strip_boxes,
    strip_mine,
    tunnel,
    tunnel_box,
)
from taas.skills.core.movement import calibrate_pose, move_to, park
from taas.skills.core.processing import (
    craft_in_turtle,
    craft_layout,
    find_site,
    operate_furnace_like,
    operate_inventory_machine,
    place_machine,
    resolve_inputs,
    run_process,
)
from taas.skills.core.scan import scan_area, scan_points
from taas.skills.framework import SkillDef

CORE_SKILLS: tuple[SkillDef, ...] = (
    move_to,
    park,
    calibrate_pose,
    refuel,
    unload,
    fetch_items,
    deliver,
    scan_area,
    mine_region,
    mine_vein,
    tunnel,
    strip_mine,
    mine_resource,
    craft_in_turtle,
    operate_furnace_like,
    operate_inventory_machine,
    run_process,
    place_machine,
    clear_area,
    build_layer,
    verify_build,
)

__all__ = [
    "CORE_SKILLS",
    "craft_layout",
    "find_site",
    "layer_groups",
    "mine_box",
    "mine_connected",
    "placed_ok",
    "resolve_inputs",
    "scan_points",
    "serpentine",
    "strip_boxes",
    "tunnel_box",
]
