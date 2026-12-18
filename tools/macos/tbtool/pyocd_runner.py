"""Safe pyOCD command construction and gdbserver pass-through validation."""
from __future__ import annotations

import re
from dataclasses import dataclass
from pathlib import Path
from typing import Callable

from .common import ToolkitError

# Always inject these so project-local pyocd.yaml/yml and pyocd_user.py cannot
# alter the target, pack, probe, or config of a toolkit operation.
NOOP_SCRIPT = Path(__file__).resolve().parent.parent / "pyocd_noop.py"


def _nonempty(value: str) -> None:
    if not value:
        raise ToolkitError("参数值不能为空")


def _port(value: str) -> None:
    try:
        number = int(value)
    except ValueError as exc:
        raise ToolkitError(f"端口必须是 1-65535 的整数：{value}") from exc
    if not 1 <= number <= 65535:
        raise ToolkitError(f"端口超出范围 1-65535：{value}")


_FREQUENCY_RE = re.compile(r"^[0-9]+(?:\.[0-9]+)?(?:hz|khz|mhz|k|m)?$", re.I)


def _frequency(value: str) -> None:
    if not _FREQUENCY_RE.fullmatch(value.strip()):
        raise ToolkitError(f"频率格式无效：{value}")


_CORE_RE = re.compile(r"^[0-9]+(?:,[0-9]+)*$")


def _core_list(value: str) -> None:
    if not _CORE_RE.fullmatch(value) or any(int(part) > 255 for part in value.split(",")):
        raise ToolkitError(f"--core 必须是逗号分隔的核心编号：{value}")


_VECTOR_RE = re.compile(r"^(?:all|none|[bcehimpnrsa]+)$", re.I)


def _vector_catch(value: str) -> None:
    if not _VECTOR_RE.fullmatch(value):
        raise ToolkitError(f"--vector-catch 取值无效：{value}")


_LOG_LEVEL_RE = re.compile(r"^[^=]+=(critical|error|warning|info|debug)$", re.I)


def _log_level(value: str) -> None:
    if not _LOG_LEVEL_RE.fullmatch(value):
        raise ToolkitError(f"--log-level 格式无效：{value}")


_CHOICES = {
    "connect": {"halt", "pre-reset", "under-reset", "attach"},
    "erase": {"auto", "chip", "sector"},
    "color": {"always", "auto", "never"},
}


def _connect(value: str) -> None:
    if value not in _CHOICES["connect"]:
        raise ToolkitError(f"--connect 只能取 {', '.join(sorted(_CHOICES['connect']))}")


def _erase(value: str) -> None:
    if value not in _CHOICES["erase"]:
        raise ToolkitError(f"--erase 只能取 {', '.join(sorted(_CHOICES['erase']))}")


def _color(value: str) -> None:
    if value not in _CHOICES["color"]:
        raise ToolkitError(f"--color 只能取 {', '.join(sorted(_CHOICES['color']))}")


@dataclass(frozen=True)
class _OptionSpec:
    takes_value: bool
    validator: Callable[[str], None] | None = None


_FLAG = _OptionSpec(False)


def _value(validator: Callable[[str], None] | None = None) -> _OptionSpec:
    return _OptionSpec(True, validator)


# Only options whose sole effect is connection/serving/debug behavior are
# accepted. Everything that can select a target, pack, probe, config, project
# directory, user script, or arbitrary command is intentionally absent.
_ALLOWED_OPTIONS: dict[str, _OptionSpec] = {
    "-v": _FLAG,
    "--verbose": _FLAG,
    "-q": _FLAG,
    "--quiet": _FLAG,
    "-L": _value(_log_level),
    "--log-level": _value(_log_level),
    "--color": _value(_color),
    "-f": _value(_frequency),
    "--frequency": _value(_frequency),
    "-W": _FLAG,
    "--no-wait": _FLAG,
    "-M": _value(_connect),
    "--connect": _value(_connect),
    "-p": _value(_port),
    "--port": _value(_port),
    "-T": _value(_port),
    "--telnet-port": _value(_port),
    "-R": _value(_port),
    "--probe-server-port": _value(_port),
    "-r": _FLAG,
    "--probe-server": _FLAG,
    "--allow-remote": _FLAG,
    "--persist": _FLAG,
    "--core": _value(_core_list),
    "--elf": _value(_nonempty),
    "-e": _value(_erase),
    "--erase": _value(_erase),
    "--trust-crc": _FLAG,
    "-C": _value(_vector_catch),
    "--vector-catch": _value(_vector_catch),
    "-S": _FLAG,
    "--semihosting": _FLAG,
    "--step-into-interrupts": _FLAG,
    "-bh": _FLAG,
    "--soft-bkpt-as-hard": _FLAG,
    "--reset-run": _FLAG,
}

