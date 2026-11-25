from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace

from taas.plugins import PluginLoader


def make_plugin(
    base: Path,
    pid: str,
    *,
    api: int = 1,
    requires: list[str] | None = None,
    after: list[str] | None = None,
    body: str = "",
) -> None:
    d = base / pid
    d.mkdir(parents=True)
    (d / "plugin.toml").write_text(
        f'id = "{pid}"\nname = "{pid} support"\nversion = "1.0"\napi = {api}\n'
        f"requires_mods = {requires or []!r}\nafter = {after or []!r}\n".replace("'", '"'),
        encoding="utf-8",
    )
    (d / "__init__.py").write_text(
        "ORDER = []\n"
        "def register(ctx):\n"
        f"    ctx.register_machine_type(__import__('types').SimpleNamespace(id='{pid}:machine'))\n"
        f"    ctx.register_recipe_adapter('{pid}:recipe', lambda raw: raw)\n" + (body or ""),
        encoding="utf-8",
    )


def test_order_requires_and_api(tmp_path: Path) -> None:
    make_plugin(tmp_path, "zeta")
    make_plugin(tmp_path, "alpha", after=["zeta"])
    make_plugin(tmp_path, "create", requires=["create"])
    make_plugin(tmp_path, "future", api=7)
    loader = PluginLoader(builtin_package=None, paths=[tmp_path])
    reg = loader.activate({"minecraft"})
    status = {s.id: s for s in loader.statuses}
    assert status["zeta"].active and status["alpha"].active
    assert not status["create"].active and "create" in (status["create"].reason or "")
    assert not status["future"].active and "API 7" in (status["future"].reason or "")
    assert reg.machine_types.owner("alpha:machine") == "alpha"
    assert reg.machine_types.keys() == ["zeta:machine", "alpha:machine"]  # `after` decides the order
    assert status["alpha"].registrations == {"recipe_adapters": 1, "machine_types": 1}

    # Re-activation with the mod present rebuilds the registries from scratch.
    reg2 = loader.activate({"create"})
    assert "create:machine" in reg2.machine_types
    assert "create:machine" not in reg.machine_types


def test_no_snapshot_activates_everything(tmp_path: Path) -> None:
    make_plugin(tmp_path, "create", requires=["create"])
    loader = PluginLoader(builtin_package=None, paths=[tmp_path])
    loader.activate(None)
    st = loader.statuses[0]
    assert st.active and "no content snapshot" in (st.reason or "")


def test_failing_and_conflicting_plugins(tmp_path: Path) -> None:
    make_plugin(tmp_path, "broken", body="    raise RuntimeError('nope')\n")
    make_plugin(tmp_path, "a")
    make_plugin(
        tmp_path, "b", body="    ctx.register_machine_type(__import__('types').SimpleNamespace(id='a:machine'))\n"
    )
    make_plugin(
        tmp_path,
        "c",
        after=["a"],
        body="    ctx.register_machine_type(__import__('types').SimpleNamespace(id='a:machine', v=2))\n",
    )
    make_plugin(tmp_path, "off")
    loader = PluginLoader(builtin_package=None, paths=[tmp_path], disabled=["off"])
    reg = loader.activate(set())
    status = {s.id: s for s in loader.statuses}
    assert not status["broken"].active and "nope" in (status["broken"].reason or "")
    assert reg.machine_types.get("broken:machine") is None  # staged registrations are discarded
    assert not status["b"].active and "already registered" in (status["b"].reason or "")
    assert status["c"].active
    assert reg.machine_types.owner("a:machine") == "c"
    assert not status["off"].active and status["off"].reason == "disabled in config"


def test_cycle_detection(tmp_path: Path) -> None:
    make_plugin(tmp_path, "x", after=["y"])
    make_plugin(tmp_path, "y", after=["x"])
    loader = PluginLoader(builtin_package=None, paths=[tmp_path], services=SimpleNamespace())
    loader.activate(set())
    assert all(not s.active and "cycle" in (s.reason or "") for s in loader.statuses)
