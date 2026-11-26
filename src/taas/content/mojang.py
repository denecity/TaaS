"""The vanilla client jar, downloaded once from Mojang's version manifest (IMPLEMENTATION_PLAN 5.1).

`piston-meta.mojang.com` manifest → version JSON → `downloads.client` (url, sha1). The jar is cached in
`data/cache/minecraft/<version>/client.jar` and its SHA-1 is checked against the manifest.
"""

from __future__ import annotations

import hashlib
import logging
from pathlib import Path
from typing import Any

import httpx

from taas.core import ContentImportError

MANIFEST_URL = "https://piston-meta.mojang.com/mc/game/version_manifest_v2.json"
log = logging.getLogger("taas.content")


def _sha1(data: bytes) -> str:
    return hashlib.sha1(data, usedforsecurity=False).hexdigest()


def cached_jar(cache_dir: Path, version: str) -> Path:
    return cache_dir / "minecraft" / version / "client.jar"


async def fetch_client_jar(
    version: str, cache_dir: Path, client: httpx.AsyncClient, manifest_url: str = MANIFEST_URL
) -> Path:
    """The cached client jar for `version`, downloading it if needed. Raises `ContentImportError`."""
    target = cached_jar(cache_dir, version)
    sha_file = target.with_suffix(".sha1")
    if target.is_file() and sha_file.is_file() and _sha1(target.read_bytes()) == sha_file.read_text().strip():
        return target
    try:
        manifest: Any = (await client.get(manifest_url)).raise_for_status().json()
        entry = next((v for v in manifest.get("versions", []) if v.get("id") == version), None)
        if entry is None:
            raise ContentImportError(f"Minecraft {version} is not in Mojang's version manifest")
        meta: Any = (await client.get(str(entry["url"]))).raise_for_status().json()
        dl = meta["downloads"]["client"]
        url, sha1 = str(dl["url"]), str(dl["sha1"])
        log.info("downloading the Minecraft %s client jar", version)
        data = (await client.get(url)).raise_for_status().content
    except httpx.HTTPError as e:
        raise ContentImportError(f"could not download the Minecraft {version} client jar: {e}") from e
    except (KeyError, TypeError, ValueError) as e:
        raise ContentImportError(f"unexpected Mojang manifest format: {e}") from e
    if _sha1(data) != sha1:
        raise ContentImportError(f"SHA-1 mismatch for the Minecraft {version} client jar")
    target.parent.mkdir(parents=True, exist_ok=True)
    tmp = target.with_suffix(".part")
    tmp.write_bytes(data)
    tmp.replace(target)
    sha_file.write_text(sha1)
    return target
