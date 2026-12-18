"""Command-line entry point for the TitanBoard macOS toolkit (`tools/macos/tb`)."""
from __future__ import annotations

import argparse
import hashlib
import json
import math
import os
import shlex
import subprocess
import sys
from pathlib import Path

from . import __version__
from .common import ToolkitError, eprint, find_tool, format_command
from .config import Config, load_config
from .doctor import run as run_doctor
from .hygiene import count_text, reference_artifacts
from .hardware import SUPPORTED_TARGETS
from .keepalive import keep_serial_open
from .probe import get_probes, select_titan_probe
from .projects import (
    Project,
    get_project,
    missing_sdk_links,
    project_names,
    projects_dir,
    resolve_project_choice,
    sdk_project_examples,
)
from .pyocd_runner import (
    flash_command,
    gdbserver_command,
    validate_gdbserver_args,
)
from .scaffold import (
    adapt_build_files,
    build_preflight_issues,
    copy_example,
    resolve_source_example,
    validate_project_name,
)
from .serial_tool import monitor as run_serial_monitor
from .setup import ensure_pack_link, ensure_sdk_links, require_sdk
from .targets import describe_allowed, pack_has_targets, validate_target
from .vscode import generate_project, generate_root


GENERAL_HELP = """usage: tb <command> [options]

TitanBoard macOS 开发工具链。

命令:
  doctor    检查主机、工具链、SDK、pack、探针与串口
  list      列出工作区工程（--sdk 同时列出 SDK 示例）
  targets   显示允许的 pyOCD 目标及 CMSIS-Pack 支持情况
  setup     为工程创建 SDK 符号链接，并建立 pack 链接
  new       从 SDK 示例创建工程并适配 macOS
  build     构建工程（附加参数透传给 scons）
  clean     清理工程
  flash     安全烧录（必须显式指定 --target）
  debug     启动 pyOCD GDB server（必须显式指定 --target）
  serial    串口终端，可同时记录日志并保持探针在线
  hold      只保持虚拟串口打开（探针保活）
  vscode    生成/更新 VS Code 任务与启动配置
  selftest  运行工具链自测

项目选择优先级:
  -p/--project > TB_PROJECT（环境变量或本地配置）> 当前目录所在工程 > 默认工程

安全规则:
  烧录/调试必须显式指定 --target r7ka8p1jf 或 r7ka8p1kf，没有默认值。
  只接受 TitanBoard 的 RA4M2 CMSIS-DAP Probe；多个探针用 --probe 选择。
  pyOCD 配置文件与 pyocd_user.py 被忽略；调试附加参数仅允许安全白名单。

示例:
  tb doctor
  tb setup
  tb build -p Titan_basic_blink_led -j8 -s
  tb serial
  tb flash -p Titan_basic_blink_led --target r7ka8p1kf
  tb debug -p Titan_basic_blink_led --target r7ka8p1kf -- --port 3334

帮助:
  tb <command> --help
"""


def _positive_float(text: str) -> float:
    value = float(text)
    if not math.isfinite(value) or value <= 0:
        raise argparse.ArgumentTypeError("必须是大于 0 的有限秒数")
    return value


def _positive_int(text: str) -> int:
    value = int(text)
    if value <= 0:
        raise argparse.ArgumentTypeError("必须是正整数")
    return value


def _split_double_dash(argv: list[str]) -> tuple[list[str], list[str]]:
    if "--" in argv:
        index = argv.index("--")
        return argv[:index], argv[index + 1 :]
    return argv, []


_SCONS_DRY_RUN_LONG = {"--dry-run", "--just-print", "--recon", "--no-exec"}
_SCONS_INFO_LONG = {"--help", "--help-options", "--version", "--interactive", "--interact", "--question"}
_SCONS_INFO_SHORT = set("hHvq")
_SCONS_PROJECT_OVERRIDE_LONG = {
    "--directory",
    "--file",
    "--makefile",
    "--sconstruct",
    "--up",
    "--search-up",
}
_SCONS_SHORT_WITH_ARG = set("CIfjYloW")
_SCONS_LONG_WITH_ARG = {
    "--cache-debug",
    "--config",
    "--debug",
    "--directory",
    "--diskcheck",
    "--duplicate",
    "--file",
    "--hash-chunksize",
    "--md5-chunksize",
    "--hash-format",
    "--include-dir",
    "--jobs",
    "--load-average",
    "--makefile",
    "--max-drift",
    "--max-load",
    "--new-file",
    "--old-file",
    "--override",
    "--profile",
    "--repository",
    "--sconstruct",
    "--site-dir",
    "--srcdir",
    "--stack-size",
    "--taskmastertrace",
    "--tree",
    "--warn",
    "--warning",
    "--what-if",
    "--write-filenames",
    "--assume-new",
    "--assume-old",
}


