"""Generate VS Code tasks/launch files managed by the toolkit."""
from __future__ import annotations

import hashlib
import json
import os
from pathlib import Path

from . import __version__
from .common import ToolkitError, find_tool

MARKER_NAME = "titanboard-toolkit.json"
DEFAULT_PACK_NAME = "Renesas.RA_DFP.6.1.0.pack"
GENERATED_BY = "tb vscode"
LEGACY_GENERATED_BY = {"scripts/tb vscode"}
# pyOCD 0.45 prints "GDB server listening on port ..."; older releases printed
# "GDB server started on port ...". cortex-debug 1.12.1 expects the latter unless
# this override is present.
GDBSERVER_STARTED_REGEX = "GDB server (?:started|listening).*port"



def _json(data: object) -> str:
    return json.dumps(data, ensure_ascii=False, indent=2) + "\n"


def _task(label: str, command: str, args: list[str], *, background: bool = False) -> dict:
    task: dict = {
        "label": label,
        "type": "process",
        "command": command,
        "args": args,
        "problemMatcher": [],
    }
    if background:
        task["isBackground"] = True
    return task


def _inputs(projects: list[str], targets: tuple[str, ...], *, with_project: bool) -> list[dict]:
    inputs: list[dict] = []
    if with_project:
        inputs.append(
            {
                "id": "tbProject",
                "type": "pickString",
                "description": "选择 TitanBoard 工程",
                "options": projects,
            }
        )
    inputs.append(
        {
            "id": "tbTarget",
            "type": "pickString",
            "description": "选择 pyOCD 目标（无默认值；请查看芯片丝印确认是 JF 还是 KF）",
            "options": list(targets),
        }
    )
    return inputs


def _tool_paths(cfg, prefix: str) -> dict[str, str]:
    """Return cortex-debug path overrides for tools located inside the workspace."""
    result: dict[str, str] = {}
    pyocd = find_tool(cfg.tool_roots, "pyocd")
    if pyocd is not None:
        try:
            rel = pyocd.resolve().relative_to(cfg.workspace.resolve()).as_posix()
        except (OSError, ValueError):
            rel = ""
        if rel:
            result["serverpath"] = f"{prefix}/{rel}"
    if cfg.gdb_path is not None:
        gdb = Path(cfg.gdb_path).expanduser()
        if not gdb.is_absolute():
            gdb = cfg.workspace / gdb
        absolute_gdb = Path(os.path.abspath(gdb))
        if not absolute_gdb.is_file() or not os.access(absolute_gdb, os.X_OK):
            raise ToolkitError(f"TB_GDB_PATH 不是可执行文件：{absolute_gdb}")
        rel = _workspace_relative(cfg, absolute_gdb)
        if rel:
            result["gdbPath"] = f"{prefix}/{rel}"
            result["armToolchainPath"] = f"{prefix}/{Path(rel).parent.as_posix()}"
        else:
            result["gdbPath"] = str(absolute_gdb)
            result["armToolchainPath"] = str(absolute_gdb.parent)
    else:
        gdb = find_tool(cfg.tool_roots, "arm-none-eabi-gdb")
        if gdb is not None:
            rel = _workspace_relative(cfg, gdb)
            if rel:
                result["gdbPath"] = f"{prefix}/{rel}"
                result["armToolchainPath"] = f"{prefix}/{Path(rel).parent.as_posix()}"
    return result


def _workspace_relative(cfg, path: Path) -> str:
    """Return a workspace-relative path without dereferencing a workspace symlink."""
    workspace = cfg.workspace.resolve()
    try:
        return Path(os.path.abspath(path)).relative_to(workspace).as_posix()
    except ValueError:
        pass
    try:
        return path.resolve().relative_to(workspace).as_posix()
    except (OSError, ValueError):
        return ""


