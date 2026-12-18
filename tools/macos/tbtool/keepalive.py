"""Optional background serial keepalive for a single flash/debug operation."""
from __future__ import annotations

import re
import subprocess
import sys
import threading
import time
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path

from .common import ToolkitError
from .config import Config
from .ports import (
    needs_explicit_port,
    scan_probe_serials,
    select_port,
    serial_holders,
)


@dataclass(frozen=True)
class SerialHolderInfo:
    port: str
    pid: str
    command: str
    kind: str


def _process_command(pid: str) -> str:
    try:
        output = subprocess.check_output(
            ["ps", "-p", pid, "-o", "command="], timeout=2, stderr=subprocess.DEVNULL
        )
    except (subprocess.SubprocessError, OSError):
        return ""
    return output.decode("utf-8", "replace").strip()


def classify_holder_command(command: str) -> str:
    """Identify processes known to keep the board online; everything else is unknown."""
    if "hold-titanboard-serial.py" in command:
        return "hold"
    if re.search(r"tbtool\.cli\s+serial(?:\s|$)", command):
        return "serial"
    if re.search(r"(?:^|[\\/\s])tb\s+serial(?:\s|$)", command):
        return "serial"
    return "unknown"


def _inspect_holders(probe_uid: str | None = None) -> tuple[str | None, list[SerialHolderInfo]]:
    probes, error = scan_probe_serials()
    if error:
        raise ToolkitError(f"无法定位 TitanBoard 串口：{error}")
    port, error = select_port(probes, probe_uid)
    if error:
        if needs_explicit_port(error):
            raise ToolkitError(
                f"无法确定 TitanBoard 串口：{error} "
                "请改用 `tb serial --port <DEV>` 指定串口，或修复探针的 USB 序列号。"
            )
        raise ToolkitError(f"无法确定 TitanBoard 串口：{error}")
    holders: list[SerialHolderInfo] = []
    if port is not None:
        for pid in serial_holders(port):
            command = _process_command(pid)
            holders.append(
                SerialHolderInfo(
                    port=port,
                    pid=pid,
                    command=command,
                    kind=classify_holder_command(command),
                )
            )
    return port, holders


def _recognized(holders: list[SerialHolderInfo]) -> list[SerialHolderInfo]:
    return [holder for holder in holders if holder.kind in ("hold", "serial")]


def _describe_holders(holders: list[SerialHolderInfo]) -> str:
    return "；".join(
        f"PID {holder.pid}（{holder.command or '命令未知'}）" for holder in holders
    )


def _terminate(process: subprocess.Popen[str]) -> None:
    if process.poll() is None:
        process.terminate()
        try:
            process.wait(timeout=3)
        except subprocess.TimeoutExpired:
            process.kill()
            process.wait(timeout=3)
    if process.stderr is not None:
        process.stderr.close()


def _spawn_hold(
    cfg: Config, script: Path, timeout: float, probe_uid: str | None
) -> subprocess.Popen[str]:
    command = [sys.executable, str(script), "--wait-timeout", f"{timeout:g}"]
    if probe_uid:
        command += ["--probe", probe_uid]
    return subprocess.Popen(
        command,
        cwd=str(cfg.workspace),
        stdout=subprocess.DEVNULL,
        stderr=subprocess.PIPE,
        text=True,
    )


def _wait_until_open(
    process: subprocess.Popen[str], timeout: float, probe_uid: str | None
) -> str:
    deadline = time.monotonic() + timeout + 3.0
    last_error: str | None = None
    while time.monotonic() < deadline:
        if process.poll() is not None:
            break
        try:
            port, holders = _inspect_holders(probe_uid)
        except ToolkitError as exc:
            message = str(exc)
            if message != last_error:
                print(f"[keepalive] {message}", flush=True)
                last_error = message
            port, holders = None, []
        else:
            last_error = None
        if port is not None:
            if any(holder.pid == str(process.pid) for holder in holders):
                return port
        time.sleep(0.2)
    detail = ""
    if process.poll() is not None:
        _, stderr = process.communicate()
        detail = (stderr or "").strip()
    raise ToolkitError(
        "启用 --keepalive 后仍未成功打开虚拟串口"
        + (f"：{detail}" if detail else f"（等待超时 {timeout:g}s）")
    )


