"""`frontend/src/api/generated.ts` matches the current OpenAPI document (IMPLEMENTATION_PLAN 3.12)."""

from __future__ import annotations

import shutil
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]


@pytest.mark.skipif(
    shutil.which("npx") is None or not (ROOT / "frontend" / "node_modules" / "openapi-typescript").is_dir(),
    reason="needs Node.js and the frontend dependencies (./taas.sh setup)",
)
def test_generated_types_are_current() -> None:
    r = subprocess.run(
        [sys.executable, str(ROOT / "scripts" / "gen_types.py"), "--check"],
        cwd=ROOT,
        capture_output=True,
        text=True,
        timeout=300,
        check=False,
    )
    assert r.returncode == 0, r.stderr or r.stdout
