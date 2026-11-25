"""Mod-pack profiles: classification rules in TOML, with `extends` (ARCHITECTURE 11).

```toml
name = "my-pack"
extends = "vanilla"

[[rule]]
tag = "c:ores"           # or name = "...", or pattern = "^regex$"; kind = "block" | "item" optional
category = "valuable"

[fuel]
items = ["minecraft:coal"]
```

Operator overrides of single entries are saved next to the profile, in `<name>.overrides.toml`, so the
hand-written profile keeps its comments and layout.
"""

from __future__ import annotations

import logging
import re
import tomllib
from collections.abc import Callable, Iterable, Sequence
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Literal

import tomli_w

from taas.core import NotFound, TaasError, ValidationFailed

log = logging.getLogger("taas.world.profiles")

EntryKind = Literal["block", "item"]

VALUABLE = "valuable"
JUNK = "junk"
DANGEROUS = "dangerous"
FALLING = "falling"
PROTECTED = "protected"
FUEL = "fuel"
CONTAINER = "container"
UNKNOWN = "unknown"
CORE_CATEGORIES: tuple[str, ...] = (VALUABLE, JUNK, DANGEROUS, FALLING, PROTECTED, FUEL, CONTAINER, UNKNOWN)

OVERRIDES_SUFFIX = ".overrides.toml"


@dataclass(frozen=True)
class ProfileRule:
    """One rule. Exactly one of `name`, `tag`, `pattern` selects; `kind` optionally restricts it."""

    category: str
    name: str | None = None
    tag: str | None = None
    pattern: str | None = None
    kind: EntryKind | None = None
    source: str = ""
    _regex: re.Pattern[str] | None = field(default=None, compare=False, repr=False)

    def __post_init__(self) -> None:
        selectors = [s for s in (self.name, self.tag, self.pattern) if s is not None]
        if len(selectors) != 1:
            raise ValidationFailed(f"rule for {self.category!r} needs exactly one of name, tag, pattern")
        if self.pattern is not None:
            try:
                object.__setattr__(self, "_regex", re.compile(self.pattern))
            except re.error as e:
                raise ValidationFailed(f"bad pattern {self.pattern!r}: {e}") from None

    def matches(self, name: str, kind: EntryKind, tags: Iterable[str]) -> bool:
        if self.kind is not None and self.kind != kind:
            return False
        if self.name is not None:
            return name == self.name
        if self.tag is not None:
            return self.tag in tags
        assert self._regex is not None
        return self._regex.search(name) is not None

    @staticmethod
    def parse(d: dict[str, Any], source: str = "") -> ProfileRule:
        if "category" not in d:
            raise ValidationFailed(f"{source}: rule without category: {d}")
        kind = d.get("kind")
        if kind not in (None, "block", "item"):
            raise ValidationFailed(f"{source}: rule kind must be block or item, not {kind!r}")
        return ProfileRule(
            category=str(d["category"]),
            name=d.get("name"),
            tag=d.get("tag"),
            pattern=d.get("pattern"),
            kind=kind,
            source=source,
        )


@dataclass
class Profile:
    name: str
    path: Path | None = None
    extends: str | None = None
    description: str = ""
    rules: list[ProfileRule] = field(default_factory=list)
    fuel_items: list[str] = field(default_factory=list)
    overrides: dict[str, str] = field(default_factory=dict)  # "kind:name" -> category

    @staticmethod
    def parse(data: dict[str, Any], *, path: Path | None = None, fallback_name: str = "") -> Profile:
        name = str(data.get("name") or fallback_name)
        if not name:
            raise ValidationFailed(f"{path}: profile without a name")
        src = f"profile {name}"
        rules_raw = data.get("rule", [])
        if not isinstance(rules_raw, list):
            raise ValidationFailed(f"{src}: [[rule]] must be an array of tables")
        fuel = data.get("fuel", {})
        return Profile(
            name=name,
            path=path,
            extends=data.get("extends"),
            description=str(data.get("description", "")),
            rules=[ProfileRule.parse(r, src) for r in rules_raw],  # pyright: ignore[reportUnknownArgumentType, reportUnknownVariableType]
            fuel_items=[str(i) for i in fuel.get("items", [])] if isinstance(fuel, dict) else [],  # pyright: ignore[reportUnknownVariableType, reportUnknownMemberType]
        )


def override_key(kind: EntryKind, name: str) -> str:
    return f"{kind}:{name}"


