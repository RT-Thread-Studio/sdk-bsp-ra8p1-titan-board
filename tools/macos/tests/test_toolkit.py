from __future__ import annotations

import argparse
import contextlib
import io
import json
import os
import plistlib
import pty
import shlex
import shutil
import subprocess
import sys
import tempfile
import time
import unittest
import zipfile
from dataclasses import replace
from pathlib import Path
from unittest import mock

TOOLKIT = Path(__file__).resolve().parents[1]
ROOT = TOOLKIT.parents[1]
sys.path.insert(0, str(TOOLKIT))

from tbtool import cli as cli_mod  # noqa: E402
from tbtool import doctor as doctor_mod  # noqa: E402
from tbtool import keepalive as keepalive_mod  # noqa: E402
from tbtool.common import ToolkitError  # noqa: E402
from tbtool.config import Config, load_config  # noqa: E402
from tbtool.hygiene import reference_artifacts  # noqa: E402
from tbtool.keepalive import (  # noqa: E402
    SerialHolderInfo,
    classify_holder_command,
)
from tbtool import ports as ports_mod  # noqa: E402
from tbtool.ports import (  # noqa: E402
    ProbeSerial,
    needs_explicit_port,
    scan_probe_serials,
    select_port,
)
from tbtool.probe import (  # noqa: E402
    ProbeInfo,
    parse_probes,
    select_titan_probe,
)
from tbtool.projects import (  # noqa: E402
    Project,
    get_project,
    missing_sdk_links,
    project_from_cwd,
    project_names,
    resolve_project,
    resolve_project_choice,
    sdk_project_examples,
)
from tbtool.pyocd_runner import (  # noqa: E402
    NOOP_SCRIPT,
    flash_command,
    gdbserver_command,
    validate_gdbserver_args,
)
from tbtool.scaffold import (  # noqa: E402
    copy_example,
    patch_rtconfig,
    patch_sconstruct,
    validate_project_name,
)
from tbtool.setup import ensure_sdk_links  # noqa: E402
from tbtool.targets import pack_has_targets, validate_target  # noqa: E402
from tbtool.vscode import generate_project, generate_root  # noqa: E402


def make_project(root: Path, name: str, projects_subdir: str = "projects") -> Path:
    project = root / projects_subdir / name
    project.mkdir(parents=True)
    (project / "SConstruct").write_text("", encoding="utf-8")
    return project


def _write_exec(path: Path, text: str) -> None:
    path.write_text(text, encoding="utf-8")
    path.chmod(0o755)


@contextlib.contextmanager
def quiet():
    with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()):
        yield


def read_json_lines(path: Path) -> list[list[str]]:
    if not path.is_file():
        return []
    return [
        json.loads(line)
        for line in path.read_text(encoding="utf-8").splitlines()
        if line.strip()
    ]


FAKE_PYOCD = """import json
import os
import sys

args = sys.argv[1:]
log_path = os.environ.get("FAKE_PYOCD_LOG")
if log_path:
    with open(log_path, "a", encoding="utf-8") as handle:
        handle.write(json.dumps(args) + "\\n")

if args and args[0] == "list":
    mode = os.environ.get("FAKE_PYOCD_MODE", "titan")
    if mode == "none":
        print("No available debug probes are connected")
    else:
        if mode == "other":
            rows = [("Other Vendor Debug Probe", "000000000000")]
        elif mode == "multiple":
            rows = [
                ("Renesas RA4M2 CMSIS-DAP Probe", "AAAAAAAAAAAA"),
                ("Renesas RA4M2 CMSIS-DAP Probe", "BBBBBBBBBBBB"),
            ]
        else:
            rows = [("Renesas RA4M2 CMSIS-DAP Probe", "0123456789AB")]
        print("  #   Probe/Board                     Unique ID       Target")
        print("--------------------------------------------------------------")
        for index, (description, unique_id) in enumerate(rows):
            print(f"  {index}   {description}   {unique_id}   n/a")
    sys.exit(0)

if args and args[0] in ("flash", "gdbserver"):
    sys.exit(0)

sys.exit(2)
"""


def install_fake_pyocd(root: Path) -> None:
    fake = root / "fake_pyocd.py"
    fake.write_text(FAKE_PYOCD, encoding="utf-8")
    wrapper = root / ".venv" / "bin" / "pyocd"
    wrapper.parent.mkdir(parents=True, exist_ok=True)
    _write_exec(
        wrapper,
        "#!/bin/sh\nexec "
        f"{shlex.quote(sys.executable)} {shlex.quote(str(fake))} \"$@\"\n",
    )


def install_fake_scons(root: Path) -> None:
    wrapper = root / ".venv" / "bin" / "scons"
    wrapper.parent.mkdir(parents=True, exist_ok=True)
    _write_exec(
        wrapper,
        "#!/bin/sh\n"
        'if [ -n "${FAKE_SCONS_LOG:-}" ]; then\n'
        '    printf \'%s\\n\' "$*" >> "${FAKE_SCONS_LOG}"\n'
        "fi\n"
        'case " $* ${SCONSFLAGS:-} " in\n'
        '    *" --help "*|*" -h "*|*" --help-options "*|*" -H "*|*" --version "*|*" -v "*|\
'
        '    *" -n "*|*" --dry-run "*|*" --just-print "*|*" --recon "*|*" --no-exec "*) ;;\n'
        '    *) if [ "${FAKE_SCONS_RC:-0}" = "0" ] && [ -n "${FAKE_SCONS_CLEAN_FILE:-}" ] && [ "${FAKE_SCONS_CLEAN_NOOP:-0}" != "1" ]; then\n'
        '        rm -f "${FAKE_SCONS_CLEAN_FILE}"\n'
        "    fi ;;\n"
        "esac\n"
        'exit "${FAKE_SCONS_RC:-0}"\n',
    )


