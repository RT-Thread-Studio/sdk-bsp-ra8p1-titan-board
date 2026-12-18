"""Shared helpers for the TitanBoard macOS toolkit."""
from __future__ import annotations

import os
import shlex
import shutil
import subprocess
from pathlib import Path
from typing import Iterable, Sequence


class ToolkitError(Exception):
    """Expected user-facing error; the CLI turns it into a short message."""


def eprint(*args: object, **kwargs: object) -> None:
    import sys

    print(*args, file=sys.stderr, **kwargs)


def find_tool(root: Path | Sequence[Path], name: str) -> Path | None:
    """Resolve a tool from .venv/toolchains under the given root(s), then PATH."""
    roots = [root] if isinstance(root, (str, Path)) else list(root)
    for base in roots:
        for directory in (
            base / ".venv" / "bin",
            base / "toolchains" / "arm-gnu-toolchain" / "bin",
        ):
            candidate = directory / name
            if candidate.is_file() and os.access(candidate, os.X_OK):
                return candidate
    found = shutil.which(name)
    return Path(found) if found else None


def run_capture(
    command: Sequence[object],
    *,
    cwd: Path | None = None,
    env: dict[str, str] | None = None,
    timeout: float | None = 30.0,
) -> subprocess.CompletedProcess[str]:
    """Run a short probe command, capturing combined output as text."""
    args = [str(part) for part in command]
    try:
        return subprocess.run(
            args,
            cwd=str(cwd) if cwd else None,
            env=env,
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            text=True,
            errors="replace",
            timeout=timeout,
        )
    except (OSError, subprocess.TimeoutExpired) as exc:
        raise ToolkitError(f"无法执行 {' '.join(shlex.quote(a) for a in args)}：{exc}") from exc


def first_line(text: str) -> str:
    for line in text.splitlines():
        line = line.strip()
        if line:
            return line
    return ""


def format_command(parts: Iterable[object]) -> str:
    return " ".join(shlex.quote(str(part)) for part in parts)