def _launch_configuration(
    *,
    name: str,
    executable: str,
    cmsis_pack: str,
    target_input: str,
    prelaunch_task: str = "TitanBoard: build",
    tool_paths: dict[str, str] | None = None,
) -> dict:
    configuration = {
        "name": name,
        "type": "cortex-debug",
        "request": "launch",
        "cwd": "${workspaceFolder}",
        "executable": executable,
        "servertype": "pyocd",
        "interface": "swd",
        "targetId": f"${{input:{target_input}}}",
        "cmsisPack": cmsis_pack,
        "overrideGDBServerStartedRegex": GDBSERVER_STARTED_REGEX,
        "runToEntryPoint": "main",
        "preLaunchTask": prelaunch_task,
    }
    if tool_paths:
        configuration.update(tool_paths)
    return configuration


def _marker_matches(
    marker: Path, vscode_dir: Path, contents: dict[str, str]
) -> tuple[bool, str]:
    """True only if every generated file still matches the hashes we wrote."""
    try:
        data = json.loads(marker.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return False, "标记文件无法读取或解析"
    if data.get("generated_by") not in ({GENERATED_BY} | LEGACY_GENERATED_BY):
        return False, "标记来源与 tb vscode 不符"
    recorded = data.get("files")
    if not isinstance(recorded, dict):
        return False, "旧版标记缺少文件哈希"
    for name in contents:
        path = vscode_dir / name
        if not path.is_file():
            return False, f"{name} 已被删除"
        digest = hashlib.sha256(path.read_bytes()).hexdigest()
        if recorded.get(name) != digest:
            return False, f"{name} 已被人工修改"
    return True, ""


def _write_managed(
    vscode_dir: Path,
    files: dict[str, dict],
    *,
    force: bool,
    marker_extra: dict,
) -> tuple[bool, str]:
    marker = vscode_dir / MARKER_NAME
    contents = {name: _json(data) for name, data in files.items()}
    existing = [name for name in contents if (vscode_dir / name).exists()]
    if not force:
        if not marker.exists():
            if existing:
                return False, (
                    f"{vscode_dir} 已有非本工具生成的配置文件，跳过："
                    f"{', '.join(existing)}；使用 --force 可覆盖"
                )
        else:
            safe, reason = _marker_matches(marker, vscode_dir, contents)
            if not safe:
                return False, (
                    f"{vscode_dir} 的生成配置不能安全覆盖（{reason}）；"
                    "跳过，使用 --force 可覆盖"
                )
    vscode_dir.mkdir(parents=True, exist_ok=True)
    for name, content in contents.items():
        (vscode_dir / name).write_text(content, encoding="utf-8")
    marker.write_text(
        _json(
            {
                "generated_by": GENERATED_BY,
                "toolkit_version": __version__,
                "files": {
                    name: hashlib.sha256(content.encode("utf-8")).hexdigest()
                    for name, content in contents.items()
                },
                **marker_extra,
            }
        ),
        encoding="utf-8",
    )
    return True, f"已写入 {vscode_dir}"


def root_tasks(cfg, projects: list[str]) -> dict:
    targets = cfg.allowed_targets
    tb = "${workspaceFolder}/" + cfg.toolkit_relpath + "/tb"
    tasks = [
        _task("TitanBoard: doctor", tb, ["doctor"]),
        _task("TitanBoard: setup (link SDK)", tb, ["setup"]),
        _task("TitanBoard: list projects", tb, ["list"]),
        _task("TitanBoard: build", tb, ["build", "-p", "${input:tbProject}"]),
        _task("TitanBoard: clean", tb, ["clean", "-p", "${input:tbProject}"]),
        _task(
            "TitanBoard: flash",
            tb,
            ["flash", "-p", "${input:tbProject}", "--target", "${input:tbTarget}"],
        ),
        _task("TitanBoard: serial monitor", tb, ["serial"], background=True),
        _task(
            "TitanBoard: debug server",
            tb,
            ["debug", "-p", "${input:tbProject}", "--target", "${input:tbTarget}"],
            background=True,
        ),
    ]
    # Fixed-project build tasks are the preLaunchTask targets of the fixed
    # launch configurations, so build and debug cannot pick different projects.
    for project in projects:
        tasks.append(
            _task(f"TitanBoard: build [{project}]", tb, ["build", "-p", project])
        )
    return {
        "version": "2.0.0",
        "inputs": _inputs(projects, targets, with_project=True),
        "tasks": tasks,
    }


def root_launch(cfg, projects: list[str], pack_name: str) -> dict:
    targets = cfg.allowed_targets
    tool_paths = _tool_paths(cfg, "${workspaceFolder}")
    configurations = [
        _launch_configuration(
            name=f"TitanBoard: Debug [{project}]",
            executable=f"${{workspaceFolder}}/{cfg.projects_subdir}/{project}/rtthread.elf",
            cmsis_pack=f"${{workspaceFolder}}/{cfg.config_relpath}/packs/{pack_name}",
            target_input="tbTarget",
            prelaunch_task=f"TitanBoard: build [{project}]",
            tool_paths=tool_paths,
        )
        for project in projects
    ]
    return {
        "version": "0.2.0",
        "inputs": _inputs([], targets, with_project=False),
        "configurations": configurations,
    }


def project_tasks(cfg, project: str) -> dict:
    targets = cfg.allowed_targets
    tb = "${workspaceFolder}/../../" + cfg.toolkit_relpath + "/tb"
    return {
        "version": "2.0.0",
        "inputs": _inputs([], targets, with_project=False),
        "tasks": [
            _task("TitanBoard: doctor", tb, ["doctor"]),
            _task("TitanBoard: setup (link SDK)", tb, ["setup", project]),
            _task("TitanBoard: build", tb, ["build", "-p", project]),
            _task("TitanBoard: clean", tb, ["clean", "-p", project]),
            _task(
                "TitanBoard: flash",
                tb,
                ["flash", "-p", project, "--target", "${input:tbTarget}"],
            ),
            _task("TitanBoard: serial monitor", tb, ["serial"], background=True),
            _task(
                "TitanBoard: debug server",
                tb,
                ["debug", "-p", project, "--target", "${input:tbTarget}"],
                background=True,
            ),
        ],
    }


def project_launch(cfg, pack_name: str) -> dict:
    targets = cfg.allowed_targets
    tool_paths = _tool_paths(cfg, "${workspaceFolder}/../..")
    return {
        "version": "0.2.0",
        "inputs": _inputs([], targets, with_project=False),
        "configurations": [
            _launch_configuration(
                name="TitanBoard: Debug (pyOCD)",
                executable="${workspaceFolder}/rtthread.elf",
                cmsis_pack=f"${{workspaceFolder}}/../../{cfg.config_relpath}/packs/{pack_name}",
                target_input="tbTarget",
                tool_paths=tool_paths,
            )
        ],
    }


def generate_root(
    cfg, projects: list[str], *, force: bool = False
) -> tuple[bool, str]:
    pack_name = cfg.pyocd_pack.name if cfg.pyocd_pack else DEFAULT_PACK_NAME
    files = {
        "tasks.json": root_tasks(cfg, projects),
        "launch.json": root_launch(cfg, projects, pack_name),
        "extensions.json": {
            "recommendations": ["marus25.cortex-debug", "ms-vscode.cpptools"]
        },
    }
    return _write_managed(
        cfg.workspace / ".vscode",
        files,
        force=force,
        marker_extra={"scope": "workspace", "projects": projects},
    )


def generate_project(
    cfg, project: str, *, force: bool = False
) -> tuple[bool, str]:
    pack_name = cfg.pyocd_pack.name if cfg.pyocd_pack else DEFAULT_PACK_NAME
    files = {
        "tasks.json": project_tasks(cfg, project),
        "launch.json": project_launch(cfg, pack_name),
    }
    return _write_managed(
        cfg.projects_root / project / ".vscode",
        files,
        force=force,
        marker_extra={"scope": "project", "project": project},
    )