class ProfileService:
    """Loads profiles from the configured folders and evaluates the active one.

    Rule order (first match wins): operator overrides, the active profile, then the profiles it extends (nearest
    first), its `[fuel]` items, then plugin default rules.
    """

    def __init__(
        self,
        paths: Sequence[Path],
        active: str = "vanilla",
        *,
        plugin_rules: Callable[[], Sequence[ProfileRule]] = lambda: (),
    ) -> None:
        self.paths = list(paths)
        self._plugin_rules = plugin_rules
        self.profiles: dict[str, Profile] = {}
        self.active_name = active
        self.version = 0
        self._listeners: list[Callable[[], None]] = []
        self.reload()

    # -- loading

    def reload(self) -> None:
        found: dict[str, Profile] = {}
        for folder in self.paths:
            if not folder.is_dir():
                continue
            for path in sorted(folder.glob("*.toml")):
                if path.name.endswith(OVERRIDES_SUFFIX):
                    continue
                try:
                    profile = Profile.parse(tomllib.loads(path.read_text("utf-8")), path=path, fallback_name=path.stem)
                except (tomllib.TOMLDecodeError, TaasError) as e:
                    log.error("profile %s: %s", path, e)
                    continue
                overrides_path = path.with_name(path.stem + OVERRIDES_SUFFIX)
                if overrides_path.is_file():
                    raw = tomllib.loads(overrides_path.read_text("utf-8")).get("overrides", {})
                    profile.overrides = {str(k): str(v) for k, v in raw.items()}
                if profile.name in found:
                    log.warning("profile %s defined twice; using %s", profile.name, found[profile.name].path)
                    continue
                found[profile.name] = profile
        self.profiles = found
        if self.active_name not in found:
            if found:
                log.warning("active profile %r not found; classification uses plugin rules only", self.active_name)
        else:
            self.chain(self.active_name)  # validates extends
        self._bump()

    def on_change(self, cb: Callable[[], None]) -> None:
        self._listeners.append(cb)

    def _bump(self) -> None:
        self.version += 1
        for cb in self._listeners:
            cb()

    def chain(self, name: str) -> list[Profile]:
        """The profile and its ancestors, nearest first."""
        out: list[Profile] = []
        seen: set[str] = set()
        cur: str | None = name
        while cur is not None:
            if cur in seen:
                raise ValidationFailed(f"profile {name}: extends cycle through {cur}")
            seen.add(cur)
            p = self.profiles.get(cur)
            if p is None:
                raise NotFound(f"profile {cur} not found", details={"profile": cur})
            out.append(p)
            cur = p.extends
        return out

    @property
    def active(self) -> Profile | None:
        return self.profiles.get(self.active_name)

    def set_active(self, name: str) -> None:
        self.chain(name)
        self.active_name = name
        self._bump()

    # -- evaluation

    def rules(self) -> list[ProfileRule]:
        """Every rule in evaluation order (overrides excluded: see `override_for`)."""
        out: list[ProfileRule] = []
        chain = self.chain(self.active_name) if self.active_name in self.profiles else []
        for p in chain:
            out.extend(p.rules)
        for p in chain:
            src = f"profile {p.name} [fuel]"
            out.extend(ProfileRule(category=FUEL, name=i, kind="item", source=src) for i in p.fuel_items)
        out.extend(self._plugin_rules())
        return out

    def override_for(self, kind: EntryKind, name: str) -> str | None:
        key = override_key(kind, name)
        for p in self.chain(self.active_name) if self.active_name in self.profiles else []:
            if key in p.overrides:
                return p.overrides[key]
        return None

    def fuel_items(self) -> list[str]:
        out: list[str] = []
        for p in self.chain(self.active_name) if self.active_name in self.profiles else []:
            out.extend(i for i in p.fuel_items if i not in out)
        return out

    # -- overrides

    def set_override(self, kind: EntryKind, name: str, category: str | None) -> None:
        """Sets (or with None clears) the operator's category for one entry, saved with the active profile."""
        profile = self.active
        if profile is None:
            raise NotFound(f"active profile {self.active_name} not found")
        key = override_key(kind, name)
        if category is None:
            profile.overrides.pop(key, None)
        else:
            profile.overrides[key] = category
        if profile.path is not None:
            target = profile.path.with_name(profile.path.stem + OVERRIDES_SUFFIX)
            if profile.overrides:
                target.write_text(tomli_w.dumps({"overrides": dict(sorted(profile.overrides.items()))}), "utf-8")
            elif target.exists():
                target.unlink()
        self._bump()
