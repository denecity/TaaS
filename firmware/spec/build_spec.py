"""Rebuild the text spec in firmware/spec from upstream documentation.

Sources
- CC: Tweaked: the published site https://tweaked.cc (HTML, converted to Markdown here).
- Advanced Peripherals: Markdown sources from
  https://github.com/IntelligenceModding/Advanced-Peripherals-Documentation, branch 0.8 (copied as-is).

Usage (stdlib only):
    python firmware/spec/build_spec.py <tweaked_site_dir> <ap_docs_repo_dir>

<tweaked_site_dir> holds the downloaded tweaked.cc pages (index.html, module/*.html, ...).
<ap_docs_repo_dir> is a checkout of the Advanced Peripherals documentation repo.
"""
from __future__ import annotations

import html
import re
import shutil
import sys
from html.parser import HTMLParser
from pathlib import Path

SPEC_DIR = Path(__file__).resolve().parent
CCT_OUT = SPEC_DIR / "cc-tweaked"
AP_OUT = SPEC_DIR / "advanced-peripherals"

# Advanced Peripherals doc folders worth keeping (blog posts, images and site styling are dropped).
AP_KEEP = ["index.md", "peripherals", "turtles", "integrations", "items", "modules", "guides", "changelogs"]


class SectionToMarkdown(HTMLParser):
    """Converts the <section id="content"> of a tweaked.cc page into Markdown."""

    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.out: list[str] = []
        self.in_section = 0
        self.list_stack: list[list] = []  # [kind, counter]
        self.pre = False
        self.code = 0
        self.skip = 0  # depth inside elements we drop (source links, icons)
        self.definitions: list[str] = []
        self._def_name = False
        self._def_buf: list[str] = []
        self._admonition = False

    # -- helpers
    def emit(self, s: str) -> None:
        if self.in_section and not self.skip:
            self.out.append(s)
            if self._def_name:
                self._def_buf.append(s)

    def nl(self, n: int = 1) -> None:
        self.emit("\n" * n)

    def handle_starttag(self, tag, attrs):
        a = dict(attrs)
        if tag == "section" and a.get("id") == "content":
            self.in_section = 1
            return
        if not self.in_section:
            return
        if tag == "section":
            self.in_section += 1
        cls = a.get("class") or ""
        if self.skip:
            if tag in ("a", "span"):
                self.skip += 1
            return
        if tag == "a" and "source-link" in cls:
            self.skip = 1
            return
        if tag == "span" and a.get("aria-hidden") == "true":
            self.skip = 1
            return
        if tag == "h5" and "admonition-heading" in cls:
            self.nl(2)
            self.emit("> **")
            self._admonition = True
        elif tag in ("h1", "h2", "h3", "h4", "h5", "h6"):
            level = int(tag[1])
            self.nl(2)
            self.emit("#" * min(level + 1 if level > 1 else 1, 6) + " ")
        elif tag == "p":
            self.nl(2)
        elif tag == "br":
            self.nl()
        elif tag == "pre":
            self.pre = True
            self.nl(2)
            self.emit("```lua\n")
        elif tag == "code" and not self.pre:
            self.code += 1
            self.emit("`")
        elif tag in ("ul", "ol"):
            self.list_stack.append([tag, 0])
            self.nl()
        elif tag == "li":
            depth = max(len(self.list_stack) - 1, 0)
            self.nl()
            if self.list_stack and self.list_stack[-1][0] == "ol":
                self.list_stack[-1][1] += 1
                self.emit("  " * depth + f"{self.list_stack[-1][1]}. ")
            else:
                self.emit("  " * depth + "- ")
        elif tag == "dt":
            self.nl(2)
            self.emit("### ")
        elif tag == "span" and "definition-name" in cls:
            self._def_name = True
            self._def_buf = []
            self.emit("`")
        elif tag == "span" and cls == "optional":
            pass
        elif tag == "dd":
            self.nl()
        elif tag in ("strong", "b"):
            self.emit("**")
        elif tag in ("em", "i"):
            self.emit("*")
        elif tag == "tr":
            self.nl()
            self.emit("|")
        elif tag in ("td", "th"):
            self.emit(" ")

    def handle_endtag(self, tag):
        if not self.in_section:
            return
        if tag == "section":
            self.in_section -= 1
            return
        if self.skip:
            if tag in ("a", "span"):
                self.skip -= 1
            return
        if tag == "h5" and self._admonition:
            self._admonition = False
            self.emit("**")
        elif tag in ("h1", "h2", "h3", "h4", "h5", "h6"):
            self.nl()
        elif tag == "pre":
            self.pre = False
            self.emit("\n```\n")
        elif tag == "code" and not self.pre and self.code:
            self.code -= 1
            self.emit("`")
        elif tag in ("ul", "ol"):
            if self.list_stack:
                self.list_stack.pop()
            self.nl()
        elif tag == "span" and self._def_name:
            self._def_name = False
            name = "".join(self._def_buf).strip()
            self.definitions.append(name)
            self.out.append("`")
        elif tag in ("strong", "b"):
            self.emit("**")
        elif tag in ("em", "i"):
            self.emit("*")
        elif tag in ("td", "th"):
            self.emit(" |")
        elif tag == "table":
            self.nl()

    def handle_data(self, data):
        if not self.in_section or self.skip:
            return
        if self.pre:
            self.emit(data)
        else:
            self.emit(re.sub(r"\s+", " ", data))

    def markdown(self) -> str:
        text = "".join(self.out)
        text = re.sub(r"[ \t]+\n", "\n", text)
        text = re.sub(r"\n{3,}", "\n\n", text)
        return text.strip() + "\n"


