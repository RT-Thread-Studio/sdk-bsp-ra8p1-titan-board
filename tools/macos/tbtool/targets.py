"""pyOCD target validation and CMSIS-Pack inspection."""
from __future__ import annotations

import re
import zipfile
from pathlib import Path

from .common import ToolkitError
from .config import Config
from .hardware import SUPPORTED_TARGETS


def validate_target(cfg: Config, target: str) -> bool:
    return target in SUPPORTED_TARGETS and target in cfg.allowed_targets


def describe_allowed(cfg: Config) -> str:
    return " 或 ".join(cfg.allowed_targets) or "（未配置）"


_DEVICE_RE = re.compile(r'<device\b[^>]*\bDname="([^"]+)"', re.IGNORECASE)


def pack_device_names(pack: Path) -> set[str]:
    """Read device names from the .pdsc inside a CMSIS-Pack (zip)."""
    if not pack.is_file():
        raise ToolkitError(f"找不到 CMSIS-Pack：{pack}")
    try:
        with zipfile.ZipFile(pack) as archive:
            pdsc_names = [n for n in archive.namelist() if n.lower().endswith(".pdsc")]
            if not pdsc_names:
                raise ToolkitError(f"CMSIS-Pack 中没有 .pdsc：{pack}")
            names: set[str] = set()
            for name in pdsc_names:
                text = archive.read(name).decode("utf-8", "replace")
                names.update(_DEVICE_RE.findall(text))
            return names
    except (zipfile.BadZipFile, OSError) as exc:
        raise ToolkitError(f"无法读取 CMSIS-Pack：{pack}：{exc}") from exc


def pack_has_targets(pack: Path, targets: tuple[str, ...] | list[str]) -> dict[str, bool]:
    names = {name.lower() for name in pack_device_names(pack)}
    return {target: target.lower() in names for target in targets}