def _scons_env_tokens(env: dict[str, str] | None = None) -> list[str]:
    source = os.environ if env is None else env
    raw_flags = source.get("SCONSFLAGS", "")
    if not raw_flags.strip():
        return []
    # SCons 4.x builds its option list as SCONSFLAGS.split() + argv[1:] in
    # SCons.Script.Main._exec_main: environment flags are parsed first and use
    # plain whitespace splitting. Mirror that order and splitting here.
    return raw_flags.split()


def _scons_flags_dry_run(tokens: list[str]) -> bool:
    for token in tokens:
        if token == "--":
            break
        if token.startswith("--"):
            if token.split("=", 1)[0] in _SCONS_DRY_RUN_LONG:
                return True
        elif token.startswith("-") and len(token) > 1 and "n" in token[1:]:
            # SCons accepts short option clusters; 'n' is --dry-run.
            return True
    return False


def _scons_flags_info_or_interactive(tokens: list[str]) -> bool:
    """Detect SCons informational/query or interactive modes in the options region."""
    index = 0
    while index < len(tokens):
        token = tokens[index]
        if token == "--":
            break
        if token.startswith("--"):
            name = token.split("=", 1)[0]
            if name in _SCONS_INFO_LONG:
                return True
            if "=" not in token and name in _SCONS_LONG_WITH_ARG:
                index += 2
            else:
                index += 1
            continue
        if token.startswith("-") and token != "-":
            letters = token[1:]
            consume_next = False
            for pos, letter in enumerate(letters):
                if letter in _SCONS_INFO_SHORT:
                    return True
                if letter in _SCONS_SHORT_WITH_ARG:
                    consume_next = pos == len(letters) - 1
                    break
            index += 2 if consume_next else 1
            continue
        index += 1
    return False


def _scons_effective_tokens(
    args: list[str], env: dict[str, str] | None = None
) -> list[str]:
    """Return arguments in SCons order: SCONSFLAGS first, then argv."""
    return [*_scons_env_tokens(env), *args]


def _is_scons_dry_run(args: list[str], env: dict[str, str] | None = None) -> bool:
    """Detect SCons no-execute modes in SCONSFLAGS and argv (SCons order)."""
    return _scons_flags_dry_run(_scons_effective_tokens(args, env))


def _scons_positional_args(tokens: list[str]) -> list[str]:
    """Return explicit SCons targets (variables and option values excluded).

    SCons 4.x Main.py treats tokens in ``parser.largs`` that contain ``=`` as
    variable assignments (for example ``DEBUG=1`` from argv or SCONSFLAGS),
    not targets. Tokens after a literal ``--`` are ``parser.rargs`` targets
    even when they contain ``=``.
    """
    positional: list[str] = []
    index = 0
    while index < len(tokens):
        token = tokens[index]
        if token == "--":
            positional.extend(tokens[index + 1 :])
            break
        if token.startswith("--"):
            name = token.split("=", 1)[0]
            if "=" not in token and name in _SCONS_LONG_WITH_ARG:
                index += 2
            else:
                index += 1
            continue
        if token.startswith("-") and token != "-":
            letters = token[1:]
            consume_next = False
            for pos, letter in enumerate(letters):
                if letter in _SCONS_SHORT_WITH_ARG:
                    consume_next = pos == len(letters) - 1
                    break
            index += 2 if consume_next else 1
            continue
        if "=" in token:
            # parser.largs variable assignment, not a build target.
            index += 1
            continue
        positional.append(token)
        index += 1
    return positional


def _scons_explicit_targets(
    args: list[str], env: dict[str, str] | None = None
) -> list[str]:
    return _scons_positional_args(_scons_effective_tokens(args, env))


def _scons_short_changes_project(token: str) -> bool:
    """Return True for SCons short options that can change the project root."""
    for letter in token[1:]:
        if letter in "CfuUD":
            return True
        if letter in _SCONS_SHORT_WITH_ARG:
            return False  # remaining characters are this option's argument
    return False


def _scons_project_override_tokens(tokens: list[str]) -> list[str]:
    """Find SCons options that would change cwd or the SConstruct file."""
    bad: list[str] = []
    for token in tokens:
        if token == "--":
            break
        if token.startswith("--"):
            if token.split("=", 1)[0] in _SCONS_PROJECT_OVERRIDE_LONG:
                bad.append(token)
        elif token.startswith("-") and len(token) > 1:
            if _scons_short_changes_project(token):
                bad.append(token)
    return bad


def _project_safety_issues(project: Project, scons_args: list[str]) -> list[str]:
    """Shared build/clean safety gate: adaptation and effective-project checks."""
    issues = build_preflight_issues(project.path)
    overrides = _scons_project_override_tokens(
        _scons_effective_tokens(scons_args)
    )
    if overrides:
        issues.append(
            "SCons 参数 "
            + ", ".join(shlex.quote(token) for token in overrides)
            + " 会改变实际工程目录或 SConstruct；tb build/clean 不接受这类参数。"
            "请用 -p 选择工程。"
        )
    return issues


