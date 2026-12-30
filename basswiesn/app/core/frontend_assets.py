"""Content-bound browser caching, including private builds of one version."""
from functools import lru_cache
from hashlib import sha256
from pathlib import Path


def asset_digest(root: Path) -> str:
    digest = sha256()
    for path in sorted(root.rglob("*")):
        if path.is_file() and path.suffix in {".js", ".mjs", ".css", ".svg"}:
            digest.update(path.relative_to(root).as_posix().encode() + b"\0")
            digest.update(path.read_bytes() + b"\0")
    return digest.hexdigest()[:20]


@lru_cache(maxsize=1)
def static_revision() -> str:
    return asset_digest(Path(__file__).resolve().parents[1] / "static")


def asset_query(version: str) -> str:
    # Private builds may have different bytes under the same release version.
    # Let the template escape '&' and never rewrite already rendered user data.
    return f"v={version}&asset={static_revision()}"
