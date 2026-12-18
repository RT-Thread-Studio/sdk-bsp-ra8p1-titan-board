"""Read-only environment diagnostics for the TitanBoard macOS toolkit."""
from __future__ import annotations

import json
import platform
import re
import sys

from .common import first_line, find_tool, run_capture
from .config import Config
from .hardware import SUPPORTED_TARGETS
from .hygiene import count_text, reference_artifacts
from .ports import PROBE_NAME, scan_probe_serials, serial_holders
from .probe import describe_probes, get_probes, is_titan_probe
from .projects import Project, missing_sdk_links, project_names, projects_dir
from .targets import pack_has_targets


def _scons_version(output: str) -> str:
    match = re.search(r"SCons:\s+v([0-9][^\s,]*)", output)
    return match.group(1) if match else first_line(output)


def gather(cfg: Config, *, include_probe: bool = True) -> list[dict[str, str]]:
    checks: list[dict[str, str]] = []

    def add(name: str, status: str, detail: str) -> None:
        checks.append({"name": name, "status": status, "detail": detail})

    system = platform.system()
    machine = platform.machine()
    if system == "Darwin":
        status = "ok" if machine == "arm64" else "warn"
        add("host", status, f"macOS {platform.mac_ver()[0] or '?'} / {machine}")
    else:
        add("host", "warn", f"{system} / {machine}（本工具链按 Apple Silicon macOS 编写）")

    if sys.version_info >= (3, 9):
        add("python", "ok", f"{sys.version.split()[0]}（{sys.executable}）")
    else:
        add("python", "fail", f"{sys.version.split()[0]}，需要 Python 3.9+")

    local_config = cfg.config_root / "local.env"
    if local_config.is_file():
        add("local config", "ok", f"存在：{local_config}（不纳入 Git）")
    else:
        add(
            "local config",
            "warn",
            f"不存在：{local_config}；请参考 {cfg.config_root / 'local.env.example'}",
        )

    if cfg.sdk_root is None:
        add("SDK_ROOT", "fail", "未配置")
    else:
        missing = [
            name
            for name in ("rt-thread", "libraries")
            if not (cfg.sdk_root / name).is_dir()
        ]
        if missing:
            add("SDK_ROOT", "fail", f"{cfg.sdk_root} 缺少：{', '.join(missing)}")
        else:
            add("SDK_ROOT", "ok", str(cfg.sdk_root))

    supported = ", ".join(SUPPORTED_TARGETS)
    if not cfg.allowed_targets:
        ignored_note = (
            f"；配置中不受支持的目标已忽略：{', '.join(cfg.ignored_targets)}"
            if cfg.ignored_targets
            else ""
        )
        add(
            "targets",
            "fail",
            f"没有启用任何受支持目标（硬件固定支持：{supported}）{ignored_note}",
        )
    elif cfg.ignored_targets:
        add(
            "targets",
            "warn",
            f"ALLOWED_TARGETS 含不受支持的目标，已忽略：{', '.join(cfg.ignored_targets)}"
            f"（硬件固定支持：{supported}）",
        )
    else:
        add(
            "targets",
            "ok",
            f"当前允许：{', '.join(cfg.allowed_targets)}（硬件固定支持：{supported}）",
        )

    gcc = find_tool(cfg.tool_roots, "arm-none-eabi-gcc")
    if gcc:
        try:
            version = first_line(run_capture([gcc, "--version"]).stdout)
        except Exception as exc:  # noqa: BLE001 - diagnostics should continue
            version = f"版本读取失败：{exc}"
        add("arm-none-eabi-gcc", "ok", f"{version}（{gcc.parent}）")
    else:
        add("arm-none-eabi-gcc", "fail", "未找到（.venv/bin、toolchains/、PATH 均未命中）")

    gdb = find_tool(cfg.tool_roots, "arm-none-eabi-gdb")
    if gdb:
        add("arm-none-eabi-gdb", "ok", str(gdb))
    else:
        add("arm-none-eabi-gdb", "warn", "未找到；GDB 调试需要它")

    scons = find_tool(cfg.tool_roots, "scons")
    if scons:
        try:
            output = run_capture([scons, "--version"]).stdout
            add("scons", "ok", f"{_scons_version(output)}（{scons}）")
        except Exception as exc:  # noqa: BLE001
            add("scons", "fail", f"{scons} 无法运行：{exc}")
    else:
        add("scons", "fail", "未找到；请安装到工作区 .venv 或 PATH")

    pyocd = find_tool(cfg.tool_roots, "pyocd")
    if pyocd:
        try:
            version = first_line(run_capture([pyocd, "--version"]).stdout)
            add("pyocd", "ok", f"{version}（{pyocd}）")
        except Exception as exc:  # noqa: BLE001
            add("pyocd", "fail", f"{pyocd} 无法运行：{exc}")
    else:
        add("pyocd", "fail", "未找到；请安装到工作区 .venv 或 PATH")

    pack = cfg.pyocd_pack
    if not cfg.allowed_targets:
        add("CMSIS-Pack", "fail", "没有允许的目标，无法校验 pack")
    elif pack is None:
        add("CMSIS-Pack", "fail", "未配置 PYOCD_PACK")
    elif not pack.is_file():
        add("CMSIS-Pack", "fail", f"文件不存在：{pack}")
    else:
        try:
            present = pack_has_targets(pack, cfg.allowed_targets)
            missing = [target for target, found in present.items() if not found]
            if missing:
                add("CMSIS-Pack", "fail", f"{pack} 缺少目标：{', '.join(missing)}")
            else:
                add(
                    "CMSIS-Pack",
                    "ok",
                    f"{pack} 包含 {', '.join(cfg.allowed_targets)}",
                )
        except Exception as exc:  # noqa: BLE001
            add("CMSIS-Pack", "fail", str(exc))

    if pack is not None:
        pack_link = cfg.config_root / "packs" / pack.name
        if pack_link.exists():
            add("pack link", "ok", str(pack_link))
        elif pack_link.is_symlink():
            add(
                "pack link",
                "warn",
                f"链接已失效：{pack_link}；运行 tb setup 重建。",
            )
        else:
            add(
                "pack link",
                "warn",
                f"不存在：{pack_link}，VS Code 启动配置会找不到 pack；运行 tb setup。",
            )

    if cfg.sdk_root is not None and cfg.sdk_root.is_dir():
        polluting = reference_artifacts(cfg.sdk_root)
        if polluting:
            add(
                "reference hygiene",
                "fail",
                f"SDK 参考目录中存在构建产物（{len(polluting)} 个）："
                f"{count_text(polluting)}；这些文件应由工程 build/ 生成。"
                "请确认来源后清理，并检查该工程 SConstruct 是否已适配 variant_dir。",
            )
        else:
            add("reference hygiene", "ok", "SDK 参考目录中没有 .o/.d/.a 构建产物")

    names = project_names(cfg)
    if names:
        add("projects", "ok", f"{len(names)} 个：{', '.join(names)}")
        missing_links: list[str] = []
        for name in names:
            project = Project(name, projects_dir(cfg) / name)
            missing_links.extend(
                f"{name}/{link}" for link in missing_sdk_links(project, cfg.sdk_root)
            )
        if missing_links:
            add(
                "SDK links",
                "warn",
                f"缺失/失效/指向错误：{', '.join(missing_links)}；运行 tb setup",
            )
        else:
            add("SDK links", "ok", "所有工程的 rt-thread/ 与 libraries/ 已就绪")
    else:
        add("projects", "warn", f"{cfg.projects_subdir}/ 下没有工程；可用 tb new NAME 创建")

    if (cfg.workspace / ".vscode" / "tasks.json").is_file():
        add("VS Code", "ok", "根 .vscode/tasks.json 存在")
    else:
        add("VS Code", "warn", "根 .vscode 未生成；运行 tb vscode")

    probes_serial, port_error = scan_probe_serials()
    if port_error:
        add("serial", "warn", f"串口定位失败：{port_error}")
    elif probes_serial:
        held = []
        for entry in probes_serial:
            pids = serial_holders(entry.port)
            label = entry.port
            if entry.unique_id:
                label += f" [{entry.unique_id}]"
            label += f"（PID {', '.join(pids)}）" if pids else "（未被进程占用）"
            held.append(label)
        add("serial", "ok", "；".join(held))
    else:
        add(
            "serial",
            "warn",
            "未发现 RA4M2 虚拟串口；连接 USB-DBG 后试 tb serial",
        )

    if include_probe:
        if pyocd:
            ok, probes, output = get_probes(pyocd)
            if not ok:
                add("probe", "warn", "pyocd list 失败：" + (first_line(output) or "未知错误"))
            elif not probes:
                add(
                    "probe",
                    "warn",
                    "未检测到 CMSIS-DAP 探针；先运行 tb serial 或 tb hold，"
                    "再插拔 USB-DBG。",
                )
            else:
                titan = [probe for probe in probes if is_titan_probe(probe)]
                if not titan:
                    add(
                        "probe",
                        "warn",
                        f"检测到 {len(probes)} 个探针，但没有 TitanBoard 的 {PROBE_NAME}："
                        f"{describe_probes(probes)}（不会用于烧录/调试）",
                    )
                elif len(titan) > 1:
                    add(
                        "probe",
                        "warn",
                        f"检测到多个 TitanBoard {PROBE_NAME} 探针，"
                        f"烧录/调试需 --probe 指定：{describe_probes(titan)}",
                    )
                else:
                    add("probe", "ok", titan[0].label())
        else:
            add("probe", "warn", "缺少 pyocd，无法检测探针")

    return checks