def _snapshot_project_files(project: Project) -> set[str]:
    """File paths before run; symlinked SDK trees are intentionally not traversed."""
    files: set[str] = set()
    root = project.path
    for current, dirnames, filenames in os.walk(root, followlinks=False):
        dirnames[:] = [
            name
            for name in dirnames
            if not (Path(current) / name).is_symlink()
        ]
        for name in filenames:
            files.add((Path(current) / name).relative_to(root).as_posix())
    return files


def _looks_like_project(cfg: Config, token: str) -> bool:
    try:
        get_project(cfg, token)
    except ToolkitError:
        return False
    return True


def _promote_positional_project(argv: list[str]) -> list[str]:
    """Treat the first bare argument as the project name.

    This prevents a misspelled project from being passed to scons while the
    command silently falls back to the default project. Value-bearing scons
    arguments must use the compact form (-j8) or follow ``--``.
    """
    if any(
        token in ("-p", "--project") or token.startswith("--project=")
        for token in argv
    ):
        return argv
    for index, token in enumerate(argv):
        if token.startswith("-"):
            continue
        return argv[:index] + ["-p", token] + argv[index + 1 :]
    return argv


def _ensure_links(cfg: Config, project: Project) -> None:
    missing = missing_sdk_links(project, cfg.sdk_root)
    if missing:
        raise ToolkitError(
            f"工程 {project.name} 的 SDK 链接缺失/失效/指向错误：{', '.join(missing)}。"
            f"请运行 tb setup {project.name}。"
        )


def _resolve_project(cfg: Config, explicit: str | None) -> Project:
    choice = resolve_project_choice(cfg, explicit)
    if choice.source == "default":
        eprint(
            f"[warn] 未指定工程（-p、TB_PROJECT、当前目录均未给出），"
            f"使用默认工程 {choice.project.name}。"
        )
    return choice.project


def _toolchain_env(cfg: Config) -> dict[str, str]:
    env = os.environ.copy()
    # RT-Thread's SCons scripts live under the SDK; never write .pyc into it.
    env["PYTHONDONTWRITEBYTECODE"] = "1"
    gcc = find_tool(cfg.tool_roots, "arm-none-eabi-gcc")
    if gcc is None:
        raise ToolkitError("未找到 arm-none-eabi-gcc。请检查 toolchains/ 或 PATH。")
    env["RTT_EXEC_PATH"] = str(gcc.resolve().parent)
    return env


def _build_parser(prog: str) -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog=prog, description="TitanBoard macOS 工具链")
    parser.add_argument(
        "-p",
        "--project",
        metavar="NAME",
        help="工程名或工程目录下的路径；缺省按优先级解析",
    )
    return parser


def _cmd_build(cfg: Config, argv: list[str]) -> int:
    head, tail = _split_double_dash(argv)
    head = _promote_positional_project(head)
    parser = _build_parser("tb build")
    parser.epilog = (
        "附加参数透传给 scons；位置参数会被当作工程名；带独立取值的 scons "
        "参数请放在 -- 之后，例如：tb build -p NAME -- -j 8"
    )
    args, extra = parser.parse_known_args(head)
    project = _resolve_project(cfg, args.project)
    scons_args = [*extra, *tail]
    safety_issues = _project_safety_issues(project, scons_args)
    if safety_issues:
        eprint("[build] 拒绝构建：工程安全检查未通过，未执行 scons。")
        for message in safety_issues:
            eprint(f"[build] {message}")
        if any("variant_dir" in message for message in safety_issues):
            eprint(
                "[build] 请使用 `tb new NAME --from <EXAMPLE>` 创建适配后的工程副本，"
                "或按开发手册第 5 节手工适配后再构建；不要直接编译 SDK 原始示例。"
            )
        return 2
    _ensure_links(cfg, project)
    scons = find_tool(cfg.tool_roots, "scons")
    if scons is None:
        raise ToolkitError("未找到 scons。请安装到工作区 .venv 或 PATH。")
    env = _toolchain_env(cfg)
    command = [str(scons), *extra, *tail]
    print(f"[build] 工程：{project.name}")
    print(f"[build] scons：{scons}")
    print(f"[build] RTT_EXEC_PATH：{env['RTT_EXEC_PATH']}")
    print(f"[build] 命令：{format_command(command)}")
    result = subprocess.call(command, cwd=str(project.path), env=env)
    if cfg.sdk_root is not None:
        polluting = reference_artifacts(cfg.sdk_root)
        if polluting:
            eprint(
                f"[build] 警告：SDK 参考目录出现 {len(polluting)} 个构建产物："
                f"{count_text(polluting)}。请检查该工程的 libraries SConscript 是否使用 "
                "variant_dir；参考目录应保持只读。"
            )
    return result


