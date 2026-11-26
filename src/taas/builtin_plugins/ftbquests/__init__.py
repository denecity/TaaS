"""Built-in plugin: the FTB Quests quest book as a progression source."""

from __future__ import annotations

from taas.plugins import PluginContext
from taas.progression import read_ftbquests


def register(ctx: PluginContext) -> None:
    ctx.register_progression_source(read_ftbquests)


__all__ = ["register"]