def run(cfg: Config, *, include_probe: bool = True, as_json: bool = False) -> int:
    checks = gather(cfg, include_probe=include_probe)
    if as_json:
        print(
            json.dumps(
                {
                    "workspace": str(cfg.workspace),
                    "sdk_root": str(cfg.sdk_root) if cfg.sdk_root else None,
                    "pyocd_pack": str(cfg.pyocd_pack) if cfg.pyocd_pack else None,
                    "allowed_targets": list(cfg.allowed_targets),
                    "checks": checks,
                },
                ensure_ascii=False,
                indent=2,
            )
        )
    else:
        labels = {"ok": "[ OK ]", "warn": "[WARN]", "fail": "[FAIL]"}
        for check in checks:
            print(f"{labels[check['status']]} {check['name']}: {check['detail']}")
        counts = {key: sum(1 for c in checks if c["status"] == key) for key in labels}
        print(
            f"\n合计：{counts['ok']} 通过，{counts['warn']} 警告，{counts['fail']} 失败"
        )
        if counts["fail"]:
            print("存在失败项；请先修复，再尝试构建/烧录。")
        elif counts["warn"]:
            print("核心环境可用；警告项按需处理（探针检测需开发板已连接并保活）。")
        else:
            print("环境检查全部通过。")
    return 1 if any(check["status"] == "fail" for check in checks) else 0
