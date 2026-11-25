"""Classification: declared content tags + observed tags + profile and plugin rules → category (ARCHITECTURE 11)."""

from __future__ import annotations

from collections.abc import Callable, Iterable

from taas.world.profiles import UNKNOWN, EntryKind, ProfileService

DeclaredTags = Callable[[EntryKind, str], Iterable[str]]


def _no_declared(_kind: EntryKind, _name: str) -> Iterable[str]:
    return ()


class Classifier:
    """Answers "what category is this?" for blocks and items. Air has no category.

    `declared_tags` comes from the content snapshot once one is imported (P8); before that only the tags turtles
    have observed count. Results are cached until the profiles change.
    """

    def __init__(self, profiles: ProfileService, declared_tags: DeclaredTags = _no_declared) -> None:
        self.profiles = profiles
        self.declared_tags = declared_tags
        self._cache: dict[tuple[EntryKind, str, tuple[str, ...]], tuple[str, str]] = {}
        self._version = -1

    def set_declared_tags(self, declared_tags: DeclaredTags) -> None:
        self.declared_tags = declared_tags
        self._cache.clear()

    def classify(self, name: str | None, kind: EntryKind = "block", tags: Iterable[str] = ()) -> str | None:
        if name is None:
            return None
        return self.explain(name, kind, tags)[0]

    def explain(self, name: str, kind: EntryKind = "block", tags: Iterable[str] = ()) -> tuple[str, str]:
        """(category, why): the rule or override that decided it."""
        if self._version != self.profiles.version:
            self._cache.clear()
            self._version = self.profiles.version
        tag_key = tuple(sorted(set(tags)))
        key = (kind, name, tag_key)
        hit = self._cache.get(key)
        if hit is not None:
            return hit
        result = self._evaluate(name, kind, tag_key)
        if len(self._cache) > 50_000:
            self._cache.clear()
        self._cache[key] = result
        return result

    def _evaluate(self, name: str, kind: EntryKind, tags: tuple[str, ...]) -> tuple[str, str]:
        override = self.profiles.override_for(kind, name)
        if override is not None:
            return override, "operator override"
        all_tags = set(tags)
        all_tags.update(self.declared_tags(kind, name))
        for rule in self.profiles.rules():
            if rule.matches(name, kind, all_tags):
                sel = rule.name or (f"#{rule.tag}" if rule.tag else f"/{rule.pattern}/")
                return rule.category, f"{rule.source}: {sel}"
        return UNKNOWN, "no rule matched"
