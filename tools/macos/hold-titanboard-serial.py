#!/usr/bin/env python3
"""Hold the single RA4M2 CMSIS-DAP virtual serial port open with bounded, read-only polling."""
import argparse
import math
import os
import sys
import time

SCRIPT_DIR = os.path.dirname(os.path.abspath(__file__))
if SCRIPT_DIR not in sys.path:
    sys.path.insert(0, SCRIPT_DIR)
sys.dont_write_bytecode = True

from tbtool.ports import (  # noqa: E402
    PID,
    PROBE_NAME,
    VID,
    needs_explicit_port,
    scan_ports,
    scan_probe_serials,
    select_port,
)

POLL = 0.2


def positive_seconds(text):
    value = float(text)
    if not math.isfinite(value) or value <= 0:
        raise argparse.ArgumentTypeError("must be a positive finite number of seconds")
    return value


def main(argv=None):
    parser = argparse.ArgumentParser(description="Hold the RA4M2 CMSIS-DAP serial port open (read-only).")
    parser.add_argument("--duration", type=positive_seconds, metavar="SECONDS",
                        help="exit after this many seconds with the port open")
    parser.add_argument("--wait-timeout", type=positive_seconds, metavar="SECONDS",
                        help="limit how long to wait for the first successful open")
    parser.add_argument("--probe", metavar="UID",
                        help="select the serial port matching this CMSIS-DAP probe unique ID")
    args = parser.parse_args(argv)
    if sys.platform != "darwin":
        parser.error("this script requires macOS")

    wait_until = None if args.wait_timeout is None else time.monotonic() + args.wait_timeout
    fd = None
    port = None
    opened_at = None
    last_message = None
    target = f" probe {args.probe}" if args.probe else ""
    print(f"Waiting for {PROBE_NAME}{target} (USB {VID:04x}:{PID:04x}). Connect the board now.", flush=True)
    try:
        while True:
            probes, problem = scan_probe_serials()
            port_now = None
            if problem is None:
                port_now, problem = select_port(probes, args.probe)
            if problem and ("ambiguous" in problem or needs_explicit_port(problem)):
                print(problem, file=sys.stderr, flush=True)
                if needs_explicit_port(problem):
                    print(
                        "tb hold 不支持 --port；请改用 `tb serial --port <DEV>`"
                        "（同时保活），或修复 USB 序列号后重试。",
                        file=sys.stderr,
                        flush=True,
                    )
                return 1
            if fd is not None:
                reason = problem
                if reason is None and port_now != port:
                    reason = "serial port removed"
                if reason is None:
                    try:
                        os.read(fd, 4096)
                    except BlockingIOError:
                        pass
                    except OSError as exc:
                        reason = str(exc)
                elapsed = time.monotonic() - opened_at
                if reason:
                    print(f"Disconnected after {elapsed:.2f}s: {reason}", flush=True)
                    os.close(fd)
                    fd = None
                    if args.duration is not None:
                        return 1
                elif args.duration is not None and elapsed >= args.duration:
                    print(f"Still online after {elapsed:.2f}s.", flush=True)
                    return 0
            else:
                message = problem
                if port_now is not None:
                    port = port_now
                    try:
                        fd = os.open(port, os.O_RDONLY | os.O_NONBLOCK | os.O_NOCTTY)
                    except OSError as exc:
                        message = f"Cannot open {port}: {exc.strerror}"
                    else:
                        opened_at = time.monotonic()
                        wait_until = None
                        print(f"Opened {port} read-only.", flush=True)
                if message and message != last_message:
                    print(message, file=sys.stderr, flush=True)
                last_message = message
                if fd is None and wait_until is not None and time.monotonic() >= wait_until:
                    print("Timed out waiting for the TitanBoard serial port.", file=sys.stderr)
                    return 1
            time.sleep(POLL)
    except KeyboardInterrupt:
        print("Stopped.", flush=True)
        return 130
    finally:
        if fd is not None:
            os.close(fd)


if __name__ == "__main__":
    sys.exit(main())