def _cmd_clean(cfg: Config, argv: list[str]) -> int:
    head, tail = _split_double_dash(argv)
    head = _promote_positional_project(head)
    parser = _build_parser("tb clean")
    parser.description = "清理工程。scons -c 失败时不会删除 rtthread.* 文件。"
    parser.epilog = "带独立取值的 scons 参数请放在 -- 之后。"
    args, extra = parser.parse_known_args(head)
    project = _resolve_project(cfg, args.project)
    scons_args = [*extra, *tail]
    safety_issues = _project_safety_issues(project, scons_args)
    if safety_issues:
        eprint("[clean] 拒绝清理：工程安全检查未通过，未执行 scons。")
        for message in safety_issues:
            eprint(f"[clean] {message}")
        if any("variant_dir" in message for message in safety_issues):
            eprint(
                "[clean] 未适配工程不得在共享 SDK 上清理；请先修复工程适配"
                "（或改用 tb new 创建适配副本）。"
            )
        return 2
    scons = find_tool(cfg.tool_roots, "scons")
    if scons is None:
        raise ToolkitError("未找到 scons；clean 未执行，未删除任何文件。")
    _ensure_links(cfg, project)
    command = [str(scons), "-c", *scons_args]
    print(f"[clean] 工程：{project.name}")
    print(f"[clean] 命令：{format_command(command)}")
    env = _toolchain_env(cfg)
    before_files = _snapshot_project_files(project)
    result = subprocess.call(command, cwd=str(project.path), env=env)
    if result != 0:
        eprint(
            f"[clean] scons -c 返回 {result}；未删除 rtthread.* 文件，"
            "避免在清理失败后继续破坏产物。"
        )
        return result
    if _is_scons_dry_run(scons_args, env):
        print(
            "[clean] 检测到 scons 预演参数（如 -n/--dry-run，或 SCONSFLAGS），"
            "未删除 rtthread.* 文件。"
        )
        return 0
    if _scons_flags_info_or_interactive(_scons_effective_tokens(scons_args, env)):
        print(
            "[clean] 检测到 scons 查询/交互参数（--help/--version/--interactive/-q 等）；"
            "保留 rtthread.* 文件。"
        )
        return 0
    explicit_targets = _scons_explicit_targets(scons_args, env)
    if explicit_targets:
        shown = ", ".join(explicit_targets[:3])
        more = " …" if len(explicit_targets) > 3 else ""
        print(
            f"[clean] 检测到指定目标（局部清理）：{shown}{more}；保留 rtthread.* 文件。"
        )
        return 0
    scons_removed = bool(before_files - _snapshot_project_files(project))
    deleted = 0
    for name in ("rtthread.hex", "rtthread.bin", "rtthread.elf", "rtthread.map"):
        target = project.path / name
        if target.exists():
            target.unlink()
            deleted += 1
            print(f"[clean] 删除：{target.name}")
    if not scons_removed and deleted:
        print(
            "[clean] scons 未再删除项目对象（可能已无对象）；"
            "已删除残留的 rtthread.* 固件。"
        )
    elif not scons_removed:
        print("[clean] scons 未再删除项目对象；没有需要删除的 rtthread.* 固件残留。")
    print("[clean] 完成。")
    return 0


def _cmd_setup(cfg: Config, argv: list[str]) -> int:
    parser = argparse.ArgumentParser(
        prog="tb setup",
        description="为工程创建 rt-thread/ 与 libraries/ 符号链接，并建立 pack 链接。",
    )
    parser.add_argument(
        "projects",
        nargs="*",
        metavar="PROJECT",
        help="工程名或路径；缺省为全部工作区工程",
    )
    args = parser.parse_args(argv)
    require_sdk(cfg)
    names = args.projects or project_names(cfg)
    if not names:
        eprint(
            "[setup] 工作区没有工程；可用 `tb new NAME --from EXAMPLE` 创建"
            "（tb new 会自动建立 SDK 链接）。"
        )
    for name in names:
        project = get_project(cfg, name)
        print(f"[setup] 工程：{project.name}")
        for message in ensure_sdk_links(cfg, project):
            print(f"[setup] {message}")
    print(f"[setup] {ensure_pack_link(cfg)}")
    print("[setup] 完成，接下来可运行 tb build。")
    return 0


