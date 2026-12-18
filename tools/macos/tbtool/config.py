"""Load the workspace configuration resolved by the toolkit's env.sh."""
from __future__ import annotations

import os
import subprocess
from dataclasses import dataclass
from pathlib import Path

from .common import ToolkitError
from .hardware import restrict_targets


def toolkit_root() -> Path:
    """Directory containing tb, tbtool/, env.sh and tests/."""
    # <toolkit>/tbtool/config.py -> <toolkit>
    return Path(__file__).resolve().parents[1]


def _relpath(path: Path, base: Path) -> str:
    try:
        return path.resolve().relative_to(base.resolve()).as_posix()
    except (OSError, ValueError):
        try:
            return Path(os.path.relpath(path, base)).as_posix()
        except ValueError:
            return path.as_posix()


@dataclass(frozen=True)
class Config:
    workspace: Path
    sdk_root: Path | None
    pyocd_pack: Path | None
    reference_dir: Path | None
    allowed_targets: tuple[str, ...]
    default_project: str
    project: str | None = None
    ignored_targets: tuple[str, ...] = ()
    toolkit_dir: Path | None = None
    projects_subdir: str = "projects"
    config_dir: Path | None = None
    layout: str = "workspace"
    gdb_path: Path | None = None

    @property
    def toolkit_root(self) -> Path:
        if self.toolkit_dir:
            return self.toolkit_dir
        for candidate in (self.workspace / "tools" / "macos", self.workspace / "scripts"):
            if (candidate / "tbtool").is_dir() or (candidate / "tb").is_file():
                return candidate
        return self.workspace / "tools" / "macos"

    @property
    def config_root(self) -> Path:
        return self.config_dir or (self.workspace / "config")

    @property
    def projects_root(self) -> Path:
        return self.workspace / self.projects_subdir

    @property
    def toolkit_relpath(self) -> str:
        return _relpath(self.toolkit_root, self.workspace)

    @property
    def config_relpath(self) -> str:
        return _relpath(self.config_root, self.workspace)

    @property
    def tool_roots(self) -> tuple[Path, ...]:
        roots = [self.workspace]
        if self.toolkit_root != self.workspace:
            roots.append(self.toolkit_root)
        return tuple(roots)


_ENV_KEYS = (
    "WORKSPACE_DIR",
    "TB_TOOLKIT_DIR",
    "TB_CONFIG_DIR",
    "TB_PROJECTS_SUBDIR",
    "TB_LAYOUT",
    "SDK_ROOT",
    "PYOCD_PACK",
    "TB_REFERENCE_DIR",
    "ALLOWED_TARGETS",
    "TB_DEFAULT_PROJECT",
    "TB_PROJECT",
    "TB_GDB_PATH",
)

_LOAD_SCRIPT = (
    'set -a; . "$1"; '
    'printf "%s\\0" "${WORKSPACE_DIR:-}" "${TB_TOOLKIT_DIR:-}" '
    '"${TB_CONFIG_DIR:-}" "${TB_PROJECTS_SUBDIR:-}" "${TB_LAYOUT:-}" '
    '"${SDK_ROOT:-}" "${PYOCD_PACK:-}" "${TB_REFERENCE_DIR:-}" '
    '"${ALLOWED_TARGETS:-}" "${TB_DEFAULT_PROJECT:-}" "${TB_PROJECT:-}" '
    '"${TB_GDB_PATH:-}"'
)


def load_config(env_script: Path | None = None) -> Config:
    toolkit = toolkit_root()
    env_script = (
        Path(env_script) if env_script is not None else toolkit / "env.sh"
    )
    if not env_script.is_file():
        raise ToolkitError(f"找不到配置脚本：{env_script}")
    process = subprocess.run(
        ["/bin/bash", "-c", _LOAD_SCRIPT, "bash", str(env_script)],
        cwd=str(toolkit),
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
    )
    if process.returncode != 0:
        detail = process.stderr.decode("utf-8", "replace").strip()
        raise ToolkitError(f"加载 {env_script.name} 失败：{detail or '未知错误'}")
    parts = process.stdout.decode("utf-8", "surrogateescape").split("\0")
    values = dict(zip(_ENV_KEYS, parts))

    def optional_path(key: str) -> Path | None:
        value = values.get(key, "")
        return Path(value).expanduser() if value else None

    toolkit_dir = optional_path("TB_TOOLKIT_DIR") or toolkit
    workspace = Path(values.get("WORKSPACE_DIR") or toolkit_dir.parent)
    config_dir = optional_path("TB_CONFIG_DIR") or (workspace / "config")
    projects_subdir = values.get("TB_PROJECTS_SUBDIR", "").strip() or "projects"
    layout = values.get("TB_LAYOUT", "").strip() or "workspace"
    allowed, ignored = restrict_targets(values.get("ALLOWED_TARGETS", "").split())
    return Config(
        workspace=workspace,
        sdk_root=optional_path("SDK_ROOT"),
        pyocd_pack=optional_path("PYOCD_PACK"),
        reference_dir=optional_path("TB_REFERENCE_DIR"),
        allowed_targets=allowed,
        default_project=values.get("TB_DEFAULT_PROJECT", "").strip() or "Titan_basic_blink_led",
        project=values.get("TB_PROJECT", "").strip() or None,
        ignored_targets=ignored,
        toolkit_dir=toolkit_dir,
        projects_subdir=projects_subdir,
        config_dir=config_dir,
        layout=layout,
        gdb_path=optional_path("TB_GDB_PATH"),
    )