@contextmanager
def keep_serial_open(
    cfg: Config, enabled: bool, timeout: float, probe_uid: str | None = None
):
    """Ensure a recognized serial holder during an operation; optionally manage one."""
    if not enabled:
        yield False
        return
    script = cfg.toolkit_root / "hold-titanboard-serial.py"
    if not script.is_file():
        raise ToolkitError(f"找不到保活脚本：{script}")

    _port, holders = _inspect_holders(probe_uid)
    recognized = _recognized(holders)
    unknown = [holder for holder in holders if holder.kind == "unknown"]
    if unknown and not recognized:
        raise ToolkitError(
            "串口被未知进程占用，无法确认它能否保持探针在线："
            f"{_describe_holders(unknown)}。请关闭该进程，或改用 tb serial / tb hold。"
        )

    managed: dict[str, subprocess.Popen[str] | None] = {"proc": None}
    lock = threading.Lock()
    reused_external = bool(recognized)
    if reused_external:
        print(
            f"[keepalive] 串口 {recognized[0].port} 已由已识别的保活进程占用"
            f"（{_describe_holders(recognized)}），复用并持续检查。",
            flush=True,
        )
        if unknown:
            print(
                f"[keepalive] 另有未知进程占用串口（{_describe_holders(unknown)}）；"
                "本次操作依赖已识别保活进程，不会依赖未知进程。",
                flush=True,
            )
    else:
        with lock:
            managed["proc"] = _spawn_hold(cfg, script, timeout, probe_uid)
        print(
            f"[keepalive] 等待 TitanBoard 虚拟串口（最长 {timeout:g}s）；"
            "如尚未连接，请现在插入 USB-DBG。",
            flush=True,
        )
        try:
            opened_port = _wait_until_open(
                managed["proc"], timeout, probe_uid  # type: ignore[arg-type]
            )
        except Exception:
            if managed["proc"] is not None:
                _terminate(managed["proc"])
                managed["proc"] = None
            raise
        print(
            f"[keepalive] 已在后台打开 {opened_port}（PID {managed['proc'].pid}），"
            "操作结束后自动关闭。",
            flush=True,
        )

    stop_event = threading.Event()
    last_loss_notice = {"shown": False}

    def watcher() -> None:
        # Confirm continuously that a recognized holder exists. If an external
        # keepalive exits (or our managed one dies), try once to take over.
        recovery_attempted = False
        last_error: str | None = None
        while not stop_event.wait(1.0):
            try:
                _, current = _inspect_holders(probe_uid)
            except ToolkitError as exc:
                message = str(exc)
                if message != last_error:
                    print(f"[keepalive] 状态检查失败：{message}", flush=True)
                    last_error = message
                continue
            last_error = None
            if _recognized(current):
                last_loss_notice["shown"] = False
                continue
            if stop_event.is_set():
                return
            with lock:
                process = managed["proc"]
            if process is not None and process.poll() is None:
                continue
            if not recovery_attempted:
                recovery_attempted = True
                print(
                    "[keepalive] 检测到已识别的串口保活进程消失，尝试启动托管保活。",
                    flush=True,
                )
                try:
                    with lock:
                        managed["proc"] = _spawn_hold(cfg, script, timeout, probe_uid)
                except OSError as exc:
                    print(f"[keepalive] 无法启动托管保活：{exc}", flush=True)
                continue
            if not last_loss_notice["shown"]:
                print(
                    "[keepalive] 警告：已无已识别保活进程，探针可能掉线；"
                    "请保持 tb serial / tb hold 运行。",
                    flush=True,
                )
                last_loss_notice["shown"] = True

    thread = threading.Thread(target=watcher, name="tb-keepalive-watch", daemon=True)
    thread.start()
    try:
        yield True
    finally:
        stop_event.set()
        thread.join(timeout=5)
        with lock:
            process = managed["proc"]
            managed["proc"] = None
        if process is not None:
            _terminate(process)