def _cmd_new(cfg: Config, argv: list[str]) -> int:
    parser = argparse.ArgumentParser(
        prog="tb new",
        description="从 SDK 示例复制并适配为工作区工程。",
    )
    parser.add_argument("name", help="新工程名（必须唯一）")
    parser.add_argument(
        "--from",
        dest="example",
        default="Titan_template",
        metavar="EXAMPLE",
        help="SDK project/ 下的示例名，默认 Titan_template；可用 tb list --sdk 查看",
    )
    parser.add_argument(
        "--no-vscode", action="store_true", help="不生成 VS Code 配置"
    )
    args = parser.parse_args(argv)
    validate_project_name(args.name)
    require_sdk(cfg)
    destination = projects_dir(cfg) / args.name
    if destination.exists():
        raise ToolkitError(f"目标已存在：{destination}")
    source = resolve_source_example(cfg, args.example)
    print(f"[new] 复制示例：{source}")
    print(f"[new] 目标工程：{destination}")
    copy_example(source, destination)
    applied, unresolved = adapt_build_files(destination)
    for message in applied:
        print(f"[new] 已适配：{message}")
    for message in unresolved:
        eprint(f"[new] 警告：{message}")

    project = Project(name=args.name, path=destination)
    for message in ensure_sdk_links(cfg, project):
        print(f"[new] {message}")
    if not args.no_vscode:
        names = project_names(cfg)
        _, root_message = generate_root(cfg, names)
        print(f"[new] {root_message}")
        _, project_message = generate_project(cfg, args.name)
        print(f"[new] {project_message}")

    print("[new] 下一步：")
    print(f"  tb build -p {args.name}")
    if unresolved:
        eprint("[new] 仍有未适配项，请先检查上文警告再构建。")
        return 1
    return 0


def _project_rows(cfg: Config) -> list[dict[str, str]]:
    rows: list[dict[str, str]] = []
    for name in project_names(cfg):
        project = projects_dir(cfg) / name
        links_ok = not missing_sdk_links(Project(name, project), cfg.sdk_root)
        build = (
            "hex"
            if (project / "rtthread.hex").is_file()
            else "elf"
            if (project / "rtthread.elf").is_file()
            else "-"
        )
        vscode = (
            "ok" if (project / ".vscode" / "tasks.json").is_file() else "-"
        )
        rows.append(
            {
                "name": name,
                "sdk": "ok" if links_ok else "missing",
                "build": build,
                "vscode": vscode,
            }
        )
    return rows


def _cmd_list(cfg: Config, argv: list[str]) -> int:
    parser = argparse.ArgumentParser(
        prog="tb list", description="列出工作区工程或 SDK 示例。"
    )
    parser.add_argument("--sdk", action="store_true", help="同时列出可用 SDK 示例")
    parser.add_argument("--json", action="store_true", help="输出 JSON")
    args = parser.parse_args(argv)
    rows = _project_rows(cfg)
    examples = sdk_project_examples(cfg) if args.sdk else []
    if args.json:
        print(
            json.dumps(
                {"projects": rows, "sdk_examples": examples}, ensure_ascii=False, indent=2
            )
        )
        return 0
    if rows:
        keys = ("name", "sdk", "build", "vscode")
        headers = ("PROJECT", "SDK", "BUILD", "VSCODE")
        widths = [
            max([len(header)] + [len(row[key]) for row in rows])
            for header, key in zip(headers, keys)
        ]
        print("  ".join(header.ljust(width) for header, width in zip(headers, widths)))
        for row in rows:
            print(
                "  ".join(
                    row[key].ljust(width) for key, width in zip(keys, widths)
                )
            )
    else:
        print("工作区没有工程；用 tb new NAME --from EXAMPLE 创建。")
    if args.sdk:
        print("\nSDK 示例（可用 tb new NAME --from <示例>）:")
        if examples:
            for example in examples:
                print(f"  {example}")
        else:
            print("  （未找到 SDK_ROOT 或 SDK 中没有示例）")
    return 0


def _cmd_targets(cfg: Config, argv: list[str]) -> int:
    parser = argparse.ArgumentParser(
        prog="tb targets", description="显示允许的 pyOCD 目标与 pack 支持情况。"
    )
    parser.parse_args(argv)
    print(f"硬件固定支持：{', '.join(SUPPORTED_TARGETS)}（配置不能扩大）")
    if cfg.ignored_targets:
        eprint(
            "[targets] ALLOWED_TARGETS 中以下目标不受支持，已忽略："
            + ", ".join(cfg.ignored_targets)
        )
    print(f"当前允许的目标：{describe_allowed(cfg)}")
    pack = cfg.pyocd_pack
    print(f"CMSIS-Pack：{pack}")
    if not cfg.allowed_targets:
        eprint("[targets] ALLOWED_TARGETS 没有启用任何受支持的目标。")
        return 1
    if pack is None or not pack.is_file():
        eprint("[targets] 找不到 pack；请检查 config/local.env 的 PYOCD_PACK。")
        return 1
    try:
        present = pack_has_targets(pack, cfg.allowed_targets)
    except ToolkitError as exc:
        eprint(f"[targets] {exc}")
        return 1
    for target, found in present.items():
        print(f"  [{'OK' if found else 'MISSING'}] {target}")
    return 0 if all(present.values()) and present else 1


