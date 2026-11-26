"""Runtime settings: what the Settings screen changes without editing `taas.toml` (stored in `app_state`).

`taas.toml` gives the defaults; stored values override them. The OpenRouter key is never sent back to clients,
only whether one is set.
"""

from __future__ import annotations

from pydantic import Field

from taas.core import Bus, Config, TaasModel
from taas.db.repositories import Repositories

KEY = "runtime_settings"


class LlmSettings(TaasModel):
    api_key: str = ""
    model: str = ""
    max_steps: int = Field(default=24, ge=1, le=200)
    auto_repair: bool = False
    base_url: str = "https://openrouter.ai/api/v1"

    @property
    def enabled(self) -> bool:
        return bool(self.api_key)


class LlmSettingsView(TaasModel):
    api_key_set: bool
    model: str
    max_steps: int
    auto_repair: bool
    base_url: str


class SettingsView(TaasModel):
    llm: LlmSettingsView
    sim_default_world: str
    public_url: str


class SettingsPatch(TaasModel):
    openrouter_api_key: str | None = None
    """An empty string removes the stored key (the one from `taas.toml` applies again)."""
    model: str | None = None
    max_steps: int | None = Field(default=None, ge=1, le=200)
    auto_repair: bool | None = None
    base_url: str | None = None
    sim_default_world: str | None = None


class SettingsUpdated(TaasModel):
    settings: SettingsView


SETTINGS_TOPICS: dict[str, type[TaasModel]] = {"settings.updated": SettingsUpdated}


class SettingsService:
    def __init__(self, config: Config, repos: Repositories | None, bus: Bus) -> None:
        self.config = config
        self.repos = repos
        self.bus = bus
        self._stored: dict[str, object] = {}
        bus.register_topics(SETTINGS_TOPICS)

    async def start(self) -> None:
        if self.repos is not None:
            stored = await self.repos.app_state.get(KEY, {})
            self._stored = dict(stored) if isinstance(stored, dict) else {}

    async def stop(self) -> None:
        return None

    @property
    def llm(self) -> LlmSettings:
        c = self.config.llm
        s = self._stored
        return LlmSettings(
            api_key=str(s.get("openrouter_api_key") or c.openrouter_api_key),
            model=str(s.get("model") or c.model),
            max_steps=int(s.get("max_steps") or c.max_steps),  # pyright: ignore[reportArgumentType]
            auto_repair=bool(s.get("auto_repair", c.auto_repair)),
            base_url=str(s.get("base_url") or c.base_url),
        )

    @property
    def sim_default_world(self) -> str:
        return str(self._stored.get("sim_default_world") or self.config.sim.default_world)

    def view(self) -> SettingsView:
        llm = self.llm
        return SettingsView(
            llm=LlmSettingsView(
                api_key_set=llm.enabled,
                model=llm.model,
                max_steps=llm.max_steps,
                auto_repair=llm.auto_repair,
                base_url=llm.base_url,
            ),
            sim_default_world=self.sim_default_world,
            public_url=self.config.server.public_url,
        )

    async def update(self, patch: SettingsPatch) -> SettingsView:
        for k, v in patch.model_dump(exclude_none=True).items():
            if v == "" and k == "openrouter_api_key":
                self._stored.pop(k, None)
            else:
                self._stored[k] = v
        if self.repos is not None:
            await self.repos.app_state.set(KEY, self._stored)
        view = self.view()
        self.bus.publish("settings.updated", SettingsUpdated(settings=view))
        return view


__all__ = [
    "SETTINGS_TOPICS",
    "LlmSettings",
    "LlmSettingsView",
    "SettingsPatch",
    "SettingsService",
    "SettingsUpdated",
    "SettingsView",
]
