"""Textures: PNG files and their `.mcmeta` (animated textures use their first frame)."""

from __future__ import annotations

import io
from dataclasses import dataclass
from typing import Any

from PIL import Image

from taas.content.models import rl
from taas.content.readers.common import ReadIssue, as_dict, load_json
from taas.content.vfs import VirtualFS


@dataclass
class Texture:
    id: str
    image: Image.Image
    """RGBA, first frame for animations."""
    frames: int = 1
    animation: dict[str, Any] | None = None


def texture_path(tex_id: str) -> str:
    ns, _, path = rl(tex_id).partition(":")
    return f"assets/{ns}/textures/{path}.png"


def load_texture(vfs: VirtualFS, tex_id: str) -> Texture | None:
    """The texture, or None if it doesn't exist or isn't a readable PNG."""
    path = texture_path(tex_id)
    if not vfs.exists(path):
        return None
    try:
        img = Image.open(io.BytesIO(vfs.read(path)))
        img.load()
    except (OSError, ValueError):
        return None
    img = img.convert("RGBA")
    anim: dict[str, Any] | None = None
    meta = path + ".mcmeta"
    if vfs.exists(meta):
        try:
            anim = as_dict(as_dict(load_json(vfs.read(meta), meta)).get("animation")) or None
        except ReadIssue:
            anim = None
    frames = 1
    w, h = img.size
    if anim is not None or (h > w and h % w == 0):
        fw = int(anim.get("width", w)) if anim else w
        fh = int(anim.get("height", fw)) if anim else w
        if 0 < fh < h and fw <= w:
            frames = h // fh
            img = img.crop((0, 0, fw, fh))
    return Texture(rl(tex_id), img, frames, anim)


def all_textures(vfs: VirtualFS, folders: tuple[str, ...] = ("block", "item")) -> list[str]:
    """Texture ids under `textures/<folder>/` for every namespace."""
    out: list[str] = []
    for path in vfs.files("assets/", ".png"):
        parts = path.split("/", 3)
        if len(parts) == 4 and parts[2] == "textures" and parts[3].split("/", 1)[0] in folders:
            out.append(f"{parts[1]}:{parts[3][:-4]}")
    return out
