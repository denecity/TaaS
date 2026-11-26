"""Translations for the configured language, falling back to `en_us`."""

from __future__ import annotations

from taas.content.readers.common import ReadIssue, as_dict, load_json
from taas.content.vfs import VirtualFS


def read_lang(vfs: VirtualFS, language: str = "en_us", issues: list[str] | None = None) -> dict[str, str]:
    out: dict[str, str] = {}
    langs = ["en_us"] if language == "en_us" else ["en_us", language]
    for lang in langs:
        for path in vfs.files("assets/", f"/lang/{lang}.json"):
            for _layer, data in vfs.versions(path):
                try:
                    d = as_dict(load_json(data, path))
                except ReadIssue as e:
                    if issues is not None:
                        issues.append(str(e))
                    continue
                out.update({str(k): str(v) for k, v in d.items() if isinstance(v, str)})
    return out


def display_name(lang: dict[str, str], kind: str, loc: str) -> str:
    """`item.ns.path` / `block.ns.path` from the lang table, or a title-cased path."""
    ns, _, path = loc.partition(":")
    dotted = path.replace("/", ".")
    for k in (kind, "block" if kind == "item" else "item"):
        key = f"{k}.{ns}.{dotted}"
        if key in lang:
            return lang[key]
    return path.rsplit("/", 1)[-1].replace("_", " ").title()


def text_component(v: object, lang: dict[str, str]) -> str:
    """A JSON text component (string, `{"text"}`, `{"translate"}`, or a list) as plain text."""
    if isinstance(v, str):
        return lang.get(v, v)
    if isinstance(v, list):
        return "".join(text_component(x, lang) for x in v)  # pyright: ignore[reportUnknownVariableType]
    if isinstance(v, dict):
        d = as_dict(v)
        if "translate" in d:
            key = str(d["translate"])
            return lang.get(key, str(d.get("fallback") or key))
        text = str(d.get("text") or "")
        return text + "".join(text_component(x, lang) for x in d.get("extra") or [])
    return ""
