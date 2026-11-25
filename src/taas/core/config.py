"""Configuration from `taas.toml` plus `TAAS_*` environment variables (IMPLEMENTATION_PLAN 3.8).

Environment variables win over the file: `TAAS_SERVER__PORT=9000`. Relative paths are resolved against the
directory that holds `taas.toml` (the repo root by default).
"""

from __future__ import annotations

import tomllib
from pathlib import Path
from typing import Any

from pydantic import BaseModel, ConfigDict, Field
from pydantic_settings import BaseSettings, PydanticBaseSettingsSource, SettingsConfigDict


class _Section(BaseModel):
    model_config = ConfigDict(extra="ignore", populate_by_name=True)


class ServerConfig(_Section):
    host: str = "0.0.0.0"
    port: int = 8000
    public_url: str = "http://localhost:8000"
    data_dir: Path = Path("data")


class ContentConfig(_Section):
    client_path: Path = Path("client")
    export_path: Path | None = None
    minecraft_version: str | None = None
    language: str = "en_us"


class PluginsConfig(_Section):
    paths: list[Path] = Field(default_factory=lambda: [Path("plugins")])
    disabled: list[str] = Field(default_factory=list)


class ProfilesConfig(_Section):
    active: str = "vanilla"
    paths: list[Path] = Field(default_factory=lambda: [Path("profiles")])


class LlmConfig(_Section):
    openrouter_api_key: str = ""
    model: str = "anthropic/claude-sonnet-4.5"
    max_steps: int = 24
    auto_repair: bool = False
    base_url: str = "https://openrouter.ai/api/v1"


class SimConfig(_Section):
    default_world: str = "layered_ores"
    tick_costs: dict[str, int] = Field(default_factory=dict)
    seed: int = 1


class LoggingConfig(_Section):
    level: str = "INFO"
    json_file: bool = Field(default=True, alias="json")


class Config(BaseSettings):
    """The whole configuration. Build it with `load_config()`."""

    model_config = SettingsConfigDict(env_prefix="TAAS_", env_nested_delimiter="__", extra="ignore")

    server: ServerConfig = Field(default_factory=ServerConfig)
    content: ContentConfig = Field(default_factory=ContentConfig)
    plugins: PluginsConfig = Field(default_factory=PluginsConfig)
    profiles: ProfilesConfig = Field(default_factory=ProfilesConfig)
    llm: LlmConfig = Field(default_factory=LlmConfig)
    sim: SimConfig = Field(default_factory=SimConfig)
    logging: LoggingConfig = Field(default_factory=LoggingConfig)
    root: Path = Field(default=Path(), exclude=True)

    @classmethod
    def settings_customise_sources(
        cls,
        settings_cls: type[BaseSettings],
        init_settings: PydanticBaseSettingsSource,
        env_settings: PydanticBaseSettingsSource,
        dotenv_settings: PydanticBaseSettingsSource,
        file_secret_settings: PydanticBaseSettingsSource,
    ) -> tuple[PydanticBaseSettingsSource, ...]:
        # First wins: environment variables override the TOML values passed as init kwargs.
        return (env_settings, init_settings)

    def resolve(self, p: Path) -> Path:
        """Resolves a configured path against the config root."""
        return p if p.is_absolute() else (self.root / p).resolve()

    @property
    def data_dir(self) -> Path:
        return self.resolve(self.server.data_dir)

    @property
    def client_path(self) -> Path:
        return self.resolve(self.content.client_path)

    @property
    def export_path(self) -> Path:
        if self.content.export_path is not None:
            return self.resolve(self.content.export_path)
        return self.client_path / "taas-export"

    @property
    def ws_url(self) -> str:
        """Websocket URL turtles connect to, derived from `public_url`."""
        base = self.server.public_url.rstrip("/")
        if base.startswith("https://"):
            base = "wss://" + base[len("https://") :]
        elif base.startswith("http://"):
            base = "ws://" + base[len("http://") :]
        return base + "/ws/turtle"


def _deep_merge(a: dict[str, Any], b: dict[str, Any]) -> dict[str, Any]:
    out = dict(a)
    for k, v in b.items():
        if isinstance(v, dict) and isinstance(out.get(k), dict):
            out[k] = _deep_merge(out[k], v)  # type: ignore[arg-type]
        else:
            out[k] = v
    return out


def load_config(
    path: Path | None = None, *, root: Path | None = None, overrides: dict[str, Any] | None = None
) -> Config:
    """Loads `taas.toml` (if present) and the environment.

    `path` defaults to `<root>/taas.toml`; `root` defaults to the current directory. `overrides` (nested dicts) are
    merged over the file, for tests.
    """
    base = (root or Path.cwd()).resolve()
    file = path or base / "taas.toml"
    data: dict[str, Any] = {}
    if file.exists():
        with file.open("rb") as f:
            data = tomllib.load(f)
        base = file.parent.resolve() if root is None else base
    if overrides:
        data = _deep_merge(data, overrides)
    data["root"] = base
    return Config(**data)