def _classify_flash_tokens(
    cfg: Config, tokens: list[str], project: str | None, firmware: str | None
) -> tuple[str | None, str | None]:
    for token in tokens:
        if _looks_like_project(cfg, token):
            if project is not None:
                raise ToolkitError(f"只能指定一个工程，多出：{token}")
            project = token
            continue
        candidate = Path(token).expanduser()
        looks_like_firmware = candidate.suffix.lower() in {
            ".hex",
            ".elf",
            ".bin",
        } or candidate.is_file()
        if looks_like_firmware:
            if firmware is not None:
                raise ToolkitError(f"只能指定一个固件文件，多出：{token}")
            firmware = token
            continue
        if project is None:
            project = token
        else:
            raise ToolkitError(f"无法识别的参数：{token}")
    return project, firmware


def _cmd_flash(cfg: Config, argv: list[str]) -> int:
    parser = argparse.ArgumentParser(
        prog="tb flash",
        description=(
            "安全烧录。--target 必填且无默认值；只接受 TitanBoard RA4M2 探针，"
            "多探针时必须用 --probe 指定。"
        ),
        epilog="示例：tb flash -p Titan_basic_blink_led --target r7ka8p1kf",
    )
    parser.add_argument("-p", "--project", metavar="NAME")
    parser.add_argument(
        "--target",
        required=True,
        metavar="TARGET",
        help="必填，无默认值；仅允许 r7ka8p1jf 或 r7ka8p1kf",
    )
    parser.add_argument("--firmware", metavar="FILE", help="固件文件；缺省为工程 rtthread.hex/.elf")
    parser.add_argument(
        "--probe",
        metavar="UNIQUE_ID",
        help="TitanBoard RA4M2 探针的 Unique ID；连接多块板时必须指定",
    )
    parser.add_argument(
        "--keepalive",
        action="store_true",
        help="操作前临时在后台打开虚拟串口以保持探针在线；操作结束后关闭",
    )
    parser.add_argument(
        "--keepalive-timeout",
        type=_positive_float,
        default=30.0,
        metavar="SECONDS",
        help="--keepalive 等待串口出现的最长秒数，默认 30",
    )
    parser.add_argument("args", nargs="*", metavar="[PROJECT] [FIRMWARE]")
    args = parser.parse_args(argv)
    if not validate_target(cfg, args.target):
        raise ToolkitError(
            f"不允许的目标 '{args.target}'，仅支持 {describe_allowed(cfg)}。"
            "请查看芯片丝印确认是 JF 还是 KF。"
        )
    project_value, firmware_value = _classify_flash_tokens(
        cfg, args.args, args.project, args.firmware
    )
    project = _resolve_project(cfg, project_value)
    if firmware_value is None:
        for name in ("rtthread.hex", "rtthread.elf"):
            candidate = project.path / name
            if candidate.is_file():
                firmware_value = str(candidate)
                break
        if firmware_value is None:
            raise ToolkitError(
                f"未找到固件（{project.path}/rtthread.hex 或 .elf），请先运行 tb build。"
            )
    firmware = Path(firmware_value).expanduser()
    if not firmware.is_absolute():
        firmware = Path.cwd() / firmware
    firmware = firmware.resolve()
    if not firmware.is_file():
        raise ToolkitError(f"固件文件不存在：{firmware}")
    pyocd = find_tool(cfg.tool_roots, "pyocd")
    if pyocd is None:
        raise ToolkitError("未找到 pyocd。请安装到工作区 .venv 或 PATH。")
    pack = cfg.pyocd_pack
    if pack is None or not pack.is_file():
        raise ToolkitError(f"找不到 CMSIS-Pack：{pack}")
    digest = hashlib.sha256(firmware.read_bytes()).hexdigest()

    with keep_serial_open(
        cfg, args.keepalive, args.keepalive_timeout, args.probe
    ):
        ok, probes, output = get_probes(pyocd)
        if not ok:
            raise ToolkitError(
                "无法列出 pyOCD 探针；未执行任何烧录操作："
                + (output.strip().splitlines()[0] if output.strip() else "pyocd list 失败")
            )
        probe = select_titan_probe(probes, args.probe)
        command = flash_command(
            pyocd,
            pack.resolve(),
            args.target,
            probe.unique_id,
            firmware,
        )
        print(f"[flash] 工程：{project.name}")
        print(f"[flash] 目标：{args.target}")
        print(f"[flash] 探针：{probe.label()}")
        print(f"[flash] pack：{pack}")
        print(f"[flash] 固件：{firmware}")
        print(f"[flash] SHA-256：{digest}")
        print(f"[flash] 命令：{format_command(command)}")
        result = subprocess.call(command)
        if result == 0:
            print("[flash] 完成（pyOCD 退出码 0）。")
        else:
            eprint(f"[flash] pyOCD 退出码 {result}。")
        return result