_BANNED_OPTIONS = {
    "-t": "目标由 tb 的 --target 管理",
    "--target": "目标由 tb 的 --target 管理",
    "--pack": "pack 由 tb 管理",
    "-u": "探针请用 tb 的 --probe 参数选择",
    "--uid": "探针请用 tb 的 --probe 参数选择",
    "--probe": "探针请用 tb 的 --probe 参数选择",
    "--config": "配置文件被禁用；tb 始终注入 --no-config",
    "--no-config": "由 tb 自动注入",
    "--script": "用户脚本被禁用；tb 始终注入空脚本",
    "-j": "project 目录由 tb 管理",
    "--project": "project 目录由 tb 管理",
    "--dir": "project 目录由 tb 管理",
    "-O": "命名选项被禁用",
    "-da": "DAP 参数被禁用",
    "--daparg": "DAP 参数被禁用",
    "--cbuild-run": "cbuild-run 文件会改变目标/pack，禁用",
    "-c": "命令执行被禁用",
    "--command": "命令执行被禁用",
}


def _option_name(token: str) -> tuple[str, str | None]:
    if token.startswith("--") and "=" in token:
        name, value = token.split("=", 1)
        return name, value
    return token, None


def validate_gdbserver_args(argv: list[str]) -> None:
    """Validate pyOCD gdbserver pass-through arguments against a strict allowlist.

    The toolkit owns target, pack, probe, config, project directory, and user
    script. Any attempt to set them through extra arguments is rejected.
    """
    index = 0
    while index < len(argv):
        token = argv[index]
        if token == "--":
            raise ToolkitError("附加参数中不能再包含 --")
        if not token.startswith("-") or token == "-":
            raise ToolkitError(f"不接受的位置参数：{token}")
        name, inline_value = _option_name(token)
        if name in _BANNED_OPTIONS:
            raise ToolkitError(f"不允许的 pyOCD 参数 {name}：{_BANNED_OPTIONS[name]}")
        spec = _ALLOWED_OPTIONS.get(name)
        if spec is None:
            raise ToolkitError(
                f"不允许的 pyOCD 参数 '{token}'。"
                "仅开放安全的调试选项（端口、连接模式、频率、日志等）。"
            )
        if not spec.takes_value:
            if inline_value is not None:
                raise ToolkitError(f"选项 {name} 不接受值：{token}")
            index += 1
            continue
        if inline_value is None:
            index += 1
            if index >= len(argv):
                raise ToolkitError(f"选项 {name} 缺少参数值")
            inline_value = argv[index]
        if spec.validator is not None:
            spec.validator(inline_value)
        index += 1


def _safe_options() -> list[str]:
    if not NOOP_SCRIPT.is_file():
        raise ToolkitError(f"缺少 pyOCD 空脚本：{NOOP_SCRIPT}")
    return ["--no-config", "--script", str(NOOP_SCRIPT)]


def flash_command(
    pyocd: Path,
    pack: Path,
    target: str,
    probe_unique_id: str,
    firmware: Path,
) -> list[str]:
    return [
        str(pyocd),
        "flash",
        *_safe_options(),
        "--pack",
        str(pack),
        "-t",
        target,
        "-u",
        probe_unique_id,
        str(firmware),
    ]


def gdbserver_command(
    pyocd: Path,
    pack: Path,
    target: str,
    probe_unique_id: str,
    extra_args: list[str],
) -> list[str]:
    validate_gdbserver_args(extra_args)
    return [
        str(pyocd),
        "gdbserver",
        *_safe_options(),
        "--pack",
        str(pack),
        "-t",
        target,
        "-u",
        probe_unique_id,
        *extra_args,
    ]
