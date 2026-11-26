"""Render descriptors, the texture atlas and item icons (IMPLEMENTATION_PLAN 5.7).

- A **descriptor** per block state says how the browser draws it: `cube` (six faces), `cross` (plants), `slab`,
  `stairs`, `pane`, `fence`, or `other` (particle texture and the bounding box of the elements).
- The **atlas** packs every used texture into ≤ 4096² pages (shelf packing), first frame for animations.
- **Icons:** flat items composite their layers; block items with a `cube` descriptor get a shaded isometric render.
  Everything else is left to the browser (three.js), so no icon is written.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

from PIL import Image

from taas.content.readers.blockstates import ModelRef
from taas.content.readers.common import as_dict, as_list
from taas.content.readers.models import ResolvedModel

FACES = ("down", "up", "north", "south", "west", "east")
PAGE_SIZE = 4096
ICON_SIZE = 32

GRASS_TINT = (0x7C, 0xBD, 0x6B)
FOLIAGE_TINT = (0x48, 0xB5, 0x18)
WATER_TINT = (0x3F, 0x76, 0xE4)


# -- descriptors


def _full_cube(el: dict[str, Any]) -> bool:
    return [float(v) for v in as_list(el.get("from"))] == [0, 0, 0] and [float(v) for v in as_list(el.get("to"))] == [
        16,
        16,
        16,
    ]


def _bbox(elements: list[dict[str, Any]]) -> list[float] | None:
    if not elements:
        return None
    lo = [16.0, 16.0, 16.0]
    hi = [0.0, 0.0, 0.0]
    for el in elements:
        f = [float(v) for v in as_list(el.get("from"))][:3]
        t = [float(v) for v in as_list(el.get("to"))][:3]
        if len(f) != 3 or len(t) != 3:
            continue
        lo = [min(a, b) for a, b in zip(lo, f, strict=True)]
        hi = [max(a, b) for a, b in zip(hi, t, strict=True)]
    return [*lo, *hi]


def _tex(model: ResolvedModel, ref: str | None) -> str | None:
    if ref is None:
        return None
    return model.textures.get(ref[1:]) if ref.startswith("#") else ref


def describe(model: ResolvedModel, ref: ModelRef | None = None) -> dict[str, Any]:
    """The render descriptor for one model as placed by a blockstate (`ref` carries the x/y rotation)."""
    rot = {"x": ref.x, "y": ref.y} if ref is not None and (ref.x or ref.y) else {}
    particle = model.textures.get("particle") or next(iter(model.textures.values()), None)
    if model.missing:
        return {"kind": "other", "particle": None, "bbox": None, "missing": True}
    if model.is_a("block/cross", "block/tinted_cross", "block/flower_pot_cross"):
        return {
            "kind": "cross",
            "texture": model.textures.get("cross") or particle,
            "tint": model.is_a("block/tinted_cross"),
            **rot,
        }
    for kind, parents in (
        ("slab", ("block/slab", "block/slab_top")),
        ("stairs", ("block/stairs", "block/inner_stairs", "block/outer_stairs")),
        (
            "pane",
            ("block/template_glass_pane_post", "block/template_glass_pane_side", "block/template_glass_pane_noside"),
        ),
        ("fence", ("block/fence_post", "block/fence_side", "block/fence_inventory")),
    ):
        if model.is_a(*parents):
            return {
                "kind": kind,
                "variant": model.parents[0].rsplit("/", 1)[-1] if model.parents else model.id,
                "textures": {k: v for k, v in model.textures.items() if k != "particle"},
                "bbox": _bbox(model.elements),
                **rot,
            }
    els = model.elements
    if len(els) == 1 and _full_cube(els[0]):
        faces: dict[str, Any] = {}
        for name, face in as_dict(els[0].get("faces")).items():
            fd = as_dict(face)
            tex = _tex(model, fd.get("texture") if isinstance(fd.get("texture"), str) else None)
            faces[name] = {
                "texture": tex,
                "tint": int(fd.get("tintindex", -1)) if isinstance(fd.get("tintindex"), int) else -1,
                "cull": fd.get("cullface"),
            }
        if all(f in faces and faces[f]["texture"] for f in FACES):
            return {"kind": "cube", "faces": faces, **rot}
    return {"kind": "other", "particle": particle, "bbox": _bbox(els), "builtin": model.builtin, **rot}


# -- atlas


@dataclass
class AtlasPage:
    image: Image.Image
    shelf_y: int = 0
    shelf_h: int = 0
    cursor_x: int = 0


@dataclass
class Atlas:
    """Shelf packing into pages of at most `size`². Textures are sorted by height first for tighter shelves."""

    size: int = PAGE_SIZE
    pages: list[AtlasPage] = field(default_factory=list)
    entries: dict[str, tuple[int, int, int, int, int, int]] = field(default_factory=dict)
    """texture → (page, x, y, w, h, frames)."""

    def _page(self) -> AtlasPage:
        page = AtlasPage(Image.new("RGBA", (self.size, self.size), (0, 0, 0, 0)))
        self.pages.append(page)
        return page

    def add(self, tex_id: str, img: Image.Image, frames: int = 1) -> None:
        w, h = img.size
        if w > self.size or h > self.size:
            img = img.resize((min(w, self.size), min(h, self.size)), Image.Resampling.NEAREST)
            w, h = img.size
        page = self.pages[-1] if self.pages else self._page()
        if page.cursor_x + w > self.size:
            page.shelf_y += page.shelf_h
            page.cursor_x = 0
            page.shelf_h = 0
        if page.shelf_y + h > self.size:
            page = self._page()
        page.image.paste(img, (page.cursor_x, page.shelf_y))
        self.entries[tex_id] = (len(self.pages) - 1, page.cursor_x, page.shelf_y, w, h, frames)
        page.cursor_x += w
        page.shelf_h = max(page.shelf_h, h)

    def trimmed(self) -> list[Image.Image]:
        """Pages cropped to their used height (rounded up to a power of two)."""
        out: list[Image.Image] = []
        for p in self.pages:
            used = max(1, p.shelf_y + p.shelf_h)
            h = 1
            while h < used:
                h *= 2
            out.append(p.image.crop((0, 0, self.size, min(h, self.size))))
        return out

    def mapping(self) -> dict[str, dict[str, int]]:
        return {
            t: {"page": e[0], "x": e[1], "y": e[2], "w": e[3], "h": e[4], "frames": e[5]}
            for t, e in sorted(self.entries.items())
        }


def pack(textures: list[tuple[str, Image.Image, int]], size: int = PAGE_SIZE) -> Atlas:
    atlas = Atlas(size)
    for tex_id, img, frames in sorted(textures, key=lambda t: (-t[1].size[1], t[0])):
        atlas.add(tex_id, img, frames)
    return atlas


# -- icons


def tint(img: Image.Image, rgb: tuple[int, int, int]) -> Image.Image:
    r, g, b, a = img.split()
    r = r.point([v * rgb[0] // 255 for v in range(256)])
    g = g.point([v * rgb[1] // 255 for v in range(256)])
    b = b.point([v * rgb[2] // 255 for v in range(256)])
    return Image.merge("RGBA", (r, g, b, a))


def shade(img: Image.Image, factor: float) -> Image.Image:
    r, g, b, a = img.split()
    lut = [int(v * factor) for v in range(256)]
    r, g, b = (c.point(lut) for c in (r, g, b))
    return Image.merge("RGBA", (r, g, b, a))


def _square(img: Image.Image, size: int = 16) -> Image.Image:
    return img.resize((size, size), Image.Resampling.NEAREST) if img.size != (size, size) else img


def flat_icon(layers: list[Image.Image], size: int = ICON_SIZE) -> Image.Image:
    """Item layers composited bottom to top, scaled to `size` with nearest-neighbour."""
    base = Image.new("RGBA", (16, 16), (0, 0, 0, 0))
    for layer in layers:
        base = Image.alpha_composite(base, _square(layer))
    return base.resize((size, size), Image.Resampling.NEAREST)


def iso_icon(top: Image.Image, left: Image.Image, right: Image.Image, size: int = ICON_SIZE) -> Image.Image:
    """A 3-face isometric cube: top lit, left (south face) at 0.8, right (east face) at 0.6.

    Each face is mapped with an affine transform; Pillow takes the inverse map (output pixel → source pixel).
    """
    s = 16
    out = Image.new("RGBA", (size, size), (0, 0, 0, 0))
    half = size / 2
    q = size / 4
    # top: source (u, v) → corners (half, 0) (size, q) (half, half) (0, q)
    # output (x, y) = (half + (u - v) * half/s, (u + v) * q/s)  →  invert
    a = half / s
    b = q / s
    det = 2 * a * b
    top_inv = (b / det, a / det, -(b * half) / det, -b / det, a / det, (b * half) / det)
    out_top = _square(top).transform((size, size), Image.Transform.AFFINE, top_inv, Image.Resampling.NEAREST)
    # left: x = u * a, y = q + u * b + v * (half / s)  →  u = x / a, v = (y - q - x * b / a) * s / half
    c = half / s
    left_inv = (1 / a, 0.0, 0.0, -(b / a) / c, 1 / c, -q / c)
    left_img = shade(_square(left), 0.8).transform(
        (size, size), Image.Transform.AFFINE, left_inv, Image.Resampling.NEAREST
    )
    # right: x = half + u * a, y = half - u * b + v * c  →  u = (x - half) / a, v = (y - half + u * b) / c
    right_inv = (1 / a, 0.0, -half / a, (b / a) / c, 1 / c, (-half - half * b / a) / c)
    right_img = shade(_square(right), 0.6).transform(
        (size, size), Image.Transform.AFFINE, right_inv, Image.Resampling.NEAREST
    )
    for img in (out_top, left_img, right_img):  # outside each face's source square the transform is transparent
        out = Image.alpha_composite(out, img)
    return out


def cube_faces(descriptor: dict[str, Any]) -> tuple[str, str, str] | None:
    """Texture ids for the top, left (south) and right (east) faces of a `cube` descriptor."""
    if descriptor.get("kind") != "cube":
        return None
    faces = as_dict(descriptor.get("faces"))
    try:
        return (
            str(as_dict(faces["up"])["texture"]),
            str(as_dict(faces["south"])["texture"]),
            str(as_dict(faces["east"])["texture"]),
        )
    except KeyError:
        return None


def face_tinted(descriptor: dict[str, Any], face: str) -> bool:
    return int(as_dict(as_dict(descriptor.get("faces")).get(face)).get("tint", -1)) >= 0
