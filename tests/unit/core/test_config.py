from __future__ import annotations

from pathlib import Path

import pytest

from taas.core import load_config


def test_defaults_without_file(tmp_path: Path) -> None:
    cfg = load_config(root=tmp_path)
    assert cfg.server.port == 8000
    assert cfg.content.client_path == Path("client")
    assert cfg.client_path == (tmp_path / "client").resolve()
    assert cfg.export_path == cfg.client_path / "taas-export"
    assert cfg.profiles.active == "vanilla"


def test_file_and_env(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    (tmp_path / "taas.toml").write_text(
        '[server]\nport = 9000\npublic_url = "https://turtle.example.org"\n'
        '[content]\nclient_path = "/abs/client"\n[logging]\njson = false\n'
        "[sim.tick_costs]\nmove = 4\n",
        encoding="utf-8",
    )
    monkeypatch.setenv("TAAS_LLM__MODEL", "test/model")
    cfg = load_config(tmp_path / "taas.toml")
    assert cfg.server.port == 9000
    assert cfg.llm.model == "test/model"
    assert cfg.logging.json_file is False
    assert cfg.sim.tick_costs == {"move": 4}
    assert cfg.ws_url == "wss://turtle.example.org/ws/turtle"
    assert cfg.root == tmp_path.resolve()
    monkeypatch.setenv("TAAS_SERVER__PORT", "9100")
    assert load_config(tmp_path / "taas.toml").server.port == 9100


def test_example_config_parses() -> None:
    root = Path(__file__).resolve().parents[3]
    cfg = load_config(root / "taas.toml.example")
    assert cfg.sim.default_world == "layered_ores"
