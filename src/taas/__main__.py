"""Command line: `python -m taas [serve|import]` (`./taas.sh sim` runs the simulator scenarios through pytest)."""

from __future__ import annotations

import argparse
import sys
from pathlib import Path


def _serve(args: argparse.Namespace) -> int:
    import uvicorn

    from taas.app import create_app
    from taas.core import load_config

    config = load_config(Path(args.config) if args.config else None)
    app = create_app(config=config)
    uvicorn.run(
        app,
        host=args.host or config.server.host,
        port=args.port or config.server.port,
        log_level="warning",
        ws_max_size=16 * 1024 * 1024,
    )
    return 0


def _import(args: argparse.Namespace) -> int:
    """Imports the configured client folder into a content snapshot and makes it active (a running server picks it
    up on its next start, or when activated through the API)."""
    import asyncio
    from collections import Counter

    from taas.content import ContentService, ImportProgress
    from taas.core import Bus, ContentImportError, Envelope, RealClock, load_config
    from taas.db import Database, Repositories, migrate

    config = load_config(Path(args.config) if args.config else None)

    async def run() -> int:
        clock = RealClock()
        db = Database(config.data_dir / "taas.sqlite", clock)
        await db.open()
        try:
            await migrate(db)
            bus = Bus(clock)
            content = ContentService(clock, bus, Repositories(db), config)
            last: list[str] = []

            def show(env: Envelope) -> None:
                p = env.payload
                if isinstance(p, ImportProgress) and p.stage not in last[-1:]:
                    last.append(p.stage)
                    print(f"  {p.stage}{f': {p.message}' if p.message else ''}", flush=True)

            bus.subscribe_callback("content.import_progress", show)
            print(f"importing {config.client_path}", flush=True)
            try:
                info = await content.import_content(force=args.force, activate=not args.no_activate)
            except ContentImportError as e:
                print(f"import failed: {e.message}", file=sys.stderr)
                return 1
            print(f"snapshot {info.id}: {', '.join(f'{k} {v}' for k, v in sorted(info.stats.items()))}")
            report = await content.report() if not args.no_activate else []
            for kind, n in Counter(e.kind for e in report).most_common():
                print(f"  report: {kind} x{n}")
            await content.stop()
            return 0
        finally:
            await db.close()

    return asyncio.run(run())


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="taas", description="TaaS 2 server")
    parser.add_argument("--config", help="path to taas.toml (default: ./taas.toml)")
    sub = parser.add_subparsers(dest="command")

    serve = sub.add_parser("serve", help="run the server (default)")
    serve.add_argument("--host")
    serve.add_argument("--port", type=int)
    serve.set_defaults(func=_serve)

    imp = sub.add_parser("import", help="import mod-pack content from the configured client folder")
    imp.add_argument("--force", action="store_true", help="rebuild even if an identical snapshot exists")
    imp.add_argument("--no-activate", action="store_true", help="don't make the new snapshot active")
    imp.set_defaults(func=_import)

    args = parser.parse_args(argv)
    if not getattr(args, "func", None):
        args = parser.parse_args(["serve", *(argv or sys.argv[1:])])
    return int(args.func(args))


if __name__ == "__main__":
    sys.exit(main())