class WorkspaceConfigTest(unittest.TestCase):
    def test_load_config_workspace_and_targets(self) -> None:
        cfg = load_config()
        self.assertEqual(cfg.workspace, ROOT)
        self.assertTrue(set(cfg.allowed_targets) <= {"r7ka8p1jf", "r7ka8p1kf"})
        self.assertTrue(cfg.sdk_root is None or cfg.sdk_root.is_dir())

    def test_target_validation(self) -> None:
        cfg = load_config()
        self.assertTrue(validate_target(cfg, "r7ka8p1jf"))
        self.assertTrue(validate_target(cfg, "r7ka8p1kf"))
        self.assertFalse(validate_target(cfg, "r7ka8p1af"))
        self.assertFalse(validate_target(cfg, ""))
        broadened = replace(
            cfg,
            allowed_targets=("r7ka8p1kf", "r7ka8p1af"),
        )
        self.assertTrue(validate_target(broadened, "r7ka8p1kf"))
        self.assertFalse(validate_target(broadened, "r7ka8p1af"))

    def test_project_names_are_workspace_projects(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            make_project(root, "Beta")
            make_project(root, "Alpha")
            (root / "projects" / "not-a-project").mkdir()
            cfg = Config(root, None, None, None, ("r7ka8p1kf",), "Alpha")
            self.assertEqual(project_names(cfg), ["Alpha", "Beta"])

    def test_sdk_reference_tree_has_no_build_artifacts(self) -> None:
        cfg = load_config()
        if cfg.sdk_root is None:
            self.skipTest("SDK_ROOT 未配置")
        self.assertEqual(reference_artifacts(cfg.sdk_root), [])


class ConfigFileTest(unittest.TestCase):
    def test_tb_project_from_local_env_is_loaded(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "tools" / "macos").mkdir(parents=True)
            (root / "config").mkdir()
            shutil.copy2(TOOLKIT / "env.sh", root / "tools" / "macos" / "env.sh")
            (root / "config" / "local.env").write_text(
                'export TB_PROJECT="Alpha"\n', encoding="utf-8"
            )
            make_project(root, "Alpha")
            cfg = load_config(root / "tools" / "macos" / "env.sh")
            self.assertEqual(cfg.workspace.resolve(), root.resolve())
            self.assertEqual(cfg.project, "Alpha")
            chosen = resolve_project_choice(cfg)
            self.assertEqual(chosen.project.name, "Alpha")
            self.assertEqual(chosen.source, "tb_project")

    def test_gdb_path_from_local_env_is_loaded(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "tools" / "macos").mkdir(parents=True)
            (root / "config").mkdir()
            shutil.copy2(TOOLKIT / "env.sh", root / "tools" / "macos" / "env.sh")
            (root / "config" / "local.env").write_text(
                'export TB_GDB_PATH="/tmp/custom-arm-gdb"\n', encoding="utf-8"
            )
            cfg = load_config(root / "tools" / "macos" / "env.sh")
            self.assertEqual(cfg.gdb_path, Path("/tmp/custom-arm-gdb"))

    def test_unsupported_targets_in_config_are_ignored(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "tools" / "macos").mkdir(parents=True)
            (root / "config").mkdir()
            shutil.copy2(TOOLKIT / "env.sh", root / "tools" / "macos" / "env.sh")
            (root / "config" / "local.env").write_text(
                'export ALLOWED_TARGETS="r7ka8p1kf r7ka8p1af"\n', encoding="utf-8"
            )
            cfg = load_config(root / "tools" / "macos" / "env.sh")
            self.assertEqual(cfg.allowed_targets, ("r7ka8p1kf",))
            self.assertEqual(cfg.ignored_targets, ("r7ka8p1af",))

    def test_official_sdk_layout_is_detected(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "rt-thread").mkdir()
            (root / "libraries").mkdir()
            make_project(root, "Alpha", "project")
            (root / "tools" / "macos" / "config").mkdir(parents=True)
            shutil.copy2(TOOLKIT / "env.sh", root / "tools" / "macos" / "env.sh")
            (root / "tools" / "macos" / "config" / "local.env").write_text(
                'export ALLOWED_TARGETS="r7ka8p1kf"\n', encoding="utf-8"
            )
            with mock.patch.dict(
                os.environ,
                {"SDK_ROOT": "", "PYOCD_PACK": "", "TB_REFERENCE_DIR": "", "TB_PROJECT": ""},
            ):
                cfg = load_config(root / "tools" / "macos" / "env.sh")
            self.assertEqual(cfg.workspace.resolve(), root.resolve())
            self.assertEqual(cfg.layout, "sdk")
            self.assertEqual(cfg.projects_subdir, "project")
            self.assertEqual(cfg.projects_root.resolve(), (root / "project").resolve())
            self.assertEqual(
                cfg.config_root.resolve(),
                (root / "tools" / "macos" / "config").resolve(),
            )
            self.assertEqual(cfg.sdk_root.resolve(), root.resolve())
            self.assertEqual(cfg.toolkit_relpath, "tools/macos")
            self.assertEqual(cfg.config_relpath, "tools/macos/config")
            self.assertEqual(cfg.allowed_targets, ("r7ka8p1kf",))
            self.assertEqual(project_names(cfg), ["Alpha"])


class ProjectResolutionTest(unittest.TestCase):
    def setUp(self) -> None:
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name)
        make_project(self.root, "Alpha")
        make_project(self.root, "Beta")
        self.cfg = Config(
            workspace=self.root,
            sdk_root=None,
            pyocd_pack=None,
            reference_dir=None,
            allowed_targets=("r7ka8p1jf", "r7ka8p1kf"),
            default_project="Alpha",
        )
        self._saved_env = os.environ.pop("TB_PROJECT", None)

    def tearDown(self) -> None:
        if self._saved_env is not None:
            os.environ["TB_PROJECT"] = self._saved_env
        else:
            os.environ.pop("TB_PROJECT", None)
        self.temp.cleanup()

    def test_explicit_project(self) -> None:
        self.assertEqual(resolve_project(self.cfg, "Beta").name, "Beta")

    def test_environment_project(self) -> None:
        os.environ["TB_PROJECT"] = "Beta"
        self.assertEqual(resolve_project(self.cfg).name, "Beta")
        self.assertEqual(resolve_project_choice(self.cfg).source, "environment")

    def test_config_project_beats_cwd(self) -> None:
        cfg = replace(self.cfg, project="Beta")
        cwd = self.root / "projects" / "Alpha"
        self.assertEqual(resolve_project_choice(cfg, cwd=cwd).project.name, "Beta")

    def test_cwd_project_beats_default(self) -> None:
        cwd = self.root / "projects" / "Beta"
        self.assertEqual(project_from_cwd(self.cfg, cwd), "Beta")
        self.assertEqual(resolve_project(self.cfg, cwd=cwd).name, "Beta")

    def test_explicit_beats_environment(self) -> None:
        os.environ["TB_PROJECT"] = "Beta"
        self.assertEqual(resolve_project(self.cfg, "Alpha").name, "Alpha")

    def test_rejects_paths_outside_projects(self) -> None:
        outside = self.root / "elsewhere"
        outside.mkdir()
        (outside / "SConstruct").write_text("", encoding="utf-8")
        with self.assertRaises(Exception):
            get_project(self.cfg, str(outside))

    def test_rejects_nested_project(self) -> None:
        nested = self.root / "projects" / "Alpha" / "nested"
        nested.mkdir()
        (nested / "SConstruct").write_text("", encoding="utf-8")
        with self.assertRaises(Exception):
            get_project(self.cfg, str(nested))


