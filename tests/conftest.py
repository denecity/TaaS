"""Shared fixtures: virtual clock, temporary config, test services."""

from __future__ import annotations

import shutil
from collections.abc import AsyncIterator
from pathlib import Path
from typing import Any

import pytest

from taas.core import Config, VirtualClock, load_config

PROFILES = Path(__file__).resolve().parents[1] / "profiles"


@pytest.fixture
async def vclock() -> AsyncIterator[VirtualClock]:
    clock = VirtualClock()
    async with clock.running():
        yield clock


def make_config(tmp_path: Path, **overrides: Any) -> Config:
    # a copy of the profiles: operator overrides are saved next to them, and must never land in the repository
    profiles = tmp_path / "profiles"
    if not profiles.exists():
        shutil.copytree(PROFILES, profiles, ignore=shutil.ignore_patterns("*.overrides.toml"))
    base: dict[str, Any] = {
        "server": {"data_dir": str(tmp_path / "data"), "public_url": "http://testserver"},
        "plugins": {"paths": [str(tmp_path / "plugins")]},
        "profiles": {"paths": [str(profiles)]},
        "content": {"client_path": str(tmp_path / "client")},
        "logging": {"level": "WARNING", "json": False},
    }
    for k, v in overrides.items():
        base.setdefault(k, {}).update(v)
    return load_config(tmp_path / "taas.toml", root=tmp_path, overrides=base)


@pytest.fixture
def config(tmp_path: Path) -> Config:
    return make_config(tmp_path)
