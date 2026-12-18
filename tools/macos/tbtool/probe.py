"""Probe listing, TitanBoard identity selection, and probe helpers."""
from __future__ import annotations

import re
import subprocess
from dataclasses import dataclass
from pathlib import Path

from .common import ToolkitError
from .ports import PROBE_NAME
from .pyocd_runner import NOOP_SCRIPT


@dataclass(frozen=True)
class ProbeInfo:
    index: int
    description: str
    unique_id: str
    target: str = ""

    def label(self) -> str:
        return f"{self.description} [{self.unique_id}]"


def _parse_row(line: str) -> ProbeInfo | None:
    stripped = line.strip()
    if not stripped or stripped.startswith("#"):
        return None
    if set(stripped) <= set("- "):
        return None
    if stripped.startswith("|"):
        cells = [cell.strip() for cell in stripped.strip("|").split("|")]
        if len(cells) < 3 or not cells[0].isdigit():
            return None
        try:
            return ProbeInfo(int(cells[0]), cells[1], cells[2], cells[3] if len(cells) > 3 else "")
        except ValueError:
            return None
    match = re.match(r"^(\d+)\s+(.*)$", stripped)
    if not match:
        return None
    parts = [part.strip() for part in re.split(r"\s{2,}", match.group(2)) if part.strip()]
    if len(parts) < 2:
        return None
    index = int(match.group(1))
    description, unique_id = parts[0], parts[1]
    target = parts[2] if len(parts) > 2 else ""
    return ProbeInfo(index, description, unique_id, target)


def parse_probes(output: str) -> list[ProbeInfo]:
    """Parse `pyocd list --probes` output into structured rows."""
    probes: list[ProbeInfo] = []
    for line in output.splitlines():
        parsed = _parse_row(line)
        if parsed is not None:
            probes.append(parsed)
    return probes


def is_titan_probe(probe: ProbeInfo) -> bool:
    return PROBE_NAME.lower() in probe.description.lower()


def describe_probes(probes: list[ProbeInfo]) -> str:
    if not probes:
        return "（无）"
    return "；".join(probe.label() for probe in probes)


def select_titan_probe(
    probes: list[ProbeInfo], requested_id: str | None = None
) -> ProbeInfo:
    """Select exactly one RA4M2 CMSIS-DAP probe; never fall back to another probe."""
    if requested_id:
        matches = [
            probe
            for probe in probes
            if probe.unique_id.casefold() == requested_id.casefold()
        ]
        if not matches:
            raise ToolkitError(
                f"未找到 --probe 指定 Unique ID 的探针：{requested_id}。"
                f"当前探针：{describe_probes(probes)}"
            )
        chosen = matches[0]
        if not is_titan_probe(chosen):
            raise ToolkitError(
                f"探针 {chosen.label()} 不是 TitanBoard 的 {PROBE_NAME}；"
                "工具链不会使用它进行烧录/调试。"
            )
        return chosen

    candidates = [probe for probe in probes if is_titan_probe(probe)]
    if not candidates:
        if probes:
            raise ToolkitError(
                f"检测到的 pyOCD 探针中没有 TitanBoard 的 {PROBE_NAME}："
                f"{describe_probes(probes)}。未执行烧录/调试。"
            )
        raise ToolkitError(
            "未检测到任何 pyOCD 探针（pyocd list 无数据行）；未执行烧录/调试。"
            "请先运行 tb serial 或 tb hold，再插入 USB-DBG。"
        )
    if len(candidates) > 1:
        ids = "、".join(probe.unique_id for probe in candidates)
        raise ToolkitError(
            f"检测到多个 TitanBoard {PROBE_NAME} 探针，请用 --probe 指定 Unique ID：{ids}"
        )
    return candidates[0]


def list_probes(pyocd: Path) -> tuple[bool, str]:
    """Run a color-free `pyocd list` that ignores local config/user scripts."""
    command = [
        str(pyocd),
        "list",
        "--no-config",
        "--color",
        "never",
        "--script",
        str(NOOP_SCRIPT),
        "--probes",
    ]
    try:
        process = subprocess.run(
            command,
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            text=True,
            errors="replace",
            timeout=30,
        )
    except (OSError, subprocess.TimeoutExpired) as exc:
        return False, str(exc)
    return process.returncode == 0, process.stdout


def get_probes(pyocd: Path) -> tuple[bool, list[ProbeInfo], str]:
    ok, output = list_probes(pyocd)
    return ok, parse_probes(output) if ok else [], output