def _cmd_debug(cfg: Config, argv: list[str]) -> int:
    head, tail = _split_double_dash(argv)
    parser = argparse.ArgumentParser(
        prog="tb debug",
        description=(
            "启动 pyOCD GDB server。--target 必填且无默认值；只接受 TitanBoard RA4M2 探针。"
            "pyOCD 配置文件与 pyocd_user.py 被忽略。"
        ),
        epilog=(
            "pyOCD 参数必须放在 -- 之后，且仅限安全白名单；"
            "例如：tb debug --target T -- --connect attach --port 3334"
        ),
    )
    parser.add_argument("-p", "--project", metavar="NAME")
    parser.add_argument(
        "project_positional", nargs="?", metavar="PROJECT", help="工程名；也可用 -p"
    )
    parser.add_argument(
        "--target",
        required=True,
        metavar="TARGET",
        help="必填，无默认值；仅允许 r7ka8p1jf 或 r7ka8p1kf",
    )
    parser.add_argument(
        "--probe",
        metavar="UNIQUE_ID",
        help="TitanBoard RA4M2 探针的 Unique ID；连接多块板时必须指定",
    )
    parser.add_argument(
        "--keepalive",
        action="store_true",
        help="操作前确保有已识别的串口保活进程；必要时启动托管保活",
    )
    parser.add_argument(
        "--keepalive-timeout",
        type=_positive_float,
        default=30.0,
        metavar="SECONDS",
        help="--keepalive 等待串口出现的最长秒数，默认 30",
    )
    args = parser.parse_args(head)
    if args.project and args.project_positional:
        raise ToolkitError("工程只能用 -p 或位置参数指定一次。")
    if not validate_target(cfg, args.target):
        raise ToolkitError(
            f"不允许的目标 '{args.target}'，仅支持 {describe_allowed(cfg)}。"
            "请查看芯片丝印确认是 JF 还是 KF。"
        )
    validate_gdbserver_args(tail)
    project = _resolve_project(cfg, args.project or args.project_positional)
    pyocd = find_tool(cfg.tool_roots, "pyocd")
    if pyocd is None:
        raise ToolkitError("未找到 pyocd。请安装到工作区 .venv 或 PATH。")
    pack = cfg.pyocd_pack
    if pack is None or not pack.is_file():
        raise ToolkitError(f"找不到 CMSIS-Pack：{pack}")
    with keep_serial_open(
        cfg, args.keepalive, args.keepalive_timeout, args.probe
    ):
        ok, probes, output = get_probes(pyocd)
        if not ok:
            raise ToolkitError(
                "无法列出 pyOCD 探针；未启动调试服务："
                + (output.strip().splitlines()[0] if output.strip() else "pyocd list 失败")
            )
        probe = select_titan_probe(probes, args.probe)
        command = gdbserver_command(
            pyocd,
            pack.resolve(),
            args.target,
            probe.unique_id,
            tail,
        )
        print(f"[debug] 工程：{project.name}")
        print(f"[debug] 目标：{args.target}")
        print(f"[debug] 探针：{probe.label()}")
        print(f"[debug] 命令：{format_command(command)}")
        print(
            "[debug] GDB server 默认监听 localhost:3333；"
            "可用 -- --port N、-- --connect attach 等 pyOCD 参数覆盖。Ctrl-C 结束。"
        )
        return subprocess.call(command)


def _cmd_serial(cfg: Config, argv: list[str]) -> int:
    parser = argparse.ArgumentParser(
        prog="tb serial",
        description="打开 RA4M2 虚拟串口（读写，115200 8N1），可记录日志并保持探针在线。",
        epilog="退出键：Ctrl-]。普通按键（包括 Ctrl-C）会发送给目标。",
    )
    parser.add_argument("--port", metavar="DEV", help="显式串口设备；缺省按 USB 045b:201f 自动定位")
    parser.add_argument("--baud", type=_positive_int, default=115200, metavar="N")
    parser.add_argument("--log", type=Path, metavar="FILE", help="把收到的原始字节追加到日志")
    parser.add_argument("--duration", type=_positive_float, metavar="SECONDS")
    parser.add_argument("--wait-timeout", type=_positive_float, metavar="SECONDS")
    parser.add_argument(
        "--probe",
        metavar="UID",
        help="选择与该 CMSIS-DAP 探针 UID 对应的串口（多板时使用）",
    )
    parser.add_argument(
        "--no-stdin", action="store_true", help="不转发标准输入（只显示/记录串口输出）"
    )
    parser.add_argument(
        "--send",
        action="append",
        default=[],
        metavar="TEXT",
        help="打开后发送一行文本（自动追加 CRLF），可重复",
    )
    args = parser.parse_args(argv)
    return run_serial_monitor(
        port=args.port,
        baud=args.baud,
        log=args.log,
        duration=args.duration,
        wait_timeout=args.wait_timeout,
        use_stdin=not args.no_stdin,
        send=args.send,
        probe_uid=args.probe,
    )


