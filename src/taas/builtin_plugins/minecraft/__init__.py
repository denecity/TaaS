"""Built-in plugin: vanilla Minecraft (recipe adapters; machine and process types from P9)."""

from __future__ import annotations

from taas.builtin_plugins.minecraft.recipes import ADAPTERS
from taas.plugins import PluginContext


def register(ctx: PluginContext) -> None:
    for recipe_type, adapter in ADAPTERS.items():
        ctx.register_recipe_adapter(recipe_type, adapter)


__all__ = ["ADAPTERS", "register"]