def convert_cct(site: Path) -> dict[str, list[str]]:
    if CCT_OUT.exists():
        shutil.rmtree(CCT_OUT)
    index: dict[str, list[str]] = {}
    for page in sorted(site.rglob("*.html")):
        rel = page.relative_to(site)
        if rel.as_posix() == "index.html":
            continue
        parser = SectionToMarkdown()
        parser.feed(page.read_text(encoding="utf-8"))
        md = parser.markdown()
        md = md.replace("](", "] (")  # no live links survive the conversion; keep text plain
        dest = CCT_OUT / rel.with_suffix(".md")
        dest.parent.mkdir(parents=True, exist_ok=True)
        header = f"<!-- Source: https://tweaked.cc/{rel.as_posix()} (MPL-2.0, The CC: Tweaked Developers) -->\n\n"
        dest.write_text(header + html.unescape(md), encoding="utf-8")
        index[rel.with_suffix("").as_posix()] = parser.definitions
    return index


def copy_ap(repo: Path) -> None:
    if AP_OUT.exists():
        shutil.rmtree(AP_OUT)
    docs = repo / "docs"
    for item in AP_KEEP:
        src = docs / item
        if src.is_dir():
            for f in src.rglob("*.md"):
                dest = AP_OUT / f.relative_to(docs)
                dest.parent.mkdir(parents=True, exist_ok=True)
                shutil.copyfile(f, dest)
        elif src.is_file():
            AP_OUT.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(src, AP_OUT / src.name)
    shutil.copyfile(repo / "LICENSE", AP_OUT / "LICENSE")


# AP pages document each function as "### name", optional blank lines, then a fenced signature line.
AP_FUNC = re.compile(r"^###\s+\S+[^\n]*\n\s*```[a-z]*\n([^\n]+)\n", re.M)
# Events are "### name" headings inside a "## Events" section.
AP_EVENTS = re.compile(r"^## Events\s*\n(.*?)(?=^## |\Z)", re.M | re.S)
AP_EVENT_NAME = re.compile(r"^###\s+`?([A-Za-z_]\w*)`?\s*$", re.M)


def ap_index() -> dict[str, list[str]]:
    out: dict[str, list[str]] = {}
    files = [f for d in ("peripherals", "turtles", "items", "modules", "integrations") for f in sorted((AP_OUT / d).rglob("*.md"))]
    for f in files:
        text = f.read_text(encoding="utf-8").replace("\r\n", "\n")  # some pages use CRLF
        names = AP_FUNC.findall(text)
        for section in AP_EVENTS.findall(text):
            names += [f"event: {e}" for e in AP_EVENT_NAME.findall(section)]
        if names:
            out[f.relative_to(AP_OUT).with_suffix("").as_posix()] = names
    return out


def write_index(cct: dict[str, list[str]], ap: dict[str, list[str]]) -> None:
    lines = ["# API index", "", "Every documented function, generated by `build_spec.py`. "
             "Details live in the per-page files next to this one.", "", "## CC: Tweaked", ""]
    for page, defs in sorted(cct.items()):
        if not defs:
            continue
        lines.append(f"### {page}")
        lines += [f"- `{d}`" for d in defs]
        lines.append("")
    lines += ["## Advanced Peripherals", ""]
    for page, defs in sorted(ap.items()):
        lines.append(f"### {page}")
        lines += [f"- `{d}`" for d in defs]
        lines.append("")
    (SPEC_DIR / "API_INDEX.md").write_text("\n".join(lines), encoding="utf-8")


def main() -> None:
    site, ap_repo = Path(sys.argv[1]), Path(sys.argv[2])
    cct = convert_cct(site)
    copy_ap(ap_repo)
    write_index(cct, ap_index())
    print(f"cc-tweaked pages: {len(cct)}, definitions: {sum(map(len, cct.values()))}")


if __name__ == "__main__":
    main()
