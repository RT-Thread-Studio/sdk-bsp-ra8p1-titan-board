# TitanBoard macOS Toolkit

A native macOS (Apple Silicon) development toolkit for **TitanBoard (RA8P1)**
with **RT-Thread**. It supports two layouts:

| Layout | Toolkit location | SDK root | Projects | Local config |
| --- | --- | --- | --- | --- |
| Official SDK | `<sdk>/tools/macos/` | `<sdk>` (repo root) | `<sdk>/project/` | `tools/macos/config/local.env` |
| Standalone workspace | `<workspace>/tools/macos/` | external `SDK_ROOT` | `<workspace>/projects/` | `config/local.env` |

The layout is detected automatically. A standalone workspace copy can be
converted into the official SDK layout by copying this `tools/macos/`
directory into an official SDK checkout. `scripts/tb` and the old
`scripts/*.sh` entry points are compatibility wrappers and are not required
inside the SDK.

See [docs/macOS-development.md](../../docs/macOS-development.md) for hardware,
probe, serial and troubleshooting notes (in Chinese).

## Requirements

- macOS on Apple Silicon
- Python 3.9+
- `scons`, `pyocd`, `arm-none-eabi-gcc` / `arm-none-eabi-gdb`
  - Available from the repository root or `tools/macos/` (`.venv/bin`,
    `toolchains/arm-gnu-toolchain/bin`), or from `PATH`
  - For an SDK checkout, placing them under `tools/macos/.venv` and
    `tools/macos/toolchains` keeps them ignored by this directory
- Renesas RA DFP pack (`Renesas.RA_DFP.6.1.0.pack`) for doctor/flash/debug/`targets`
  - The toolkit does not bundle the pack; set `PYOCD_PACK` in the local config
    or use a reference directory from which it can be derived

## Quick start (official SDK layout)

```bash
# from the SDK repository root
cp tools/macos/config/local.env.example tools/macos/config/local.env
# edit tools/macos/config/local.env if PYOCD_PACK/SDK_ROOT need explicit values

./tools/macos/tb doctor
./tools/macos/tb setup
./tools/macos/tb list --sdk

./tools/macos/tb new Blink --from Titan_basic_blink_led
./tools/macos/tb build -p Blink -j8 -s
./tools/macos/tb clean -p Blink -- --dry-run
```

## Quick start (standalone workspace layout)

```bash
cp config/local.env.example config/local.env
# set SDK_ROOT (and PYOCD_PACK if needed)

tools/macos/tb doctor
tools/macos/tb setup
tools/macos/tb new Blink --from Titan_basic_blink_led
tools/macos/tb build -p Blink -j8 -s
```

## Hardware: keepalive, serial and multi-board selection

The RA4M2 CMSIS-DAP probe can disappear from USB unless its virtual serial port
is held open. Use a persistent `tb serial` / `tb hold`, or pass `--keepalive`
to `tb flash` / `tb debug`.

The probe UID reported by pyOCD is the CMSIS-DAP USB serial number. The toolkit
uses that mapping to select the matching virtual serial port for a probe:

```bash
# Keep the probe selected by UID online (multi-board safe)
./tools/macos/tb hold --probe <UID>
./tools/macos/tb serial --probe <UID> --log serial.log

# Flash/debug with the same probe; --keepalive reuses or targets its serial port
./tools/macos/tb flash -p Blink --target r7ka8p1kf --probe <UID> --keepalive
./tools/macos/tb debug -p Blink --target r7ka8p1kf --probe <UID> -- --connect attach
```

Without `--probe`, a single connected TitanBoard is selected automatically.
With multiple TitanBoards, `--probe` is required for flash/debug and for
automatic serial/keepalive selection. Automatic `tb serial` selection fails
immediately when it finds multiple candidate probes (for interactive and
`--send` sessions alike, before opening or writing), with guidance to use
`--probe <UID>` or `--port <DEV>`; it never waits and then falls back to the
remaining board. Waiting for zero devices, explicit `--port` precedence, and
exact `--probe` UID matching are unchanged. When a device exposes an explicit USB
serial number, its UID must match completely (case-insensitive); a UID prefix
such as `ABC12` never selects `ABC123`. If a device has no USB serial number and
`--probe` was given, selection fails instead of guessing by port name: `tb serial`
asks for `--port <DEV>`, while `tb hold` rejects `--port`
and points you to `tb serial --port <DEV>` (which also keeps the probe online)
or a fixed USB serial.

## Safety rules

- `tb flash` and `tb debug` **require** `--target r7ka8p1jf` or `r7ka8p1kf`.
  There is no default target; verify the chip silkscreen.
- `ALLOWED_TARGETS` may only narrow the fixed `SUPPORTED_TARGETS` list.
- Only TitanBoard `RA4M2 CMSIS-DAP Probe` probes are accepted.
- pyOCD is always invoked with `--no-config`, an empty user script, and fixed
  target/probe/pack arguments. Project-local pyOCD config files cannot override
  the target, probe or pack.
