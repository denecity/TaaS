"""`/firmware/*` (the installer with this server's address filled in, and the firmware) and the built frontend
(`frontend/dist`, with an SPA fallback to `index.html`)."""

from __future__ import annotations

from pathlib import Path

from fastapi import APIRouter, FastAPI, Request
from fastapi.responses import FileResponse, PlainTextResponse, Response

from taas.api.deps import get_services
from taas.core import NotFound

REPO = Path(__file__).resolve().parents[3]
FIRMWARE_DIR = REPO / "firmware"
FRONTEND_DIST = REPO / "frontend" / "dist"
FIRMWARE_FILES = {"kinsky_turtle.lua"}
RESERVED = ("api/", "ws", "mcp", "firmware/")


def ws_url(public_url: str) -> str:
    base = public_url.rstrip("/")
    if base.startswith("https://"):
        return "wss://" + base[len("https://") :] + "/ws/turtle"
    if base.startswith("http://"):
        return "ws://" + base[len("http://") :] + "/ws/turtle"
    return base + "/ws/turtle"


def installer(public_url: str, firmware_dir: Path = FIRMWARE_DIR) -> str:
    src = (firmware_dir / "install.lua").read_text(encoding="utf-8")
    base = public_url.rstrip("/")
    return src.replace("{{PUBLIC_URL}}", base).replace("{{WS_URL}}", ws_url(base))


def build_firmware_router(firmware_dir: Path = FIRMWARE_DIR) -> APIRouter:
    router = APIRouter(tags=["firmware"])

    @router.get("/firmware/install.lua", response_class=PlainTextResponse)
    async def install_lua(request: Request) -> PlainTextResponse:  # pyright: ignore[reportUnusedFunction]
        public_url = get_services(request).config.server.public_url
        return PlainTextResponse(installer(public_url, firmware_dir), media_type="text/x-lua")

    @router.get("/firmware/{name}")
    async def firmware_file(name: str) -> FileResponse:  # pyright: ignore[reportUnusedFunction]
        if name not in FIRMWARE_FILES:
            raise NotFound(f"no firmware file {name}")
        return FileResponse(firmware_dir / name, media_type="text/x-lua")

    return router


def install_frontend(app: FastAPI, dist: Path = FRONTEND_DIST) -> None:
    """Serves the built frontend if there is one (the Vite dev server serves it in development)."""

    @app.get("/{path:path}", include_in_schema=False)
    def frontend(path: str) -> Response:  # pyright: ignore[reportUnusedFunction]
        # a plain function: FastAPI runs it in a worker thread, so the file system checks don't block the loop
        if path.startswith(RESERVED) or path in {"ws", "mcp"}:
            raise NotFound(f"no route /{path}")
        index = dist / "index.html"
        if not index.is_file():
            return PlainTextResponse(
                "The frontend isn't built. Run ./taas.sh start (or npm --prefix frontend run build).", status_code=404
            )
        target = (dist / path).resolve()
        if path and target.is_file() and target.is_relative_to(dist.resolve()):
            cache = "public, max-age=31536000, immutable" if path.startswith("assets/") else "no-cache"
            return FileResponse(target, headers={"Cache-Control": cache})
        return FileResponse(index, headers={"Cache-Control": "no-cache"})
