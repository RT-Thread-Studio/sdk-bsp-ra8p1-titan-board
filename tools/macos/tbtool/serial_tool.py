"""Interactive serial console / optional log capture for the RA4M2 virtual port."""
from __future__ import annotations

import errno
import os
import select
import sys
import termios
import time
import tty
from pathlib import Path

from .common import ToolkitError
from .ports import (
    PID,
    PROBE_NAME,
    VID,
    needs_explicit_port,
    scan_probe_serials,
    select_port,
)

ESCAPE = 0x1D  # Ctrl-]


def _is_ambiguous_error(error: str | None) -> bool:
    """Match the multi-probe ambiguity error produced by ports.select_port()."""
    return bool(error) and "ambiguous" in error.lower()


def _wait_for_port(
    explicit: str | None, wait_timeout: float | None, probe_uid: str | None = None
) -> str:
    if sys.platform != "darwin" and explicit is None:
        raise ToolkitError(
            "自动定位虚拟串口仅支持 macOS；请用 --port 指定串口设备。"
        )
    target = f" probe {probe_uid}" if probe_uid else ""
    print(
        f"[serial] 等待 {PROBE_NAME}{target}（USB {VID:04x}:{PID:04x}）虚拟串口，"
        "请连接 TitanBoard 的 USB-DBG。",
        flush=True,
    )
    deadline = None if wait_timeout is None else time.monotonic() + wait_timeout
    last_message: str | None = None
    while True:
        if explicit is not None:
            ports = [explicit] if Path(explicit).exists() else []
            error = None if ports else f"等待串口设备出现：{explicit}"
        else:
            probes, error = scan_probe_serials()
            port = None
            if error is None:
                port, error = select_port(probes, probe_uid)
            if _is_ambiguous_error(error):
                raise ToolkitError(
                    f"{error} 请用 --probe <UID> 指定探针 UID，"
                    "或用 --port <DEV> 指定串口设备。"
                )
            if needs_explicit_port(error):
                raise ToolkitError(
                    f"{error} 请用 --port <DEV> 指定串口。"
                )
            ports = [port] if port else []
            if not ports and error is None and probe_uid:
                error = f"等待探针 {probe_uid} 的虚拟串口出现"
        # select_port() returns at most one port, so ambiguity/diagnostic
        # errors are handled above and only a single selected port reaches here.
        if len(ports) == 1:
            return ports[0]
        if error and error != last_message:
            print(f"[serial] {error}", file=sys.stderr, flush=True)
            last_message = error
        if deadline is not None and time.monotonic() >= deadline:
            raise ToolkitError("等待 TitanBoard 虚拟串口超时。")
        time.sleep(0.2)


def _configure(fd: int, baud: int) -> None:
    speed = getattr(termios, f"B{baud}", None)
    if speed is None:
        raise ToolkitError(f"不支持的波特率：{baud}")
    attrs = termios.tcgetattr(fd)
    attrs[0] = attrs[1] = attrs[3] = 0
    attrs[2] = (
        (attrs[2] & ~(termios.PARENB | termios.CSTOPB | termios.CSIZE))
        | termios.CS8
        | termios.CREAD
        | termios.CLOCAL
    )
    attrs[4] = attrs[5] = speed
    attrs[6][termios.VMIN] = 0
    attrs[6][termios.VTIME] = 0
    termios.tcsetattr(fd, termios.TCSANOW, attrs)


def _write_all(fd: int, data: bytes) -> None:
    view = memoryview(data)
    while view:
        try:
            written = os.write(fd, view)
        except BlockingIOError:
            select.select([], [fd], [], 1.0)
            continue
        view = view[written:]


def monitor(
    *,
    port: str | None = None,
    baud: int = 115200,
    log: Path | None = None,
    duration: float | None = None,
    wait_timeout: float | None = None,
    use_stdin: bool = True,
    send: list[str] | None = None,
    probe_uid: str | None = None,
) -> int:
    chosen = _wait_for_port(port, wait_timeout, probe_uid)
    fd = -1
    log_handle = None
    stdin_fd: int | None = None
    stdin_original_fd: int | None = None
    stdin_saved = None
    try:
        try:
            fd = os.open(chosen, os.O_RDWR | os.O_NONBLOCK | os.O_NOCTTY)
            _configure(fd, baud)
        except OSError as exc:
            raise ToolkitError(f"无法打开/配置串口 {chosen}：{exc}") from exc
        if log is not None:
            try:
                log_handle = log.open("ab")
            except OSError as exc:
                raise ToolkitError(f"无法打开日志文件 {log}：{exc}") from exc
            print(f"[serial] 日志追加写入：{log}", flush=True)
        print(
            f"[serial] 已打开 {chosen}（读写，{baud} 8N1）。"
            "Ctrl-] 退出；Ctrl-C 等普通按键会发给目标。",
            flush=True,
        )
        opened_at = time.monotonic()

        if use_stdin:
            try:
                stdin_fd = sys.stdin.fileno()
            except (OSError, ValueError):
                stdin_fd = None
            if stdin_fd is not None and sys.stdin.isatty():
                stdin_saved = termios.tcgetattr(stdin_fd)
                stdin_original_fd = stdin_fd
                tty.setraw(stdin_fd)
                # Keep output post-processing so our own and the board's lines
                # do not turn into staircase output on the same terminal.
                raw_attrs = termios.tcgetattr(stdin_fd)
                raw_attrs[1] |= termios.OPOST | getattr(termios, "ONLCR", 0)
                termios.tcsetattr(stdin_fd, termios.TCSANOW, raw_attrs)

        if send:
            time.sleep(0.4)
            for command in send:
                payload = (command.rstrip("\r\n") + "\r\n").encode()
                _write_all(fd, payload)
                print(f"[serial] 发送：{command.rstrip()}", flush=True)

        while True:
            if duration is not None and time.monotonic() - opened_at >= duration:
                print(f"[serial] 已运行 {duration:g}s，关闭。", flush=True)
                return 0
            read_fds = [fd] + ([stdin_fd] if stdin_fd is not None else [])
            try:
                readable, _, _ = select.select(read_fds, [], [], 0.2)
            except InterruptedError:
                continue
            if fd in readable:
                try:
                    data = os.read(fd, 4096)
                except BlockingIOError:
                    data = None
                except OSError as exc:
                    if exc.errno == errno.EIO:
                        data = b""
                    else:
                        raise
                if data == b"":
                    print("[serial] 串口设备已断开。", file=sys.stderr, flush=True)
                    return 1
                if data:
                    if log_handle is not None:
                        log_handle.write(data)
                        log_handle.flush()
                    sys.stdout.buffer.write(data)
                    sys.stdout.buffer.flush()
            if stdin_fd is not None and stdin_fd in readable:
                data = os.read(stdin_fd, 256)
                if not data:
                    stdin_fd = None
                    continue
                if ESCAPE in data:
                    before, _, _ = data.partition(bytes([ESCAPE]))
                    if before:
                        _write_all(fd, before)
                    print("\n[serial] 收到退出键，关闭。", flush=True)
                    return 0
                _write_all(fd, data)
    except KeyboardInterrupt:
        print("\n[serial] 已停止。", flush=True)
        return 130
    finally:
        if stdin_original_fd is not None and stdin_saved is not None:
            try:
                termios.tcsetattr(stdin_original_fd, termios.TCSANOW, stdin_saved)
            except (OSError, termios.error):
                pass
        if log_handle is not None:
            log_handle.close()
        if fd >= 0:
            os.close(fd)
