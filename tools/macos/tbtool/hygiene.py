"""Detect build artifacts accidentally written into the read-only SDK reference tree."""
from __future__ import annotations

from pathlib import Path

_SUFFIXES = (".o", ".d", ".a", ".pyc")


def reference_artifacts(sdk_root: Path | None) -> list[Path]:
    """Return generated-looking artifacts under SDK libraries/ and rt-thread/."""
    if sdk_root is None:
        return []
    found: list[Path] = []
    for name in ("libraries", "rt-thread"):
        base = sdk_root / name
        if not base.is_dir():
            continue
        for suffix in _SUFFIXES:
            found.extend(path for path in base.rglob(f"*{suffix}") if path.is_file())
    return sorted(found)


def count_text(paths: list[Path], limit: int = 5) -> str:
    if not paths:
        return ""
    shown = ", ".join(str(path) for path in paths[:limit])
    return shown + (" …" if len(paths) > limit else "")
