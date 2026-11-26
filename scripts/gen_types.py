"""OpenAPI → `frontend/src/api/generated.ts` (IMPLEMENTATION_PLAN 3.12).

Builds the app on throwaway services (a temporary data folder, a virtual clock), takes its OpenAPI document (REST
bodies plus every bus topic payload, see `taas.api.openapi`) and runs `openapi-typescript` on it. The topic → payload
map is appended as `TopicPayloads`.

    uv run python scripts/gen_types.py           # write the file
    uv run python scripts/gen_types.py --check   # exit 1 if the file is stale
"""

from __future__ import annotations

import argparse
import asyncio
import json
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path
from typing import Any

from taas.app import build_services, create_app
from taas.core import VirtualClock, load_config

ROOT = Path(__file__).resolve().parents[1]
FRONTEND = ROOT / "frontend"
OUT = FRONTEND / "src" / "api" / "generated.ts"


async def openapi_doc() -> dict[str, Any]:
    with tempfile.TemporaryDirectory() as d:
        tmp = Path(d)
        config = load_config(
            tmp / "taas.toml",
            root=tmp,
            overrides={
                "server": {"data_dir": str(tmp / "data"), "public_url": "http://localhost:8080"},
                "plugins": {"paths": [str(tmp / "plugins")]},
                "profiles": {"paths": [str(ROOT / "profiles")]},
                "content": {"client_path": str(tmp / "client")},
                "logging": {"level": "WARNING", "json": False},
            },
        )
        clock = VirtualClock()
        async with clock.running():
            svc = await build_services(config, clock, configure_logging=False)
            try:
                return create_app(svc, manage_lifecycle=False).openapi()
            finally:
                await svc.db.close()


def topic_map(doc: dict[str, Any]) -> str:
    lines = ["", "/** Bus topic → payload of its websocket events. */", "export type TopicPayloads = {"]
    for topic, model in sorted(doc.get("x-topics", {}).items()):
        lines.append(f'  "{topic}": components["schemas"]["{model}"];')
    lines += ["};", "export type Topic = keyof TopicPayloads;", ""]
    return "\n".join(lines)


def render(doc: dict[str, Any]) -> str:
    npx = shutil.which("npx")
    if npx is None:
        sys.exit("npx not found: install Node.js (./taas.sh setup)")
    with tempfile.TemporaryDirectory() as d:
        src = Path(d) / "openapi.json"
        out = Path(d) / "generated.ts"
        src.write_text(json.dumps(doc, indent=1, sort_keys=True), encoding="utf-8")
        subprocess.run(
            [npx, "--no-install", "openapi-typescript", str(src), "-o", str(out)],
            cwd=FRONTEND,
            check=True,
            capture_output=True,
        )
        ts = out.read_text(encoding="utf-8").replace("\r\n", "\n")
    return ts.rstrip("\n") + "\n" + topic_map(doc)


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n", 1)[0])
    ap.add_argument("--check", action="store_true", help="fail if generated.ts doesn't match the API")
    args = ap.parse_args()
    ts = render(asyncio.run(openapi_doc()))
    if args.check:
        current = OUT.read_text(encoding="utf-8").replace("\r\n", "\n") if OUT.is_file() else ""
        if current != ts:
            print(f"{OUT.relative_to(ROOT)} is stale: run uv run python scripts/gen_types.py", file=sys.stderr)
            return 1
        print("generated types are current")
        return 0
    OUT.parent.mkdir(parents=True, exist_ok=True)
    with OUT.open("w", encoding="utf-8", newline="\n") as f:
        f.write(ts)
    print(f"wrote {OUT.relative_to(ROOT)}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