def _cmd_hold(cfg: Config, argv: list[str]) -> int:
    parser = argparse.ArgumentParser(
        prog="tb hold", description="仅打开并保持 RA4M2 虚拟串口（只读），用于探针保活。"
    )
    parser.add_argument("--duration", type=_positive_float, metavar="SECONDS")
    parser.add_argument("--wait-timeout", type=_positive_float, metavar="SECONDS")
    parser.add_argument(
        "--probe",
        metavar="UID",
        help="选择与该 CMSIS-DAP 探针 UID 对应的串口（多板时使用）",
    )
    args = parser.parse_args(argv)
    script = cfg.toolkit_root / "hold-titanboard-serial.py"
    if not script.is_file():
        raise ToolkitError(f"找不到保活脚本：{script}")
    command = [sys.executable, str(script)]
    if args.duration is not None:
        command += ["--duration", f"{args.duration:g}"]
    if args.wait_timeout is not None:
        command += ["--wait-timeout", f"{args.wait_timeout:g}"]
    if args.probe:
        command += ["--probe", args.probe]
    print(f"[hold] 命令：{format_command(command)}")
    return subprocess.call(command, cwd=str(cfg.workspace))


def _cmd_vscode(cfg: Config, argv: list[str]) -> int:
    parser = argparse.ArgumentParser(
        prog="tb vscode", description="生成受工具链管理的 VS Code 任务与启动配置。"
    )
    parser.add_argument("projects", nargs="*", metavar="PROJECT")
    parser.add_argument(
        "--force", action="store_true", help="覆盖没有工具链标记的现有配置"
    )
    args = parser.parse_args(argv)
    names = args.projects or project_names(cfg)
    for name in names:
        get_project(cfg, name)
    all_names = project_names(cfg)
    _, message = generate_root(cfg, all_names, force=args.force)
    print(f"[vscode] {message}")
    for name in names:
        _, message = generate_project(cfg, name, force=args.force)
        print(f"[vscode] {message}")
    return 0


def _cmd_selftest(cfg: Config, argv: list[str]) -> int:
    parser = argparse.ArgumentParser(prog="tb selftest", description="运行工具链自测。")
    parser.parse_args(argv)
    script = cfg.toolkit_root / "tests" / "run-tests.sh"
    if not script.is_file():
        raise ToolkitError(f"找不到自测脚本：{script}")
    print(f"[selftest] {script}")
    return subprocess.call(["/bin/bash", str(script)], cwd=str(cfg.toolkit_root))


def _cmd_doctor(cfg: Config, argv: list[str]) -> int:
    parser = argparse.ArgumentParser(
        prog="tb doctor", description="检查主机、工具链、SDK、pack、探针与串口。"
    )
    parser.add_argument("--json", action="store_true")
    parser.add_argument("--no-probe", action="store_true", help="跳过探针检测")
    args = parser.parse_args(argv)
    return run_doctor(cfg, include_probe=not args.no_probe, as_json=args.json)


COMMANDS = {
    "doctor": _cmd_doctor,
    "list": _cmd_list,
    "targets": _cmd_targets,
    "setup": _cmd_setup,
    "new": _cmd_new,
    "build": _cmd_build,
    "clean": _cmd_clean,
    "flash": _cmd_flash,
    "debug": _cmd_debug,
    "serial": _cmd_serial,
    "hold": _cmd_hold,
    "vscode": _cmd_vscode,
    "selftest": _cmd_selftest,
}


def main(argv: list[str] | None = None) -> int:
    arguments = list(sys.argv[1:] if argv is None else argv)
    # Keep tool output and child-process output in a stable order when piped.
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            try:
                stream.reconfigure(line_buffering=True)
            except (ValueError, OSError):
                pass
    if not arguments or arguments[0] in ("-h", "--help", "help"):
        print(GENERAL_HELP)
        return 0 if arguments else 2
    if arguments[0] in ("-V", "--version"):
        print(f"tb {__version__}")
        return 0
    command = arguments[0]
    handler = COMMANDS.get(command)
    if handler is None:
        eprint(f"tb: 未知命令 '{command}'。用 tb --help 查看命令列表。")
        return 2
    try:
        cfg = load_config()
        return handler(cfg, arguments[1:])
    except ToolkitError as exc:
        eprint(f"tb: {exc}")
        return 2
    except KeyboardInterrupt:
        eprint("\ntb: 已中止。")
        return 130


if __name__ == "__main__":
    sys.exit(main())
