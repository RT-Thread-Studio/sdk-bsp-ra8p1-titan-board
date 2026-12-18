"""Workspace project discovery and resolution."""
from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path

from .common import ToolkitError
from .config import Config


@dataclass(frozen=True)
class Project:
    name: str
    path: Path


@dataclass(frozen=True)
class ProjectChoice:
    project: Project
    source: str


def projects_dir(cfg: Config) -> Path:
    return cfg.projects_root


def is_project_dir(path: Path) -> bool:
    return path.is_dir() and (path / "SConstruct").is_file()


def project_names(cfg: Config) -> list[str]:
    base = projects_dir(cfg)
    if not base.is_dir():
        return []
    return sorted(
        child.name for child in base.iterdir() if is_project_dir(child)
    )


def project_from_cwd(cfg: Config, cwd: Path | None = None) -> str | None:
    current = (cwd or Path.cwd()).resolve()
    try:
        relative = current.relative_to(projects_dir(cfg).resolve())
    except ValueError:
        return None
    if not relative.parts:
        return None
    return relative.parts[0]


def get_project(cfg: Config, value: str) -> Project:
    """Resolve a project name or path; only direct children of the projects dir are accepted."""
    raw = Path(value).expanduser()
    candidates: list[Path] = []
    if raw.is_absolute():
        candidates.append(raw)
    else:
        candidates.append(projects_dir(cfg) / raw)
        candidates.append(cfg.workspace / raw)
        candidates.append(Path.cwd() / raw)
    chosen = next((c for c in candidates if c.exists()), None)
    if chosen is None:
        available = project_names(cfg)
        hint = "" if available else "；可用 `tb new NAME --from EXAMPLE` 创建"
        raise ToolkitError(
            f"找不到工程 '{value}'。可用工程：{', '.join(available) or '（无）'}{hint}"
        )
    resolved = chosen.resolve()
    allowed_root = projects_dir(cfg).resolve()
    try:
        resolved.relative_to(allowed_root)
    except ValueError as exc:
        raise ToolkitError(f"工程必须位于 {allowed_root} 之下：{resolved}") from exc
    if not resolved.is_dir() or not (resolved / "SConstruct").is_file():
        raise ToolkitError(f"不是有效工程（缺少 SConstruct）：{resolved}")
    if resolved.parent != allowed_root:
        # Nested example directories are only used as --from sources, not projects.
        raise ToolkitError(f"工程必须直接位于 {allowed_root} 下：{resolved}")
    return Project(name=resolved.name, path=resolved)


def resolve_project(
    cfg: Config,
    explicit: str | None = None,
    *,
    cwd: Path | None = None,
) -> Project:
    return resolve_project_choice(cfg, explicit, cwd=cwd).project


def resolve_project_choice(
    cfg: Config,
    explicit: str | None = None,
    *,
    cwd: Path | None = None,
) -> ProjectChoice:
    """Resolve project and report where the choice came from."""
    if explicit:
        return ProjectChoice(get_project(cfg, explicit), "explicit")
    # TB_PROJECT may come from config/local.env (captured by env.sh) or the caller.
    if cfg.project:
        return ProjectChoice(get_project(cfg, cfg.project), "tb_project")
    from_env = os.environ.get("TB_PROJECT")
    if from_env:
        return ProjectChoice(get_project(cfg, from_env), "environment")
    inferred = project_from_cwd(cfg, cwd)
    if inferred:
        return ProjectChoice(get_project(cfg, inferred), "cwd")
    return ProjectChoice(get_project(cfg, cfg.default_project), "default")


def sdk_project_examples(cfg: Config) -> list[str]:
    """List SDK example directories that contain an SConstruct (up to depth 2)."""
    if not cfg.sdk_root:
        return []
    root = cfg.sdk_root / "project"
    if not root.is_dir():
        return []
    examples: list[str] = []
    for child in sorted(root.iterdir()):
        if not child.is_dir():
            continue
        if (child / "SConstruct").is_file():
            examples.append(child.name)
            continue
        for nested in sorted(child.iterdir()):
            if is_project_dir(nested):
                examples.append(f"{child.name}/{nested.name}")
    return examples


def sdk_link_state(
    project: Project, name: str, expected_root: Path | None = None
) -> str:
    path = project.path / name
    if path.is_symlink():
        if not path.exists():
            return "broken"
        if expected_root is not None:
            expected = (expected_root / name).resolve()
            if path.resolve() != expected:
                return "wrong"
        return "symlink"
    if path.is_dir():
        return "dir"
    if path.exists():
        return "file"
    return "missing"


def missing_sdk_links(project: Project, sdk_root: Path | None) -> list[str]:
    """Return SDK link names that are absent, broken, wrong, or not directories."""
    problems: list[str] = []
    for name in ("rt-thread", "libraries"):
        if sdk_link_state(project, name, sdk_root) in (
            "missing",
            "broken",
            "wrong",
            "file",
        ):
            problems.append(name)
    return problems
