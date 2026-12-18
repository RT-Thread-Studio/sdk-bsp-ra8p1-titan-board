"""Copy an SDK example into the workspace and adapt its build files for macOS."""
from __future__ import annotations

import ast
import io
import os
import re
import shutil
import tokenize
from pathlib import Path

from .common import ToolkitError
from .config import Config


_NAME_RE = re.compile(r"^[A-Za-z0-9_][A-Za-z0-9_.-]*$")
_IGNORED_NAMES = {".git", ".DS_Store", ".vscode", "__pycache__", "build", ".sconsign.dblite"}
_IGNORED_SUFFIXES = (".o", ".d", ".pyc", ".hex", ".elf", ".bin", ".map")


def validate_project_name(name: str) -> None:
    if not name or name in {".", ".."} or not _NAME_RE.fullmatch(name):
        raise ToolkitError(
            "工程名只能包含字母、数字、下划线、点和连字符，且不能以点/连字符开头。"
        )


def resolve_source_example(cfg: Config, example: str) -> Path:
    if not cfg.sdk_root:
        raise ToolkitError("未设置 SDK_ROOT，无法从 SDK 示例创建工程。")
    project_root = (cfg.sdk_root / "project").resolve()
    candidate = (project_root / example).resolve()
    try:
        candidate.relative_to(project_root)
    except ValueError as exc:
        raise ToolkitError(f"示例路径必须位于 SDK 的 project/ 之下：{example}") from exc
    if not candidate.is_dir() or not (candidate / "SConstruct").is_file():
        raise ToolkitError(
            f"SDK 中找不到示例 '{example}'（需要包含 SConstruct）。可用示例见 `tb list --sdk`。"
        )
    return candidate


def _ignore(_directory: str, names: list[str]) -> set[str]:
    ignored: set[str] = set()
    for name in names:
        if name in _IGNORED_NAMES or name.endswith(_IGNORED_SUFFIXES):
            ignored.add(name)
        elif name in {"rt-thread", "libraries"} and os.path.islink(
            os.path.join(_directory, name)
        ):
            # SDK links created by `tb setup` must not be dereferenced into the
            # new project; `tb new` recreates them as links to SDK_ROOT.
            ignored.add(name)
    return ignored


def copy_example(source: Path, destination: Path) -> None:
    shutil.copytree(source, destination, ignore=_ignore, symlinks=False)


_SCONSTRUCT_MINGW_NEW = """if sys.platform == 'win32':
    host_tools = ['mingw']
else:
    host_tools = ['gcc', 'gnulink', 'as']

env = Environment(tools = host_tools,"""
_SCONSTRUCT_MINGW_RE = re.compile(
    r"(?m)^env\s*=\s*Environment\(tools\s*=\s*\['mingw'\],$"
)
_SCONSTRUCT_PREPEND_RE = re.compile(
    r"(?m)^env\.PrependENVPath\('PATH', rtconfig\.EXEC_PATH\)$"
)
_SCONSTRUCT_PREPEND_NEW = """if rtconfig.EXEC_PATH:
    env.PrependENVPath('PATH', rtconfig.EXEC_PATH)"""
_SCONSTRUCT_LIBS_RE = re.compile(
    r"(?m)^objs\.extend\(SConscript\(os\.path\.join\(libraries_path_prefix, "
    r"'HAL_Drivers', 'SConscript'\)\)\)$"
)
_SCONSTRUCT_LIBS_NEW = """objs.extend(SConscript(os.path.join(libraries_path_prefix, 'HAL_Drivers', 'SConscript'),
                       variant_dir='build/libraries/HAL_Drivers',
                       duplicate=0))"""
_SCONSTRUCT_EMESSAGE_OLD = 'print("Error message:", e.message)'
_SCONSTRUCT_EMESSAGE_NEW = 'print("Error message:", e)'

_RTCONFIG_EXEC_RE = re.compile(
    r"(?m)^    EXEC_PATH   = r'C:\\Users\\XXYYZZ'$"
)
_RTCONFIG_EXEC_NEW = """    if os.name == 'nt':
        EXEC_PATH   = r'C:\\Users\\XXYYZZ'
    else:
        # macOS / Linux: rely on PATH or RTT_EXEC_PATH (set by tools/macos/tb).
        EXEC_PATH   = ''"""


def patch_sconstruct(text: str) -> tuple[str, list[str], list[str]]:
    """Return (patched text, applied(), unresolved()). Idempotent."""
    applied: list[str] = []
    if _SCONSTRUCT_EMESSAGE_OLD in text:
        text = text.replace(_SCONSTRUCT_EMESSAGE_OLD, _SCONSTRUCT_EMESSAGE_NEW)
        applied.append("SConstruct: 修复 Python 3 的 e.message")
    if _SCONSTRUCT_MINGW_RE.search(text):
        text = _SCONSTRUCT_MINGW_RE.sub(lambda _match: _SCONSTRUCT_MINGW_NEW, text, count=1)
        applied.append("SConstruct: 非 Windows 使用 gcc 主机工具")
    if _SCONSTRUCT_PREPEND_RE.search(text):
        text = _SCONSTRUCT_PREPEND_RE.sub(
            lambda _match: _SCONSTRUCT_PREPEND_NEW, text, count=1
        )
        applied.append("SConstruct: EXEC_PATH 为空时不调用 PrependENVPath")
    if _SCONSTRUCT_LIBS_RE.search(text):
        text = _SCONSTRUCT_LIBS_RE.sub(
            lambda _match: _SCONSTRUCT_LIBS_NEW, text, count=1
        )
        applied.append("SConstruct: SDK libraries 的对象文件写入 build/libraries")
    unresolved: list[str] = []
    if _SCONSTRUCT_MINGW_RE.search(text):
        unresolved.append("SConstruct 仍包含 tools = ['mingw']")
    if "e.message" in text:
        unresolved.append("SConstruct 仍包含 e.message")
    if _SCONSTRUCT_PREPEND_RE.search(text):
        unresolved.append("SConstruct 仍包含无条件的 PrependENVPath")
    if _SCONSTRUCT_LIBS_RE.search(text):
        unresolved.append("SConstruct 仍会把 SDK libraries 的对象文件写到参考目录")
    return text, applied, unresolved


