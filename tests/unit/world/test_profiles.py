from __future__ import annotations

import tomllib
from pathlib import Path

import pytest

from taas.core import NotFound, ValidationFailed
from taas.world import Classifier, ProfileRule, ProfileService

REPO_PROFILES = Path(__file__).resolve().parents[3] / "profiles"


def write(folder: Path, name: str, text: str) -> Path:
    folder.mkdir(parents=True, exist_ok=True)
    p = folder / f"{name}.toml"
    p.write_text(text, "utf-8")
    return p


def test_vanilla_profile_classifies() -> None:
    c = Classifier(ProfileService([REPO_PROFILES], "vanilla"))
    assert c.classify("minecraft:diamond_ore") == "valuable"
    assert c.classify("minecraft:deepslate_iron_ore") == "valuable"
    assert c.classify("create:zinc_ore", tags=["c:ores"]) == "valuable"
    assert c.classify("minecraft:stone") == "junk"
    assert c.classify("minecraft:gravel") == "falling"
    assert c.classify("minecraft:lava") == "dangerous"
    assert c.classify("minecraft:chest") == "container"
    assert c.classify("minecraft:bedrock") == "protected"
    assert c.classify("computercraft:turtle_advanced") == "protected"
    assert c.classify("minecraft:coal", "item") == "fuel"
    assert c.classify("minecraft:diamond", "item") == "valuable"
    assert c.classify("somemod:weird_block") == "unknown"
    assert c.classify(None) is None
    category, why = c.explain("minecraft:stone")
    assert category == "junk" and "vanilla" in why


def test_extends_order_and_plugin_rules(tmp_path: Path) -> None:
    write(
        tmp_path, "base", '[[rule]]\nname = "x:a"\ncategory = "junk"\n[[rule]]\ntag = "c:ores"\ncategory = "valuable"\n'
    )
    write(
        tmp_path,
        "pack",
        'extends = "base"\n[[rule]]\nname = "x:a"\ncategory = "protected"\n[fuel]\nitems = ["x:fuel"]\n',
    )
    plugin = [ProfileRule(category="dangerous", pattern="^x:", source="plugin")]
    profiles = ProfileService([tmp_path], "pack", plugin_rules=lambda: plugin)
    c = Classifier(profiles)
    assert c.classify("x:a") == "protected"  # child before parent
    assert c.classify("x:ore", tags=["c:ores"]) == "valuable"  # parent before plugin
    assert c.classify("x:fuel", "item") == "fuel"
    assert c.classify("x:other") == "dangerous"  # plugin rules last
    assert [p.name for p in profiles.chain("pack")] == ["pack", "base"]
    assert profiles.fuel_items() == ["x:fuel"]


def test_declared_tags_count(tmp_path: Path) -> None:
    write(tmp_path, "p", '[[rule]]\ntag = "c:ores"\ncategory = "valuable"\n')
    c = Classifier(ProfileService([tmp_path], "p"))
    assert c.classify("m:thing") == "unknown"
    c.set_declared_tags(lambda kind, name: ["c:ores"] if name == "m:thing" else [])
    assert c.classify("m:thing") == "valuable"


def test_overrides_saved_next_to_profile(tmp_path: Path) -> None:
    path = write(tmp_path, "p", '# keep me\nname = "p"\n[[rule]]\nname = "m:a"\ncategory = "junk"\n')
    profiles = ProfileService([tmp_path], "p")
    c = Classifier(profiles)
    assert c.classify("m:a") == "junk"
    profiles.set_override("block", "m:a", "valuable")
    assert c.classify("m:a") == "valuable"
    assert c.explain("m:a")[1] == "operator override"
    assert path.read_text("utf-8").startswith("# keep me")
    sidecar = tmp_path / "p.overrides.toml"
    assert tomllib.loads(sidecar.read_text("utf-8")) == {"overrides": {"block:m:a": "valuable"}}
    again = Classifier(ProfileService([tmp_path], "p"))
    assert again.classify("m:a") == "valuable"
    profiles.set_override("block", "m:a", None)
    assert c.classify("m:a") == "junk"
    assert not sidecar.exists()


def test_errors(tmp_path: Path) -> None:
    write(tmp_path, "a", 'extends = "b"\n')
    write(tmp_path, "b", 'extends = "a"\n')
    write(tmp_path, "broken", "[[rule]]\ncategory = 'x'\n")  # no selector: logged and skipped
    with pytest.raises(ValidationFailed):
        ProfileService([tmp_path], "a")
    profiles = ProfileService([tmp_path], "missing")
    assert "broken" not in profiles.profiles
    assert Classifier(profiles).classify("m:x") == "unknown"
    with pytest.raises(NotFound):
        profiles.set_active("nope")
    with pytest.raises(ValidationFailed):
        ProfileRule(category="x", name="a", tag="b")
    with pytest.raises(ValidationFailed):
        ProfileRule(category="x", pattern="(")
