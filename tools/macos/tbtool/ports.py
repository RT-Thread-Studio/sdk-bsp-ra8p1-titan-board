"""Locate the RA4M2 CMSIS-DAP virtual serial port on macOS."""
from __future__ import annotations

import plistlib
import re
import shutil
import subprocess
from dataclasses import dataclass

PROBE_NAME = "RA4M2 CMSIS-DAP Probe"
VID, PID = 0x045B, 0x201F
DEVICE_RE = re.compile(r"/dev/cu\.usbmodem[A-Za-z0-9._-]+\Z")
_IOREG = ["/usr/sbin/ioreg", "-a", "-r", "-n", PROBE_NAME, "-l", "-w0"]


@dataclass(frozen=True)
class ProbeSerial:
    unique_id: str
    port: str


_NO_SERIAL_MARKER = "没有 USB 序列号"


def needs_explicit_port(error: str | None) -> bool:
    """True when a --probe UID cannot be confirmed due to a missing USB serial."""
    return bool(error and _NO_SERIAL_MARKER in error)


def _walk(node: dict):
    stack = [node]
    while stack:
        current = stack.pop()
        if not isinstance(current, dict):
            continue
        yield current
        stack.extend(current.get("IORegistryEntryChildren", []) or [])


def _probe_serial(node: dict) -> str:
    for key in ("USB Serial Number", "kUSBSerialNumberString"):
        value = node.get(key)
        if isinstance(value, str) and value:
            return value
    for child in _walk(node):
        for key in ("USB Serial Number", "kUSBSerialNumberString"):
            value = child.get(key)
            if isinstance(value, str) and value:
                return value
    return ""


def _probe_ports(node: dict) -> set[str]:
    ports: set[str] = set()
    for child in _walk(node):
        device = child.get("IOCalloutDevice")
        if isinstance(device, str) and DEVICE_RE.fullmatch(device):
            ports.add(device)
    return ports


def scan_probe_serials() -> tuple[list[ProbeSerial], str | None]:
    """Return all RA4M2 USB serial ports with their USB serial numbers.

    The probe UID reported by pyOCD is the CMSIS-DAP USB serial number, so this
    mapping lets multi-board keepalive/serial select the port for a --probe UID.
    """
    try:
        raw = subprocess.check_output(_IOREG, timeout=2, stderr=subprocess.DEVNULL)
    except (subprocess.SubprocessError, OSError) as exc:
        return [], f"ioreg failed: {exc}"
    if not raw.strip():
        return [], None
    try:
        root = plistlib.loads(raw)
    except (plistlib.InvalidFileException, ValueError) as exc:
        return [], f"plist parse failed: {exc}"
    if not isinstance(root, list):
        return [], "unexpected ioreg plist format"
    roots = [node for node in root if isinstance(node, dict)]
    matched = [r for r in roots if (r.get("idVendor"), r.get("idProduct")) == (VID, PID)]
    if not matched:
        return [], None
    results: set[tuple[str, str]] = set()
    for device in matched:
        serial = _probe_serial(device)
        for port in _probe_ports(device):
            results.add((serial, port))
    probes = [
        ProbeSerial(unique_id=serial, port=port)
        for serial, port in sorted(results, key=lambda item: (item[1], item[0]))
    ]
    return probes, None


def scan_ports():
    """Return (ports, error). Kept for callers that require a unique board port."""
    probes, error = scan_probe_serials()
    if error:
        return [], error
    ports = sorted({probe.port for probe in probes})
    if len(ports) > 1:
        return ports, f"ambiguous: {', '.join(ports)}"
    return ports, None


def select_port(
    probes: list[ProbeSerial], unique_id: str | None = None
) -> tuple[str | None, str | None]:
    """Select the serial port for a probe UID, or the only board when no UID is given."""
    if unique_id:
        wanted = unique_id.casefold()
        matches = sorted(
            {p.port for p in probes if p.unique_id.strip().casefold() == wanted}
        )
        if not matches:
            unknown = sorted(
                {p.port for p in probes if not p.unique_id.strip()}
            )
            if unknown:
                return None, (
                    f"无法确认探针 {unique_id} 对应的串口：未找到匹配的 UID，"
                    f"且检测到没有 USB 序列号的端口：{', '.join(unknown)}。"
                )
            return None, None
        if len(matches) > 1:
            return None, f"ambiguous serial ports for probe {unique_id}: {', '.join(matches)}"
        return matches[0], None
    ports = sorted({probe.port for probe in probes})
    if len(ports) > 1:
        return None, f"ambiguous: {', '.join(ports)}; use --probe <UID>"
    return (ports[0] if ports else None), None


def serial_holders(port: str) -> list[str]:
    """Return PIDs currently holding a serial device (macOS lsof); empty if none/unknown."""
    lsof = shutil.which("lsof")
    if not lsof:
        return []
    try:
        output = subprocess.check_output(
            [lsof, "-t", port], timeout=2, stderr=subprocess.DEVNULL
        )
    except (subprocess.SubprocessError, OSError):
        return []
    return [line.strip() for line in output.decode("ascii", "replace").splitlines() if line.strip()]