def patch_rtconfig(text: str) -> tuple[str, list[str], list[str]]:
    """Return (patched text, applied(), unresolved()). Idempotent."""
    applied: list[str] = []
    if _RTCONFIG_EXEC_RE.search(text):
        text = _RTCONFIG_EXEC_RE.sub(
            lambda _match: _RTCONFIG_EXEC_NEW, text, count=1
        )
        applied.append("rtconfig.py: macOS 下不再硬编码 Windows EXEC_PATH")
    unresolved: list[str] = []
    if _RTCONFIG_EXEC_RE.search(text):
        unresolved.append("rtconfig.py 仍硬编码 Windows EXEC_PATH")
    return text, applied, unresolved


_SCONSTRUCT_SKIP_TOKENS = {
    tokenize.COMMENT,
    tokenize.NL,
    tokenize.NEWLINE,
    tokenize.INDENT,
    tokenize.DEDENT,
    tokenize.ENCODING,
    tokenize.ENDMARKER,
}
_HAL_DRIVERS_VARIANT = "build/libraries/HAL_Drivers"


def _string_token_value(token: tokenize.TokenInfo) -> str | None:
    if token.type != tokenize.STRING:
        return None
    try:
        value = ast.literal_eval(token.string)
    except (SyntaxError, ValueError):
        return None
    return value if isinstance(value, str) else None


def _has_guarded_hal_drivers_call(text: str) -> bool:
    """True if an active SConscript(HAL_Drivers) call has variant_dir set.

    Python tokenization is used so comments (including a commented-out
    variant_dir line) and string literals cannot satisfy the check.
    """
    try:
        all_tokens = list(tokenize.generate_tokens(io.StringIO(text).readline))
    except (tokenize.TokenError, IndentationError, SyntaxError):
        return False
    tokens = [tok for tok in all_tokens if tok.type not in _SCONSTRUCT_SKIP_TOKENS]
    for index, token in enumerate(tokens):
        if token.type != tokenize.NAME or token.string != "SConscript":
            continue
        if index + 1 >= len(tokens) or tokens[index + 1].string != "(":
            continue
        depth = 0
        call_tokens: list[tokenize.TokenInfo] = []
        closed = False
        for candidate in tokens[index + 1 :]:
            call_tokens.append(candidate)
            if candidate.string == "(":
                depth += 1
            elif candidate.string == ")":
                depth -= 1
                if depth == 0:
                    closed = True
                    break
        if not closed:
            continue
        if not any(
            _string_token_value(tok) == "HAL_Drivers" for tok in call_tokens
        ):
            continue
        for position, tok in enumerate(call_tokens):
            if tok.type != tokenize.NAME or tok.string != "variant_dir":
                continue
            following = position + 1
            if following >= len(call_tokens) or call_tokens[following].string != "=":
                continue
            following += 1
            if following < len(call_tokens) and call_tokens[following].string == "(":
                following += 1
            if following < len(call_tokens) and (
                _string_token_value(call_tokens[following]) == _HAL_DRIVERS_VARIANT
            ):
                return True
    return False


def build_preflight_issues(project_dir: Path) -> list[str]:
    """Return blocking reasons before SCons could write into the shared SDK tree."""
    sconstruct = project_dir / "SConstruct"
    if not sconstruct.is_file():
        return ["缺少 SConstruct，无法确认构建不会写入共享 SDK。"]
    try:
        text = sconstruct.read_text(encoding="utf-8")
    except OSError as exc:
        return [f"无法读取 SConstruct：{exc}"]
    _patched, applied, unresolved = patch_sconstruct(text)
    library_hazard = [
        message
        for message in (*applied, *unresolved)
        if "SDK libraries" in message
    ]
    if "HAL_Drivers" in text and not _has_guarded_hal_drivers_call(text):
        library_hazard = ["SConstruct 未能确认 HAL_Drivers 的有效 variant_dir"]
    if not library_hazard:
        return []
    return [
        "SConstruct 未将 SDK `libraries/HAL_Drivers` 的对象文件重定向到 "
        "`build/libraries/HAL_Drivers`（缺少有效的 variant_dir；注释内容不算）；"
        "直接构建会向共享 SDK 参考目录写入 .o/.d/.a 等产物。"
    ]


def adapt_build_files(project_dir: Path) -> tuple[list[str], list[str]]:
    """Patch SConstruct and rtconfig.py in place; return (applied, unresolved)."""
    applied: list[str] = []
    unresolved: list[str] = []
    for name, patcher in (
        ("SConstruct", patch_sconstruct),
        ("rtconfig.py", patch_rtconfig),
    ):
        path = project_dir / name
        if not path.is_file():
            unresolved.append(f"缺少 {name}")
            continue
        text = path.read_text(encoding="utf-8")
        new_text, done, missing = patcher(text)
        if new_text != text:
            path.write_text(new_text, encoding="utf-8")
        applied.extend(done)
        unresolved.extend(missing)
    return applied, unresolved