- `tb clean` never deletes `rtthread.*` when `scons -c` fails, when SCons dry-run
  flags (`-n`, `--dry-run`, `--just-print`, `--recon`, `--no-exec`) are supplied in
  argv **or** `SCONSFLAGS`, when informational/interactive options
  (`-h/--help`, `-H/--help-options`, `-v/--version`, `--interactive/--interact`, `-q/--question`) are supplied,
  or for a **partial clean** with explicit targets (`tb clean ... -- build/x.o`).
  The target parser skips option values such as `-j 8`, reads targets from
  `SCONSFLAGS`, and follows SCons 4.x semantics: `SCONSFLAGS.split()` comes before
  argv; tokens containing `=` before a literal `--` are variable assignments (for
  example `DEBUG=1`), not targets, while tokens after a literal `--` are targets
  even when they contain `=`. For a confirmed ordinary full clean (safety gate
  passed, SCons returned 0, and none of the above requests apply), stale
  `rtthread.hex/.bin/.elf/.map` files are deleted idempotently even if SCons had
  no object files left to remove.
- `tb build` and `tb clean` share a project safety gate before invoking scons:
  an unadapted project (e.g. an original SDK `project/` example without an active
  `variant_dir`; commented-out lines do not count) is refused with exit code 2.
  Options that change the effective project directory or SConstruct
  (`-C/--directory`, `-f/--file/--makefile/--sconstruct`, `-D`, `-u/--up/--search-up`,
  `-U`) are rejected in argv and `SCONSFLAGS`. Arguments follow SCons order:
  `SCONSFLAGS` (whitespace-split) is parsed **before** argv, and `--` only ends the
  options that follow it, so a trailing argv `--` cannot hide an environment
  override. Create an adapted copy with `tb new NAME --from <EXAMPLE>`.
- `tb vscode` generated files are protected by recorded SHA-256 hashes; manual
  edits are not overwritten without `--force`.

## Tests

```bash
bash tools/macos/tests/run-tests.sh
SDK_ROOT=<SDK> bash tools/macos/tests/run-standalone.sh
```

`run-standalone.sh` copies only the toolkit and tests into a temporary
directory with no projects, `.venv` or `toolchains`, to verify there are no
hidden workspace dependencies. Tests never flash or open real serial ports
(serial tests use a pseudo-terminal).

## Layout detection details

- If the toolkit directory is `<sdk>/tools/macos/` and the repository root has
  `rt-thread/`, `libraries/` and `project/`, the toolkit runs in SDK mode and
  defaults `SDK_ROOT` to the repository root.
- Otherwise it treats the parent of the toolkit's grandparent as the workspace
  and expects projects under `projects/`.
- `scripts/tb` is only a compatibility wrapper around `tools/macos/tb`.

## VS Code debugging

`tb vscode` writes `serverpath`, `gdbPath`, `armToolchainPath`, and a pyOCD startup
regex (`overrideGDBServerStartedRegex`) into the launch configurations. Without the
paths, cortex-debug looks for tools on `PATH`. pyOCD 0.45.1 prints
`GDB server listening on port ...`; cortex-debug 1.12.1 expects a different wording
unless the regex override is present.

The bundled Arm GNU Toolchain 15.3.1 GDB (16.3.90) crashes with SIGSEGV on
`-break-insert` for the project ELFs (attach/detach still works). Set `TB_GDB_PATH`
in the local config to a working `arm-none-eabi-gdb` (for example the Arm GNU
Toolchain 13.2.Rel1 GDB from Renesas e2 studio) and rerun `tb vscode`. Root and
project configurations were verified with GDB 13.2: preLaunchTask build → session
→ `main` → breakpoint at `src/hal_entry.c:44` → next line → clean stop.

## Known limitations

- Default GDB 15.3.1 breakpoints SIGSEGV (see “VS Code debugging”); VS Code
  debugging requires `TB_GDB_PATH` until a fixed GDB is used. The target picker
  and multi-probe selection were not exercised through the real UI.
- The real serial console, `--keepalive` start from zero (with the probe already
  enumerated), unknown-holder rejection, in-flight keepalive takeover (external
  holder exits while a command is running), official-main firmware flash and
  GDB server + gdb attach/detach were verified on hardware, including starting
  `--keepalive` while the probe was absent and waiting for it to be re-plugged.
- Multi-board `--probe` serial mapping is implemented and covered by unit tests
  plus single-board hardware checks, but a real two-board hardware setup has not
  been tested with this toolkit.
- Dual-core / additional SDK examples still need individual validation.
- The toolkit assumes Python dependencies and the ARM toolchain are installed
  separately (`PATH`, repository `.venv`, or `tools/macos/.venv`).