class SdkLinkHealthTest(unittest.TestCase):
    def test_broken_and_wrong_links_detected(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            sdk = root / "sdk"
            (sdk / "rt-thread").mkdir(parents=True)
            (sdk / "libraries").mkdir()
            other = root / "other-libraries"
            other.mkdir()
            project_dir = make_project(root, "Demo")
            (project_dir / "rt-thread").symlink_to(root / "does-not-exist", target_is_directory=True)
            (project_dir / "libraries").symlink_to(other, target_is_directory=True)
            project = Project("Demo", project_dir)
            self.assertEqual(missing_sdk_links(project, sdk), ["rt-thread", "libraries"])

    def test_doctor_reports_broken_links(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            sdk = root / "sdk"
            (sdk / "rt-thread").mkdir(parents=True)
            (sdk / "libraries").mkdir()
            project_dir = make_project(root, "Demo")
            (project_dir / "rt-thread").symlink_to(root / "gone", target_is_directory=True)
            (project_dir / "libraries").mkdir()
            cfg = Config(root, sdk, None, None, ("r7ka8p1kf",), "Demo")
            with mock.patch.object(doctor_mod, "find_tool", return_value=None), mock.patch.object(
                doctor_mod, "scan_probe_serials", return_value=([], None)
            ):
                checks = doctor_mod.gather(cfg, include_probe=False)
            link_check = next(check for check in checks if check["name"] == "SDK links")
            self.assertEqual(link_check["status"], "warn")
            self.assertIn("Demo/rt-thread", link_check["detail"])


class ScaffoldPatchTest(unittest.TestCase):
    SCONSTRUCT = """import sys
from building import *
try:
    from building import *
except Exception as e:
    print("Error message:", e.message)
DefaultEnvironment(tools=[])
env = Environment(tools = ['mingw'],
    CC = rtconfig.CC)
env.PrependENVPath('PATH', rtconfig.EXEC_PATH)
objs.extend(SConscript(os.path.join(libraries_path_prefix, 'HAL_Drivers', 'SConscript')))
"""

    RTCONFIG = """import os
if  CROSS_TOOL == 'gcc':
    PLATFORM    = 'gcc'
    EXEC_PATH   = r'C:\\Users\\XXYYZZ'
"""

    def test_sconstruct_patches_and_idempotency(self) -> None:
        patched, applied, unresolved = patch_sconstruct(self.SCONSTRUCT)
        self.assertEqual(len(applied), 4)
        self.assertEqual(unresolved, [])
        self.assertIn("if sys.platform == 'win32':", patched)
        self.assertIn("env = Environment(tools = host_tools,", patched)
        self.assertIn("if rtconfig.EXEC_PATH:", patched)
        self.assertIn("variant_dir='build/libraries/HAL_Drivers'", patched)
        self.assertNotIn("e.message", patched)
        again, applied_again, _ = patch_sconstruct(patched)
        self.assertEqual(again, patched)
        self.assertEqual(applied_again, [])

    def test_rtconfig_patch_and_idempotency(self) -> None:
        patched, applied, unresolved = patch_rtconfig(self.RTCONFIG)
        self.assertEqual(len(applied), 1)
        self.assertEqual(unresolved, [])
        self.assertIn("if os.name == 'nt':", patched)
        self.assertIn("EXEC_PATH   = ''", patched)
        again, applied_again, _ = patch_rtconfig(patched)
        self.assertEqual(again, patched)
        self.assertEqual(applied_again, [])

    def test_copy_example_skips_setup_links_and_vscode(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            source = root / "src"
            source.mkdir()
            (source / "SConstruct").write_text("", encoding="utf-8")
            for name in ("rt-thread", "libraries"):
                target = root / f"real-{name}"
                target.mkdir()
                (target / "marker.txt").write_text("sdk", encoding="utf-8")
                (source / name).symlink_to(target, target_is_directory=True)
            (source / ".vscode").mkdir()
            (source / ".vscode" / "tasks.json").write_text("{}", encoding="utf-8")
            destination = root / "dest"
            copy_example(source, destination)
            self.assertTrue((destination / "SConstruct").is_file())
            for name in ("rt-thread", "libraries"):
                copied = destination / name
                self.assertFalse(copied.exists() or copied.is_symlink())
            self.assertFalse((destination / ".vscode").exists())

    def test_project_name_validation(self) -> None:
        validate_project_name("Titan_board_2")
        validate_project_name("My.Project-1")
        for bad in ("", "..", "../evil", "has space", "-leading", "a/b"):
            with self.assertRaises(Exception):
                validate_project_name(bad)


class SetupLinkTest(unittest.TestCase):
    def test_links_and_idempotency(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            sdk = root / "sdk"
            (sdk / "rt-thread").mkdir(parents=True)
            (sdk / "libraries").mkdir()
            project_dir = make_project(root, "P")
            cfg = Config(root, sdk, None, None, ("r7ka8p1kf",), "P")
            project = Project("P", project_dir)
            ensure_sdk_links(cfg, project)
            self.assertTrue((project_dir / "rt-thread").is_symlink())
            self.assertEqual((project_dir / "rt-thread").resolve(), (sdk / "rt-thread").resolve())
            ensure_sdk_links(cfg, project)
            self.assertTrue((project_dir / "libraries").is_symlink())

    def test_refuses_real_directory(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            sdk = root / "sdk"
            (sdk / "rt-thread").mkdir(parents=True)
            (sdk / "libraries").mkdir()
            project_dir = make_project(root, "P")
            (project_dir / "rt-thread").mkdir()
            cfg = Config(root, sdk, None, None, ("r7ka8p1kf",), "P")
            with self.assertRaises(Exception):
                ensure_sdk_links(cfg, Project("P", project_dir))


class PackAndProbeTest(unittest.TestCase):
    SAMPLE = """\
  #   Probe/Board                     Unique ID       Target
--------------------------------------------------------------
  0   Other Vendor Debug Probe        000000000000   n/a
  1   Renesas RA4M2 CMSIS-DAP Probe   0123456789AB   n/a
"""

    def test_parse_probes_and_select_titan(self) -> None:
        probes = parse_probes(self.SAMPLE)
        self.assertEqual(len(probes), 2)
        chosen = select_titan_probe(probes)
        self.assertEqual(chosen.unique_id, "0123456789AB")
        self.assertTrue(chosen.description.startswith("Renesas RA4M2"))

    def test_rejects_non_titan_probe(self) -> None:
        probes = [ProbeInfo(0, "Other Debug Probe", "000000000000")]
        with self.assertRaises(ToolkitError):
            select_titan_probe(probes)

    def test_multiple_titan_probes_require_selection(self) -> None:
        probes = [
            ProbeInfo(0, "Renesas RA4M2 CMSIS-DAP Probe", "AAAA"),
            ProbeInfo(1, "Renesas RA4M2 CMSIS-DAP Probe", "BBBB"),
        ]
        with self.assertRaises(ToolkitError):
            select_titan_probe(probes)
        self.assertEqual(select_titan_probe(probes, "BBBB").unique_id, "BBBB")
        with self.assertRaises(ToolkitError):
            select_titan_probe(probes, "CCCC")

    def test_requested_probe_must_be_titan(self) -> None:
        probes = [ProbeInfo(0, "Other Debug Probe", "000000000000")]
        with self.assertRaises(ToolkitError):
            select_titan_probe(probes, "000000000000")

    def test_pack_target_detection(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            pack = Path(tmp) / "test.pack"
            with zipfile.ZipFile(pack, "w") as archive:
                archive.writestr(
                    "test.pdsc",
                    '<device Dname="R7KA8P1KF"><vendor>x</vendor></device>'
                    '<device Dname="R7KA8P1JF"></device>',
                )
            present = pack_has_targets(pack, ("r7ka8p1kf", "r7ka8p1jf", "r7ka8p1af"))
            self.assertEqual(
                present, {"r7ka8p1kf": True, "r7ka8p1jf": True, "r7ka8p1af": False}
            )

    def test_reference_artifact_detection(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "libraries" / "HAL_Drivers").mkdir(parents=True)
            (root / "rt-thread" / "tools" / "__pycache__").mkdir(parents=True)
            (root / "libraries" / "HAL_Drivers" / "drv.o").write_bytes(b"x")
            (root / "rt-thread" / "tools" / "__pycache__" / "x.pyc").write_bytes(b"x")
            found = reference_artifacts(root)
            self.assertEqual(len(found), 2)

    def test_scan_probe_serials_parses_two_boards(self) -> None:
        def device(serial: str, port: str) -> dict:
            return {
                "idVendor": 0x045B,
                "idProduct": 0x201F,
                "USB Serial Number": serial,
                "IORegistryEntryChildren": [{"IOCalloutDevice": port}],
            }

        raw = plistlib.dumps(
            [
                device("AAAA", "/dev/cu.usbmodemAAAA1"),
                device("BBBB", "/dev/cu.usbmodemBBBB1"),
            ]
        )
        with mock.patch.object(
            ports_mod.subprocess, "check_output", return_value=raw
        ):
            probes, error = scan_probe_serials()
        self.assertIsNone(error)
        self.assertEqual(
            [(probe.unique_id, probe.port) for probe in probes],
            [
                ("AAAA", "/dev/cu.usbmodemAAAA1"),
                ("BBBB", "/dev/cu.usbmodemBBBB1"),
            ],
        )
        port, error = select_port(probes, "BBBB")
        self.assertEqual(port, "/dev/cu.usbmodemBBBB1")
        self.assertIsNone(error)

    def test_select_serial_port_by_probe_uid(self) -> None:
        devices = [
            ProbeSerial("AAAA", "/dev/cu.usbmodemAAAA1"),
            ProbeSerial("BBBB", "/dev/cu.usbmodemBBBB1"),
        ]
        self.assertEqual(
            select_port(devices, "BBBB"), ("/dev/cu.usbmodemBBBB1", None)
        )
        port, error = select_port(devices, None)
        self.assertIsNone(port)
        self.assertIn("ambiguous", error)
        self.assertEqual(
            select_port(devices, "CCCC"), (None, None)
        )
        fallback = [ProbeSerial("", "/dev/cu.usbmodemAAAA1")]
        port, error = select_port(fallback, "AAAA")
        self.assertIsNone(port)
        self.assertTrue(needs_explicit_port(error))
        self.assertIn("USB 序列号", error)

    def test_select_serial_port_requires_exact_uid_when_serial_is_known(self) -> None:
        devices = [
            ProbeSerial("ABC123", "/dev/cu.usbmodemABC1231"),
            ProbeSerial("XYZ789", "/dev/cu.usbmodemXYZ7891"),
        ]
        self.assertEqual(
            select_port(devices, "ABC123"), ("/dev/cu.usbmodemABC1231", None)
        )
        # Prefix/suffix matches must not fall back to a port-name substring
        # when the device already exposes an explicit USB serial number.
        self.assertEqual(select_port(devices, "ABC12"), (None, None))
        self.assertEqual(select_port(devices, "ABC1231"), (None, None))
        self.assertEqual(select_port(devices, "abc12"), (None, None))
        # A device without a USB serial can no longer be identified by name.
        unknown = [
            ProbeSerial("", "/dev/cu.usbmodemABC12"),
            ProbeSerial("", "/dev/cu.usbmodemABC1231"),
        ]
        for wanted in ("ABC12", "ABC1231"):
            with self.subTest(wanted=wanted):
                port, error = select_port(unknown, wanted)
                self.assertIsNone(port)
                self.assertTrue(needs_explicit_port(error))
                self.assertIn("USB 序列号", error)
        # An exact match still wins when a mixed unknown device is present.
        mixed = [
            ProbeSerial("ABC123", "/dev/cu.usbmodemABC1231"),
            ProbeSerial("", "/dev/cu.usbmodemXYZ1"),
        ]
        self.assertEqual(
            select_port(mixed, "ABC123"), ("/dev/cu.usbmodemABC1231", None)
        )


class PyocdRunnerTest(unittest.TestCase):
    def test_valid_gdbserver_args(self) -> None:
        validate_gdbserver_args(
            [
                "--connect",
                "attach",
                "--port",
                "3334",
                "--frequency",
                "1m",
                "--persist",
                "-v",
                "--log-level",
                "pyocd.core.*=debug",
                "--color",
                "never",
            ]
        )

    def test_banned_and_unknown_args_rejected(self) -> None:
        bad_arguments = [
            ["--target", "r7ka8p1jf"],
            ["-t", "r7ka8p1jf"],
            ["-tr7ka8p1jf"],
            ["--target=r7ka8p1jf"],
            ["--pack", "x"],
            ["--config", "x"],
            ["--no-config"],
            ["--script", "x"],
            ["-O", "target_override=r7ka8p1jf"],
            ["-u", "x"],
            ["--probe", "x"],
            ["-j", "."],
            ["--cbuild-run", "x"],
            ["-c", "reset"],
            ["-da", "x"],
            ["positional"],
            ["--", "--port", "3334"],
            ["--port", "0"],
            ["--connect", "reset"],
        ]
        for args in bad_arguments:
            with self.subTest(args=args):
                with self.assertRaises(ToolkitError):
                    validate_gdbserver_args(args)

    def test_commands_are_hardened(self) -> None:
        self.assertTrue(NOOP_SCRIPT.is_file())
        flash = flash_command(
            Path("/pyocd"),
            Path("/pack.pack"),
            "r7ka8p1kf",
            "UNIQUE",
            Path("/firmware.hex"),
        )
        self.assertEqual(flash[0:2], ["/pyocd", "flash"])
        self.assertIn("--no-config", flash)
        self.assertIn(str(NOOP_SCRIPT), flash)
        self.assertIn("-u", flash)
        self.assertIn("UNIQUE", flash)
        self.assertEqual(flash[flash.index("-t") + 1], "r7ka8p1kf")
        self.assertEqual(flash[flash.index("-u") + 1], "UNIQUE")
        gdb = gdbserver_command(
            Path("/pyocd"),
            Path("/pack.pack"),
            "r7ka8p1kf",
            "UNIQUE",
            ["--connect", "attach"],
        )
        self.assertEqual(gdb[0:2], ["/pyocd", "gdbserver"])
        self.assertIn("--no-config", gdb)
        self.assertIn(str(NOOP_SCRIPT), gdb)
        self.assertEqual(gdb[-2:], ["--connect", "attach"])


class VsCodeGenerationTest(unittest.TestCase):
    def test_root_and_project_generation_and_hash_protection(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            make_project(root, "One")
            make_project(root, "Two")
            cfg = Config(
                root,
                None,
                Path("Renesas.RA_DFP.6.1.0.pack"),
                None,
                ("r7ka8p1jf", "r7ka8p1kf"),
                "One",
            )
            ok, _ = generate_root(cfg, ["One", "Two"])
            self.assertTrue(ok)
            tasks = json.loads((root / ".vscode" / "tasks.json").read_text())
            project_input = next(i for i in tasks["inputs"] if i["id"] == "tbProject")
            self.assertEqual(project_input["options"], ["One", "Two"])
            self.assertFalse(any("default" in input_ for input_ in tasks["inputs"]))
            labels = [task["label"] for task in tasks["tasks"]]
            self.assertIn("TitanBoard: build [One]", labels)
            self.assertIn("TitanBoard: build [Two]", labels)

            launch = json.loads((root / ".vscode" / "launch.json").read_text())
            self.assertEqual(len(launch["configurations"]), 2)
            for configuration in launch["configurations"]:
                name = configuration["name"]
                self.assertTrue(name.startswith("TitanBoard: Debug ["))
                project = name.split("[", 1)[1].rstrip("]")
                self.assertIn(f"projects/{project}/rtthread.elf", configuration["executable"])
                self.assertEqual(
                    configuration["preLaunchTask"], f"TitanBoard: build [{project}]"
                )
            self.assertFalse(any(i["id"] == "tbProject" for i in launch["inputs"]))

            ok, _ = generate_project(cfg, "One")
            self.assertTrue(ok)

            # Manual edits to a generated file are preserved unless --force.
            tasks_path = root / ".vscode" / "tasks.json"
            original = tasks_path.read_text(encoding="utf-8")
            tasks_path.write_text(original + "\n", encoding="utf-8")
            ok, message = generate_root(cfg, ["One", "Two"])
            self.assertFalse(ok)
            self.assertIn("人工修改", message)
            self.assertEqual(tasks_path.read_text(encoding="utf-8"), original + "\n")
            ok, _ = generate_root(cfg, ["One", "Two"], force=True)
            self.assertTrue(ok)
            self.assertEqual(tasks_path.read_text(encoding="utf-8"), original)

            # Legacy markers without per-file hashes are not trusted.
            marker = root / ".vscode" / "titanboard-toolkit.json"
            marker.write_text(
                json.dumps(
                    {"generated_by": "scripts/tb vscode", "toolkit_version": "0.2.0"}
                ),
                encoding="utf-8",
            )
            ok, message = generate_root(cfg, ["One", "Two"])
            self.assertFalse(ok)
            self.assertIn("旧版标记", message)

            # Existing unmarked files are not overwritten without --force.
            marker.unlink()
            tasks_path.write_text("{}", encoding="utf-8")
            ok, message = generate_root(cfg, ["One", "Two"])
            self.assertFalse(ok)
            self.assertIn("跳过", message)

    def test_gdb_path_override_controls_generated_paths(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            make_project(root, "One")
            custom_dir = root / "custom-gdb" / "bin"
            custom_dir.mkdir(parents=True)
            gdb = custom_dir / "arm-none-eabi-gdb"
            _write_exec(gdb, "#!/bin/sh\nexit 0\n")
            cfg = Config(
                root,
                None,
                Path("Renesas.RA_DFP.6.1.0.pack"),
                None,
                ("r7ka8p1kf",),
                "One",
                gdb_path=gdb,
            )
            ok, _ = generate_root(cfg, ["One"])
            self.assertTrue(ok)
            config = json.loads((root / ".vscode" / "launch.json").read_text())[
                "configurations"
            ][0]
            self.assertEqual(
                config["gdbPath"],
                "${workspaceFolder}/custom-gdb/bin/arm-none-eabi-gdb",
            )
            self.assertEqual(
                config["armToolchainPath"], "${workspaceFolder}/custom-gdb/bin"
            )
            ok, _ = generate_project(cfg, "One")
            self.assertTrue(ok)
            config = json.loads(
                (root / "projects" / "One" / ".vscode" / "launch.json").read_text()
            )["configurations"][0]
            self.assertEqual(
                config["gdbPath"],
                "${workspaceFolder}/../../custom-gdb/bin/arm-none-eabi-gdb",
            )
            self.assertEqual(
                config["armToolchainPath"],
                "${workspaceFolder}/../../custom-gdb/bin",
            )

        with tempfile.TemporaryDirectory() as ext, tempfile.TemporaryDirectory() as root_tmp:
            root = Path(root_tmp)
            make_project(root, "One")
            ext_gdb = Path(ext) / "arm-none-eabi-gdb"
            _write_exec(ext_gdb, "#!/bin/sh\nexit 0\n")
            cfg = Config(
                root,
                None,
                Path("Renesas.RA_DFP.6.1.0.pack"),
                None,
                ("r7ka8p1kf",),
                "One",
                gdb_path=ext_gdb,
            )
            ok, _ = generate_root(cfg, ["One"])
            self.assertTrue(ok)
            config = json.loads((root / ".vscode" / "launch.json").read_text())[
                "configurations"
            ][0]
            self.assertEqual(config["gdbPath"], os.path.abspath(ext_gdb))
            self.assertEqual(config["armToolchainPath"], os.path.abspath(ext_gdb.parent))

            bad = Config(
                root,
                None,
                Path("Renesas.RA_DFP.6.1.0.pack"),
                None,
                ("r7ka8p1kf",),
                "One",
                gdb_path=root / "missing-gdb",
            )
            with self.assertRaises(ToolkitError):
                generate_root(bad, ["One"], force=True)

    def test_launch_config_includes_workspace_tool_paths(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            make_project(root, "One")
            (root / ".venv" / "bin").mkdir(parents=True)
            _write_exec(root / ".venv" / "bin" / "pyocd", "#!/bin/sh\nexit 0\n")
            gdb_dir = root / "toolchains" / "arm-gnu-toolchain" / "bin"
            gdb_dir.mkdir(parents=True)
            _write_exec(gdb_dir / "arm-none-eabi-gdb", "#!/bin/sh\nexit 0\n")
            cfg = Config(
                root,
                None,
                Path("Renesas.RA_DFP.6.1.0.pack"),
                None,
                ("r7ka8p1kf",),
                "One",
            )
            ok, _ = generate_root(cfg, ["One"])
            self.assertTrue(ok)
            launch = json.loads((root / ".vscode" / "launch.json").read_text())
            root_config = launch["configurations"][0]
            self.assertEqual(
                root_config["overrideGDBServerStartedRegex"],
                "GDB server (?:started|listening).*port",
            )
            self.assertEqual(
                root_config["serverpath"], "${workspaceFolder}/.venv/bin/pyocd"
            )
            self.assertEqual(
                root_config["gdbPath"],
                "${workspaceFolder}/toolchains/arm-gnu-toolchain/bin/arm-none-eabi-gdb",
            )
            self.assertEqual(
                root_config["armToolchainPath"],
                "${workspaceFolder}/toolchains/arm-gnu-toolchain/bin",
            )
            ok, _ = generate_project(cfg, "One")
            self.assertTrue(ok)
            launch = json.loads(
                (root / "projects" / "One" / ".vscode" / "launch.json").read_text()
            )
            project_config = launch["configurations"][0]
            self.assertEqual(
                project_config["overrideGDBServerStartedRegex"],
                "GDB server (?:started|listening).*port",
            )
            self.assertEqual(
                project_config["serverpath"],
                "${workspaceFolder}/../../.venv/bin/pyocd",
            )
            self.assertEqual(
                project_config["gdbPath"],
                "${workspaceFolder}/../../toolchains/arm-gnu-toolchain/bin/arm-none-eabi-gdb",
            )
            self.assertEqual(
                project_config["armToolchainPath"],
                "${workspaceFolder}/../../toolchains/arm-gnu-toolchain/bin",
            )

    def test_official_layout_paths(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            make_project(root, "One", "project")
            cfg = Config(
                root,
                root,
                root / "tools" / "macos" / "config" / "packs" / "Renesas.RA_DFP.6.1.0.pack",
                None,
                ("r7ka8p1kf",),
                "One",
                toolkit_dir=root / "tools" / "macos",
                projects_subdir="project",
                config_dir=root / "tools" / "macos" / "config",
                layout="sdk",
            )
            ok, _ = generate_root(cfg, ["One"])
            self.assertTrue(ok)
            tasks = json.loads((root / ".vscode" / "tasks.json").read_text())
            self.assertEqual(
                tasks["tasks"][0]["command"],
                "${workspaceFolder}/tools/macos/tb",
            )
            launch = json.loads((root / ".vscode" / "launch.json").read_text())
            configuration = launch["configurations"][0]
            self.assertEqual(
                configuration["executable"],
                "${workspaceFolder}/project/One/rtthread.elf",
            )
            self.assertEqual(
                configuration["cmsisPack"],
                "${workspaceFolder}/tools/macos/config/packs/Renesas.RA_DFP.6.1.0.pack",
            )
            ok, _ = generate_project(cfg, "One")
            self.assertTrue(ok)
            project_dir = root / "project" / "One" / ".vscode"
            project_tasks = json.loads((project_dir / "tasks.json").read_text())
            self.assertEqual(
                project_tasks["tasks"][0]["command"],
                "${workspaceFolder}/../../tools/macos/tb",
            )
            project_launch = json.loads((project_dir / "launch.json").read_text())
            self.assertEqual(
                project_launch["configurations"][0]["cmsisPack"],
                "${workspaceFolder}/../../tools/macos/config/packs/Renesas.RA_DFP.6.1.0.pack",
            )


class CleanCommandTest(unittest.TestCase):
    def setUp(self) -> None:
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name)
        self.project = make_project(self.root, "Demo")
        (self.project / "rt-thread").mkdir()
        (self.project / "libraries").mkdir()
        for name in ("rtthread.hex", "rtthread.elf", "rtthread.map"):
            (self.project / name).write_bytes(b"artifact")
        self.clean_artifact = self.project / "build" / "fake.o"
        self.clean_artifact.parent.mkdir()
        install_fake_scons(self.root)
        self.cfg = Config(self.root, None, None, None, ("r7ka8p1kf",), "Demo")
        self.log = self.root / "scons.log"

    def tearDown(self) -> None:
        self.temp.cleanup()

    def run_clean(
        self,
        argv: list[str],
        scons_rc: int = 0,
        sconsflags: str = "",
        clean_noop: bool = False,
    ) -> int:
        self.clean_artifact.parent.mkdir(parents=True, exist_ok=True)
        self.clean_artifact.write_bytes(b"obj")
        env = {
            "FAKE_SCONS_RC": str(scons_rc),
            "FAKE_SCONS_LOG": str(self.log),
            "SCONSFLAGS": sconsflags,
            "FAKE_SCONS_CLEAN_FILE": str(self.clean_artifact),
            "FAKE_SCONS_CLEAN_NOOP": "1" if clean_noop else "0",
        }
        with mock.patch.dict(os.environ, env), mock.patch.object(
            cli_mod, "_toolchain_env", side_effect=lambda cfg: os.environ.copy()
        ), quiet():
            return cli_mod._cmd_clean(self.cfg, argv)

    def test_unknown_positional_project_does_not_fall_back(self) -> None:
        with self.assertRaises(ToolkitError), quiet():
            cli_mod._cmd_clean(self.cfg, ["Typo"])
        self.assertTrue((self.project / "rtthread.hex").exists())
        self.assertFalse(self.log.exists())

    def test_scons_failure_preserves_firmware(self) -> None:
        self.assertEqual(self.run_clean(["-p", "Demo"], scons_rc=1), 1)
        self.assertTrue((self.project / "rtthread.hex").exists())
        self.assertTrue(self.log.exists())

    def test_success_removes_firmware(self) -> None:
        self.assertEqual(self.run_clean(["-p", "Demo"], scons_rc=0), 0)
        self.assertFalse((self.project / "rtthread.hex").exists())
        self.assertFalse((self.project / "rtthread.elf").exists())

    def test_dry_run_preserves_firmware(self) -> None:
        for flag in ("--dry-run", "-n"):
            with self.subTest(flag=flag):
                self.assertEqual(self.run_clean(["-p", "Demo", "--", flag]), 0)
                self.assertTrue((self.project / "rtthread.hex").exists())
                self.assertTrue((self.project / "rtthread.elf").exists())

    def test_sconsflags_dry_run_preserves_firmware(self) -> None:
        for flags in ("-n", "--dry-run", "--just-print", "--recon", "--no-exec", "-nQ", "-Q --dry-run"):
            with self.subTest(flags=flags):
                self.assertEqual(self.run_clean(["-p", "Demo"], sconsflags=flags), 0)
                self.assertTrue((self.project / "rtthread.hex").exists())
                self.assertTrue((self.project / "rtthread.elf").exists())

    def test_sconsflags_non_dry_run_still_removes_firmware(self) -> None:
        self.assertEqual(self.run_clean(["-p", "Demo"], sconsflags="-Q"), 0)
        self.assertFalse((self.project / "rtthread.hex").exists())
        self.assertFalse((self.project / "rtthread.elf").exists())

    def test_partial_clean_target_preserves_firmware(self) -> None:
        self.assertEqual(
            self.run_clean(["-p", "Demo", "--", "build/fake.o"]), 0
        )
        self.assertFalse(self.clean_artifact.exists())
        self.assertTrue((self.project / "rtthread.hex").exists())
        self.assertTrue((self.project / "rtthread.elf").exists())

    def test_sconsflags_target_is_partial_clean(self) -> None:
        self.assertEqual(
            self.run_clean(["-p", "Demo"], sconsflags="build/fake.o"), 0
        )
        self.assertTrue((self.project / "rtthread.hex").exists())
        self.assertTrue((self.project / "rtthread.elf").exists())

    def test_option_values_are_not_treated_as_targets(self) -> None:
        self.assertEqual(
            self.run_clean(["-p", "Demo", "--", "-j", "8"]), 0
        )
        self.assertFalse((self.project / "rtthread.hex").exists())
        self.assertFalse((self.project / "rtthread.elf").exists())

    def test_sconsflags_dry_run_precedes_argv_double_dash(self) -> None:
        # SCons parses SCONSFLAGS before argv; a trailing argv "--" must not
        # hide a dry-run flag from SCONSFLAGS.
        self.assertEqual(
            self.run_clean(["-p", "Demo", "--", "--"], sconsflags="-n"), 0
        )
        self.assertTrue((self.project / "rtthread.hex").exists())
        self.assertTrue((self.project / "rtthread.elf").exists())

    def test_help_and_version_queries_preserve_firmware(self) -> None:
        for flag in ("--help", "--version"):
            with self.subTest(flag=flag):
                self.assertEqual(
                    self.run_clean(["-p", "Demo", "--", flag]), 0
                )
                self.assertTrue((self.project / "rtthread.hex").exists())
                self.assertTrue((self.project / "rtthread.elf").exists())
        for flag in ("--help", "--version"):
            with self.subTest(sconsflags=flag):
                self.assertEqual(self.run_clean(["-p", "Demo"], sconsflags=flag), 0)
                self.assertTrue((self.project / "rtthread.hex").exists())
                self.assertTrue((self.project / "rtthread.elf").exists())

    def test_argv_assignment_not_target_full_clean_removes_firmware(self) -> None:
        self.assertEqual(
            self.run_clean(["-p", "Demo", "--", "DEBUG=1"], clean_noop=True), 0
        )
        self.assertFalse((self.project / "rtthread.hex").exists())
        self.assertFalse((self.project / "rtthread.elf").exists())
        self.assertFalse((self.project / "rtthread.map").exists())

    def test_sconsflags_assignment_not_target_full_clean_removes_firmware(self) -> None:
        self.assertEqual(
            self.run_clean(["-p", "Demo"], sconsflags="DEBUG=1", clean_noop=True), 0
        )
        self.assertFalse((self.project / "rtthread.hex").exists())
        self.assertFalse((self.project / "rtthread.elf").exists())

    def test_assignment_after_literal_ddash_is_target(self) -> None:
        self.assertEqual(
            self.run_clean(
                ["-p", "Demo", "--", "--", "DEBUG=1"], clean_noop=True
            ),
            0,
        )
        self.assertTrue((self.project / "rtthread.hex").exists())
        self.assertTrue((self.project / "rtthread.elf").exists())

    def test_ordinary_full_clean_removes_stale_firmware_when_no_objects(self) -> None:
        self.assertEqual(self.run_clean(["-p", "Demo"], clean_noop=True), 0)
        self.assertFalse((self.project / "rtthread.hex").exists())
        self.assertFalse((self.project / "rtthread.elf").exists())
        self.assertFalse((self.project / "rtthread.map").exists())
        # Repeating an ordinary full clean with nothing left is idempotent.
        self.assertEqual(self.run_clean(["-p", "Demo"], clean_noop=True), 0)
        self.assertFalse((self.project / "rtthread.hex").exists())
        self.assertFalse((self.project / "rtthread.elf").exists())

    def test_partial_clean_preserves_extra_firmware(self) -> None:
        (self.project / "rtthread.bin").write_bytes(b"bin")
        self.assertEqual(
            self.run_clean(
                ["-p", "Demo", "--", "build/fake.o"], clean_noop=True
            ),
            0,
        )
        for name in ("rtthread.hex", "rtthread.bin", "rtthread.elf", "rtthread.map"):
            self.assertTrue((self.project / name).exists(), name)

    def test_clean_scons_failure_preserves_stale_firmware(self) -> None:
        self.assertEqual(
            self.run_clean(["-p", "Demo"], scons_rc=1, clean_noop=True), 1
        )
        self.assertTrue((self.project / "rtthread.hex").exists())
        self.assertTrue((self.project / "rtthread.elf").exists())

    def test_clean_info_and_interactive_noop_preserve_firmware(self) -> None:
        flags = (
            "-h",
            "--help",
            "-H",
            "--help-options",
            "-v",
            "--version",
            "--interactive",
            "--interact",
            "-q",
            "--question",
            "-qQ",
        )
        for flag in flags:
            with self.subTest(argv=flag):
                self.assertEqual(
                    self.run_clean(
                        ["-p", "Demo", "--", flag], clean_noop=True
                    ),
                    0,
                )
                self.assertTrue((self.project / "rtthread.hex").exists())
                self.assertTrue((self.project / "rtthread.elf").exists())
            with self.subTest(sconsflags=flag):
                self.assertEqual(
                    self.run_clean(
                        ["-p", "Demo"], sconsflags=flag, clean_noop=True
                    ),
                    0,
                )
                self.assertTrue((self.project / "rtthread.hex").exists())
                self.assertTrue((self.project / "rtthread.elf").exists())

    def test_clean_dry_run_preserves_stale_firmware(self) -> None:
        for flag in ("-n", "--dry-run", "--no-exec"):
            with self.subTest(argv=flag):
                self.assertEqual(
                    self.run_clean(
                        ["-p", "Demo", "--", flag], clean_noop=True
                    ),
                    0,
                )
                self.assertTrue((self.project / "rtthread.hex").exists())
                self.assertTrue((self.project / "rtthread.elf").exists())
        for flags in ("-n", "--no-exec"):
            with self.subTest(sconsflags=flags):
                self.assertEqual(
                    self.run_clean(
                        ["-p", "Demo"], sconsflags=flags, clean_noop=True
                    ),
                    0,
                )
                self.assertTrue((self.project / "rtthread.hex").exists())
                self.assertTrue((self.project / "rtthread.elf").exists())


class BuildPreflightTest(unittest.TestCase):
    def setUp(self) -> None:
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name)
        self.sdk = self.root / "sdk"
        (self.sdk / "rt-thread").mkdir(parents=True)
        (self.sdk / "libraries" / "HAL_Drivers").mkdir(parents=True)
        self.project = make_project(self.root, "Demo")
        (self.project / "SConstruct").write_text(
            ScaffoldPatchTest.SCONSTRUCT, encoding="utf-8"
        )
        install_fake_scons(self.root)
        self.cfg = Config(self.root, self.sdk, None, None, ("r7ka8p1kf",), "Demo")
        self.log = self.root / "scons.log"

    def tearDown(self) -> None:
        self.temp.cleanup()

    def run_build(self, argv: list[str] | None = None):
        env = {"FAKE_SCONS_RC": "0", "FAKE_SCONS_LOG": str(self.log)}
        with mock.patch.dict(os.environ, env), mock.patch.object(
            cli_mod,
            "_toolchain_env",
            side_effect=lambda cfg: {**os.environ.copy(), "RTT_EXEC_PATH": "/fake/bin"},
        ):
            return cli_mod._cmd_build(self.cfg, argv or ["-p", "Demo"])

    def test_unadapted_project_is_rejected_before_scons(self) -> None:
        err = io.StringIO()
        with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(err):
            rc = self.run_build()
        self.assertEqual(rc, 2)
        self.assertFalse(self.log.exists())
        self.assertIn("variant_dir", err.getvalue())
        self.assertIn("tb new", err.getvalue())
        self.assertFalse((self.project / "libraries").exists())

    def test_adapted_project_is_built(self) -> None:
        sconstruct = self.project / "SConstruct"
        sconstruct.write_text(patch_sconstruct(sconstruct.read_text())[0], encoding="utf-8")
        ensure_sdk_links(self.cfg, Project("Demo", self.project))
        with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()):
            rc = self.run_build(["-p", "Demo", "--", "-j8"])
        self.assertEqual(rc, 0)
        self.assertTrue(self.log.exists())
        self.assertIn("-j8", self.log.read_text(encoding="utf-8"))


class ProjectScopeSafetyTest(unittest.TestCase):
    def setUp(self) -> None:
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name)
        self.sdk = self.root / "sdk"
        (self.sdk / "rt-thread").mkdir(parents=True)
        (self.sdk / "libraries" / "HAL_Drivers").mkdir(parents=True)
        self.project = make_project(self.root, "Demo")
        self.sconstruct = self.project / "SConstruct"
        self.sconstruct.write_text(
            patch_sconstruct(ScaffoldPatchTest.SCONSTRUCT)[0], encoding="utf-8"
        )
        install_fake_scons(self.root)
        self.cfg = Config(self.root, self.sdk, None, None, ("r7ka8p1kf",), "Demo")
        ensure_sdk_links(self.cfg, Project("Demo", self.project))
        self.log = self.root / "scons.log"
        self.clean_artifact = self.project / "build" / "fake.o"
        self.clean_artifact.parent.mkdir()
        for name in ("rtthread.hex", "rtthread.elf", "rtthread.map"):
            (self.project / name).write_bytes(b"artifact")

    def tearDown(self) -> None:
        self.temp.cleanup()

    def _env(self, sconsflags: str = "", clean: bool = False) -> dict[str, str]:
        env = {
            "FAKE_SCONS_RC": "0",
            "FAKE_SCONS_LOG": str(self.log),
            "SCONSFLAGS": sconsflags,
        }
        if clean:
            self.clean_artifact.parent.mkdir(parents=True, exist_ok=True)
            self.clean_artifact.write_bytes(b"obj")
            env["FAKE_SCONS_CLEAN_FILE"] = str(self.clean_artifact)
        return env

    def _build(self, argv: list[str], sconsflags: str = "") -> int:
        with mock.patch.dict(os.environ, self._env(sconsflags)), mock.patch.object(
            cli_mod,
            "_toolchain_env",
            side_effect=lambda cfg: {**os.environ.copy(), "RTT_EXEC_PATH": "/fake/bin"},
        ), quiet():
            return cli_mod._cmd_build(self.cfg, argv)

    def _clean(self, argv: list[str], sconsflags: str = "") -> int:
        with mock.patch.dict(os.environ, self._env(sconsflags, clean=True)), mock.patch.object(
            cli_mod, "_toolchain_env", side_effect=lambda cfg: os.environ.copy()
        ), quiet():
            return cli_mod._cmd_clean(self.cfg, argv)

    def test_build_rejects_project_redirecting_scons_options(self) -> None:
        cases = [
            (["-p", "Demo", "--", "-C", "../Other"], ""),
            (["-p", "Demo", "--", "--directory=../Other"], ""),
            (["-p", "Demo", "--", "-f", "OtherSConstruct"], ""),
            (["-p", "Demo", "--", "-D"], ""),
            (["-p", "Demo", "--", "-u"], ""),
            (["-p", "Demo", "--", "-U"], ""),
            (["-p", "Demo"], "-C ../Other"),
            (["-p", "Demo"], "--directory ../Other"),
            (["-p", "Demo"], "-f OtherSConstruct"),
            (["-p", "Demo", "--", "--"], "-C ../Other"),
            (["-p", "Demo", "--", "--"], "--directory ../Other"),
        ]
        for argv, sconsflags in cases:
            with self.subTest(argv=argv, sconsflags=sconsflags):
                self.log.unlink(missing_ok=True)
                self.assertEqual(self._build(argv, sconsflags), 2)
                self.assertFalse(self.log.exists())

    def test_clean_rejects_project_redirecting_scons_options(self) -> None:
        cases = [
            (["-p", "Demo", "--", "-C", "../Other"], ""),
            (["-p", "Demo", "--", "--directory=../Other"], ""),
            (["-p", "Demo"], "-C ../Other"),
            (["-p", "Demo"], "--directory=../Other"),
            (["-p", "Demo"], "-f OtherSConstruct"),
            (["-p", "Demo", "--", "--"], "-C ../Other"),
        ]
        for argv, sconsflags in cases:
            with self.subTest(argv=argv, sconsflags=sconsflags):
                self.log.unlink(missing_ok=True)
                self.assertEqual(self._clean(argv, sconsflags), 2)
                self.assertFalse(self.log.exists())
                self.assertTrue((self.project / "rtthread.hex").exists())

    def test_clean_refuses_unadapted_project(self) -> None:
        self.sconstruct.write_text(
            ScaffoldPatchTest.SCONSTRUCT, encoding="utf-8"
        )
        self.assertEqual(self._clean(["-p", "Demo"]), 2)
        self.assertFalse(self.log.exists())
        self.assertTrue((self.project / "rtthread.hex").exists())

    def test_commented_variant_dir_is_not_treated_as_guard(self) -> None:
        text = self.sconstruct.read_text(encoding="utf-8")
        text = "\n".join(
            ("# " + line) if "variant_dir" in line else line
            for line in text.splitlines()
        )
        self.sconstruct.write_text(text + "\n", encoding="utf-8")
        self.assertTrue(cli_mod.build_preflight_issues(self.project))
        self.assertEqual(self._build(["-p", "Demo"]), 2)
        self.assertFalse(self.log.exists())
        self.assertEqual(self._clean(["-p", "Demo"]), 2)
        self.assertFalse(self.log.exists())


class FakePyocdCliTest(unittest.TestCase):
    def setUp(self) -> None:
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name)
        self.project = make_project(self.root, "Demo")
        (self.project / "rtthread.hex").write_bytes(b"firmware")
        self.pack = self.root / "test.pack"
        self.pack.write_bytes(b"pack")
        install_fake_pyocd(self.root)
        self.log = self.root / "pyocd.log"
        self.cfg = Config(
            self.root,
            None,
            self.pack,
            None,
            ("r7ka8p1jf", "r7ka8p1kf"),
            "Demo",
        )

    def tearDown(self) -> None:
        self.temp.cleanup()

    def call(self, func, argv: list[str], mode: str = "titan") -> int:
        env = {"FAKE_PYOCD_MODE": mode, "FAKE_PYOCD_LOG": str(self.log)}
        with mock.patch.dict(os.environ, env), quiet():
            return func(self.cfg, argv)

    def test_flash_uses_hardened_command_and_selected_probe(self) -> None:
        rc = self.call(
            cli_mod._cmd_flash, ["-p", "Demo", "--target", "r7ka8p1kf"]
        )
        self.assertEqual(rc, 0)
        invocations = read_json_lines(self.log)
        list_call = next(args for args in invocations if args and args[0] == "list")
        self.assertIn("--no-config", list_call)
        self.assertIn("--color", list_call)
        self.assertIn("--script", list_call)
        self.assertIn(str(NOOP_SCRIPT), list_call)
        flash_call = next(args for args in invocations if args and args[0] == "flash")
        self.assertIn("--no-config", flash_call)
        self.assertIn("--script", flash_call)
        self.assertIn(str(NOOP_SCRIPT), flash_call)
        self.assertEqual(flash_call[flash_call.index("-t") + 1], "r7ka8p1kf")
        self.assertEqual(flash_call[flash_call.index("-u") + 1], "0123456789AB")
        self.assertEqual(flash_call[-1], str(self.project.resolve() / "rtthread.hex"))

    def test_flash_rejects_non_titan_probe(self) -> None:
        with self.assertRaises(ToolkitError):
            self.call(
                cli_mod._cmd_flash,
                ["-p", "Demo", "--target", "r7ka8p1kf"],
                mode="other",
            )
        invocations = read_json_lines(self.log)
        self.assertFalse(any(args and args[0] == "flash" for args in invocations))

    def test_flash_rejects_missing_firmware(self) -> None:
        with self.assertRaises(ToolkitError):
            self.call(
                cli_mod._cmd_flash,
                [
                    "-p",
                    "Demo",
                    "--target",
                    "r7ka8p1kf",
                    "--firmware",
                    "/nonexistent.hex",
                ],
            )

    def test_flash_multiple_probes_requires_and_honors_probe(self) -> None:
        with self.assertRaises(ToolkitError):
            self.call(
                cli_mod._cmd_flash,
                ["-p", "Demo", "--target", "r7ka8p1kf"],
                mode="multiple",
            )
        self.log.unlink(missing_ok=True)
        rc = self.call(
            cli_mod._cmd_flash,
            [
                "-p",
                "Demo",
                "--target",
                "r7ka8p1kf",
                "--probe",
                "BBBBBBBBBBBB",
            ],
            mode="multiple",
        )
        self.assertEqual(rc, 0)
        flash_call = next(
            args for args in read_json_lines(self.log) if args and args[0] == "flash"
        )
        self.assertEqual(flash_call[flash_call.index("-u") + 1], "BBBBBBBBBBBB")

    def test_debug_rejects_unsafe_passthrough_without_running(self) -> None:
        unsafe = [
            ["--target", "r7ka8p1jf"],
            ["-t", "r7ka8p1jf"],
            ["--config", "evil.yaml"],
            ["-O", "target_override=r7ka8p1jf"],
            ["--script", "evil.py"],
            ["--no-config"],
            ["-u", "000000000000"],
            ["--pack", "evil.pack"],
            ["--cbuild-run", "evil.yml"],
            ["-j", "."],
        ]
        for extra in unsafe:
            with self.subTest(extra=extra):
                with self.assertRaises(ToolkitError):
                    self.call(
                        cli_mod._cmd_debug,
                        ["-p", "Demo", "--target", "r7ka8p1kf", "--", *extra],
                    )
        invocations = read_json_lines(self.log)
        self.assertFalse(any(args and args[0] == "gdbserver" for args in invocations))

    def test_debug_safe_passthrough(self) -> None:
        rc = self.call(
            cli_mod._cmd_debug,
            [
                "-p",
                "Demo",
                "--target",
                "r7ka8p1kf",
                "--",
                "--connect",
                "attach",
                "--port",
                "3334",
                "--persist",
            ],
        )
        self.assertEqual(rc, 0)
        gdb_call = next(
            args for args in read_json_lines(self.log) if args and args[0] == "gdbserver"
        )
        self.assertIn("--no-config", gdb_call)
        self.assertIn("--script", gdb_call)
        self.assertIn(str(NOOP_SCRIPT), gdb_call)
        self.assertEqual(gdb_call[gdb_call.index("-t") + 1], "r7ka8p1kf")
        self.assertEqual(gdb_call[gdb_call.index("-u") + 1], "0123456789AB")
        self.assertEqual(
            gdb_call[gdb_call.index("--connect") + 1],
            "attach",
        )
        self.assertEqual(gdb_call[gdb_call.index("--port") + 1], "3334")

    def test_debug_project_typo_rejected_before_pyocd(self) -> None:
        with self.assertRaises(ToolkitError):
            self.call(cli_mod._cmd_debug, ["Typo", "--target", "r7ka8p1kf"])
        self.assertFalse(self.log.exists())


class CliSafetyTest(unittest.TestCase):
    def run_tb(self, *args: str, cwd: Path | None = None) -> subprocess.CompletedProcess[str]:
        return subprocess.run(
            [str(TOOLKIT / "tb"), *args],
            cwd=str(cwd or ROOT),
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            text=True,
            errors="replace",
            timeout=60,
        )

    def test_flash_requires_target(self) -> None:
        result = self.run_tb("flash")
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("--target", result.stdout)

    def test_flash_rejects_unknown_target_without_hardware_access(self) -> None:
        result = self.run_tb("flash", "--target", "not-a-target")
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("不允许的目标", result.stdout)
        self.assertNotIn("pyOCD 退出码", result.stdout)

    def test_debug_forbids_target_override(self) -> None:
        result = self.run_tb(
            "debug", "--target", "r7ka8p1kf", "--", "-t", "r7ka8p1jf"
        )
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("不允许的 pyOCD 参数", result.stdout)

    def test_debug_requires_pyocd_args_after_separator(self) -> None:
        result = self.run_tb(
            "debug", "--target", "r7ka8p1kf", "--port", "3334"
        )
        self.assertNotEqual(result.returncode, 0)

    def test_clean_unknown_positional_project_is_rejected(self) -> None:
        result = self.run_tb("clean", "ThisProjectDoesNotExist")
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("找不到工程", result.stdout)

    def test_build_unknown_positional_project_is_rejected(self) -> None:
        result = self.run_tb("build", "ThisProjectDoesNotExist")
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("找不到工程", result.stdout)

    def test_help_and_list_json(self) -> None:
        result = self.run_tb("build", "--help")
        self.assertEqual(result.returncode, 0, result.stdout)
        listing = self.run_tb("list", "--json")
        self.assertEqual(listing.returncode, 0, listing.stdout)
        data = json.loads(listing.stdout)
        self.assertIn("projects", data)

    def test_version_bump(self) -> None:
        import tbtool

        self.assertEqual(tbtool.__version__, "0.3.4")
        result = self.run_tb("--version")
        self.assertEqual(result.returncode, 0, result.stdout)
        self.assertIn("0.3.4", result.stdout)

    @unittest.skipUnless(sys.platform == "darwin", "serial termios test targets macOS")
    def test_serial_monitor_reads_and_logs_pty(self) -> None:
        master, slave = pty.openpty()
        try:
            with tempfile.TemporaryDirectory() as tmp:
                log = Path(tmp) / "serial.log"
                process = subprocess.Popen(
                    [
                        str(TOOLKIT / "tb"),
                        "serial",
                        "--port",
                        os.ttyname(slave),
                        "--duration",
                        "1.5",
                        "--wait-timeout",
                        "3",
                        "--no-stdin",
                        "--log",
                        str(log),
                    ],
                    cwd=str(ROOT),
                    stdout=subprocess.PIPE,
                    stderr=subprocess.STDOUT,
                )
                time.sleep(0.8)
                os.write(master, b"hello-titan\r\n")
                output, _ = process.communicate(timeout=15)
                self.assertEqual(process.returncode, 0, output)
                self.assertIn(b"hello-titan", output)
                self.assertEqual(log.read_bytes(), b"hello-titan\r\n")
        finally:
            os.close(master)
            os.close(slave)


class TimeArgumentTest(unittest.TestCase):
    def test_non_finite_and_non_positive_rejected(self) -> None:
        for bad in ("nan", "inf", "-inf", "0", "-1"):
            with self.subTest(bad=bad):
                with self.assertRaises(argparse.ArgumentTypeError):
                    cli_mod._positive_float(bad)
        self.assertEqual(cli_mod._positive_float("1.5"), 1.5)


class HoldCommandTest(unittest.TestCase):
    def test_hold_probe_is_forwarded(self) -> None:
        cfg = Config(
            ROOT,
            None,
            None,
            None,
            ("r7ka8p1kf",),
            "Demo",
            toolkit_dir=TOOLKIT,
        )
        with mock.patch.object(cli_mod.subprocess, "call", return_value=0) as call, quiet():
            rc = cli_mod._cmd_hold(cfg, ["--duration", "1", "--probe", "AAAA"])
        self.assertEqual(rc, 0)
        command = call.call_args.args[0]
        self.assertIn("--probe", command)
        self.assertEqual(command[command.index("--probe") + 1], "AAAA")


class KeepaliveClassificationTest(unittest.TestCase):
    def test_holder_classification(self) -> None:
        self.assertEqual(
            classify_holder_command(
                "/usr/bin/python3 scripts/hold-titanboard-serial.py"
            ),
            "hold",
        )
        self.assertEqual(
            classify_holder_command("/venv/bin/python -m tbtool.cli serial"),
            "serial",
        )
        self.assertEqual(classify_holder_command("scripts/tb serial"), "serial")
        self.assertEqual(classify_holder_command("screen /dev/cu.usbmodem1"), "unknown")


class SerialCommandTest(unittest.TestCase):
    def test_serial_forwards_probe_uid(self) -> None:
        cfg = Config(
            ROOT,
            None,
            None,
            None,
            ("r7ka8p1kf",),
            "Demo",
            toolkit_dir=TOOLKIT,
        )
        with mock.patch.object(
            cli_mod, "run_serial_monitor", return_value=0
        ) as monitor, quiet():
            rc = cli_mod._cmd_serial(cfg, ["--probe", "AAAA", "--duration", "1"])
        self.assertEqual(rc, 0)
        self.assertEqual(monitor.call_args.kwargs.get("probe_uid"), "AAAA")


class SerialWaitFailureTest(unittest.TestCase):
    def test_wait_for_port_fails_fast_when_uid_cannot_be_confirmed(self) -> None:
        from tbtool import serial_tool

        probes = [ProbeSerial("", "/dev/cu.usbmodemABC12")]
        with mock.patch.object(
            serial_tool, "scan_probe_serials", return_value=(probes, None)
        ), mock.patch.object(
            serial_tool.time, "sleep", side_effect=AssertionError("must not retry")
        ):
            with self.assertRaises(ToolkitError) as caught, quiet():
                serial_tool._wait_for_port(None, 30, "ABC12")
        self.assertIn("--port", str(caught.exception))

    def test_wait_for_port_fails_fast_on_ambiguous_two_boards(self) -> None:
        from tbtool import serial_tool

        probes = [
            ProbeSerial("AAAA", "/dev/cu.usbmodemAAAA1"),
            ProbeSerial("BBBB", "/dev/cu.usbmodemBBBB1"),
        ]
        with mock.patch.object(serial_tool.sys, "platform", "darwin"), mock.patch.object(
            serial_tool, "scan_probe_serials", return_value=(probes, None)
        ), mock.patch.object(
            serial_tool.time, "sleep", side_effect=AssertionError("must not retry")
        ):
            with self.assertRaises(ToolkitError) as caught, quiet():
                serial_tool._wait_for_port(None, 30)
        message = str(caught.exception)
        self.assertIn("--probe", message)
        self.assertIn("--port", message)

    def test_serial_send_two_then_one_board_never_opens_or_writes(self) -> None:
        from tbtool import serial_tool

        first = ProbeSerial("AAAA", "/dev/cu.usbmodemAAAA1")
        second = ProbeSerial("BBBB", "/dev/cu.usbmodemBBBB1")
        scans = mock.Mock(side_effect=[([first, second], None), ([first], None)])
        with mock.patch.object(serial_tool.sys, "platform", "darwin"), mock.patch.object(
            serial_tool, "scan_probe_serials", scans
        ), mock.patch.object(
            serial_tool.time, "sleep", side_effect=AssertionError("must not retry")
        ), mock.patch.object(
            serial_tool.os, "open", side_effect=AssertionError("must not open")
        ) as opened, mock.patch.object(
            serial_tool, "_write_all", side_effect=AssertionError("must not write")
        ) as write_all:
            with self.assertRaises(ToolkitError), quiet():
                serial_tool.monitor(
                    port=None,
                    wait_timeout=30,
                    use_stdin=False,
                    send=["x"],
                )
        self.assertEqual(scans.call_count, 1)
        opened.assert_not_called()
        write_all.assert_not_called()

    def test_serial_interactive_ambiguity_fails_fast(self) -> None:
        from tbtool import serial_tool

        probes = [
            ProbeSerial("AAAA", "/dev/cu.usbmodemAAAA1"),
            ProbeSerial("BBBB", "/dev/cu.usbmodemBBBB1"),
        ]
        with mock.patch.object(serial_tool.sys, "platform", "darwin"), mock.patch.object(
            serial_tool, "scan_probe_serials", return_value=(probes, None)
        ), mock.patch.object(
            serial_tool.time, "sleep", side_effect=AssertionError("must not retry")
        ), mock.patch.object(
            serial_tool.os, "open", side_effect=AssertionError("must not open")
        ) as opened:
            with self.assertRaises(ToolkitError), quiet():
                serial_tool.monitor(port=None, wait_timeout=30)
        opened.assert_not_called()

    def test_serial_zero_devices_then_device_waits_and_selects(self) -> None:
        from tbtool import serial_tool

        probe = ProbeSerial("AAAA", "/dev/cu.usbmodemAAAA1")
        scans = mock.Mock(side_effect=[([], None), ([probe], None)])
        sleep = mock.Mock()
        with mock.patch.object(serial_tool.sys, "platform", "darwin"), mock.patch.object(
            serial_tool, "scan_probe_serials", scans
        ), mock.patch.object(serial_tool.time, "sleep", sleep), quiet():
            port = serial_tool._wait_for_port(None, 30)
        self.assertEqual(port, "/dev/cu.usbmodemAAAA1")
        self.assertGreaterEqual(sleep.call_count, 1)

    def test_serial_explicit_port_bypasses_scan(self) -> None:
        from tbtool import serial_tool

        with tempfile.TemporaryDirectory() as tmp:
            device = Path(tmp) / "tty.test"
            device.write_bytes(b"")
            with mock.patch.object(
                serial_tool,
                "scan_probe_serials",
                side_effect=AssertionError("must not scan"),
            ), quiet():
                port = serial_tool._wait_for_port(str(device), 30)
        self.assertEqual(port, str(device))

    def test_serial_known_uid_selected_and_unknown_serial_fails_fast(self) -> None:
        from tbtool import serial_tool

        probes = [
            ProbeSerial("AAAA", "/dev/cu.usbmodemAAAA1"),
            ProbeSerial("BBBB", "/dev/cu.usbmodemBBBB1"),
        ]
        with mock.patch.object(serial_tool.sys, "platform", "darwin"), mock.patch.object(
            serial_tool, "scan_probe_serials", return_value=(probes, None)
        ), mock.patch.object(
            serial_tool.time, "sleep", side_effect=AssertionError("must not retry")
        ), quiet():
            port = serial_tool._wait_for_port(None, 30, "BBBB")
        self.assertEqual(port, "/dev/cu.usbmodemBBBB1")

        unknown = [ProbeSerial("", "/dev/cu.usbmodemABC12")]
        with mock.patch.object(serial_tool.sys, "platform", "darwin"), mock.patch.object(
            serial_tool, "scan_probe_serials", return_value=(unknown, None)
        ), mock.patch.object(
            serial_tool.time, "sleep", side_effect=AssertionError("must not retry")
        ):
            with self.assertRaises(ToolkitError) as caught, quiet():
                serial_tool._wait_for_port(None, 30, "ABC12")
        message = str(caught.exception)
        self.assertIn("--port", message)
        self.assertNotIn("或用 --probe", message)


class HoldHintTest(unittest.TestCase):
    def test_hold_reports_serial_port_hint_for_missing_serial(self) -> None:
        import importlib.util

        path = TOOLKIT / "hold-titanboard-serial.py"
        spec = importlib.util.spec_from_file_location("tb_hold_script_test", path)
        self.assertIsNotNone(spec)
        assert spec is not None and spec.loader is not None
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        probes = [ProbeSerial("", "/dev/cu.usbmodemABC12")]
        err = io.StringIO()
        with mock.patch.object(
            module, "scan_probe_serials", return_value=(probes, None)
        ), contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(err):
            rc = module.main(["--probe", "ABC12", "--wait-timeout", "1"])
        self.assertEqual(rc, 1)
        message = err.getvalue()
        self.assertIn("tb hold 不支持 --port", message)
        self.assertIn("tb serial --port", message)


class KeepaliveContextTest(unittest.TestCase):
    def setUp(self) -> None:
        self.cfg = Config(
            ROOT,
            None,
            None,
            None,
            ("r7ka8p1kf",),
            "Demo",
            toolkit_dir=TOOLKIT,
        )

    def test_unknown_holder_is_rejected(self) -> None:
        holder = SerialHolderInfo("port", "123", "screen /dev/cu.usbmodem1", "unknown")
        with mock.patch.object(
            keepalive_mod, "_inspect_holders", return_value=("port", [holder])
        ), self.assertRaises(ToolkitError), quiet():
            with keepalive_mod.keep_serial_open(self.cfg, True, 1):
                pass

    def test_spawn_hold_forwards_probe_uid(self) -> None:
        script = TOOLKIT / "hold-titanboard-serial.py"
        with mock.patch.object(keepalive_mod.subprocess, "Popen") as popen:
            keepalive_mod._spawn_hold(self.cfg, script, 5.0, "AAAA")
        command = popen.call_args.args[0]
        self.assertIn("--probe", command)
        self.assertEqual(command[command.index("--probe") + 1], "AAAA")
        self.assertIn("--wait-timeout", command)
        with mock.patch.object(keepalive_mod.subprocess, "Popen") as popen2:
            keepalive_mod._spawn_hold(self.cfg, script, 5.0, None)
        self.assertNotIn("--probe", popen2.call_args.args[0])

    def test_inspect_holders_rejects_unconfirmable_probe_uid(self) -> None:
        probes = [ProbeSerial("", "/dev/cu.usbmodemABC12")]
        with mock.patch.object(
            keepalive_mod, "scan_probe_serials", return_value=(probes, None)
        ):
            with self.assertRaises(ToolkitError) as caught:
                keepalive_mod._inspect_holders("ABC12")
        self.assertIn("--port", str(caught.exception))

    def test_inspect_holders_uses_selected_probe_port(self) -> None:
        probes = [
            ProbeSerial("AAAA", "/dev/a"),
            ProbeSerial("BBBB", "/dev/b"),
        ]
        with mock.patch.object(
            keepalive_mod, "scan_probe_serials", return_value=(probes, None)
        ), mock.patch.object(
            keepalive_mod,
            "serial_holders",
            side_effect=lambda port: {"/dev/a": ["111"], "/dev/b": ["222"]}.get(port, []),
        ), mock.patch.object(
            keepalive_mod, "_process_command", side_effect=lambda pid: f"screen {pid}"
        ):
            port, holders = keepalive_mod._inspect_holders("BBBB")
        self.assertEqual(port, "/dev/b")
        self.assertEqual([holder.pid for holder in holders], ["222"])

    def test_recognized_holder_is_reused(self) -> None:
        holder = SerialHolderInfo(
            "port",
            "123",
            "/usr/bin/python3 scripts/hold-titanboard-serial.py",
            "hold",
        )
        with mock.patch.object(
            keepalive_mod, "_inspect_holders", return_value=("port", [holder])
        ), quiet():
            with keepalive_mod.keep_serial_open(self.cfg, True, 1) as reused:
                self.assertTrue(reused)


if __name__ == "__main__":
    unittest.main()
