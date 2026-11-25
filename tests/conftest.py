"""Shared fixtures: virtual clock, temporary config, test services."""

from __future__ import annotations

from collections.abc import AsyncIterator
from pathlib import Path
from typing import Any

import pytest

from taas.core import Config, VirtualClock, load_config


@pytest.fixture
async def vclock() -> AsyncIterator[VirtualClock]:
    clock = VirtualClock()
    async with clock.running():
        yield clock


def make_config(tmp_path: Path, **overrides: Any) -> Config:
    base: dict[str, Any] = {
        "server": {"data_dir": str(tmp_path / "data"), "public_url": "http://testserver"},
        "plugins": {"paths": [str(tmp_path / "plugins")]},
        "profiles": {"paths": [str(Path(__file__).resolve().parents[1] / "profiles")]},
        "content": {"client_path": str(tmp_path / "client")},
        "logging": {"level": "WARNING", "json": False},
    }
    for k, v in overrides.items():
        base.setdefault(k, {}).update(v)
    return load_config(tmp_path / "taas.toml", root=tmp_path, overrides=base)


@pytest.fixture
def config(tmp_path: Path) -> Config:
    return make_config(tmp_path)
