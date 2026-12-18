#!/usr/bin/env bash
#
# TitanBoard macOS 工具链环境解析（由 tools/macos/tb 通过 Python 读取，也可手工 source）。
#
# 只定义/导出配置变量，不执行构建、烧录或任何联网动作。
# 支持两种布局：
#   * workspace：工具在 <workspace>/tools/macos 或 <workspace>/scripts，工程在 projects/
#   * sdk：工具在 <sdk>/tools/macos，工程在 <sdk>/project（官方 SDK 目录）
# 可被调用方或本地配置（workspace/config/local.env 或 tools/macos/config/local.env）
# 覆盖。

_TB_TOOLKIT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
TB_TOOLKIT_DIR="${_TB_TOOLKIT_DIR}"
export TB_TOOLKIT_DIR

if [ "$(basename "${_TB_TOOLKIT_DIR}")" = "macos" ] && [ "$(basename "$(dirname "${_TB_TOOLKIT_DIR}")")" = "tools" ]; then
    _TB_WORKSPACE="$(cd "${_TB_TOOLKIT_DIR}/../.." && pwd)"
    WORKSPACE_DIR="${_TB_WORKSPACE}"
    if [ -d "${_TB_WORKSPACE}/rt-thread" ] && [ -d "${_TB_WORKSPACE}/libraries" ] && [ -d "${_TB_WORKSPACE}/project" ]; then
        TB_LAYOUT="sdk"
        TB_PROJECTS_SUBDIR="project"
        TB_CONFIG_DIR="${_TB_TOOLKIT_DIR}/config"
        if [ -z "${SDK_ROOT:-}" ]; then
            SDK_ROOT="${_TB_WORKSPACE}"
        fi
    else
        TB_LAYOUT="workspace"
        TB_PROJECTS_SUBDIR="projects"
        TB_CONFIG_DIR="${_TB_WORKSPACE}/config"
    fi
else
    # 兼容旧的 <workspace>/scripts 布局及临时测试布局。
    WORKSPACE_DIR="$(cd "${_TB_TOOLKIT_DIR}/.." && pwd)"
    TB_LAYOUT="workspace"
    TB_PROJECTS_SUBDIR="projects"
    TB_CONFIG_DIR="${WORKSPACE_DIR}/config"
fi
export WORKSPACE_DIR TB_LAYOUT TB_PROJECTS_SUBDIR TB_CONFIG_DIR

# 参考资料目录（只读原始资料）。可被调用方或本地配置覆盖。
TB_REFERENCE_DIR="${TB_REFERENCE_DIR:-}"

# 当前允许的 pyOCD 双核目标（只能缩小 tbtool/hardware.py 中的固定支持列表）。
# 安全约束：无默认目标。
ALLOWED_TARGETS="${ALLOWED_TARGETS:-r7ka8p1jf r7ka8p1kf}"

# 默认工程（仅在 -p/TB_PROJECT/当前目录都无法确定工程时使用）。
TB_DEFAULT_PROJECT="${TB_DEFAULT_PROJECT:-Titan_basic_blink_led}"

# 载入可选的本地配置（路径由布局决定）。
if [ -f "${TB_CONFIG_DIR}/local.env" ]; then
    # shellcheck disable=SC1090
    . "${TB_CONFIG_DIR}/local.env"
fi

# 未显式配置参考目录时，优先从 SDK_ROOT 的父目录推导；其次查找工作区相邻的
# TitanBoard开发板资料 目录；都没有时留空。
if [ -z "${TB_REFERENCE_DIR}" ]; then
    if [ -n "${SDK_ROOT:-}" ] && [ -d "${SDK_ROOT%/*}/PyOCD_0.2.9" ]; then
        TB_REFERENCE_DIR="${SDK_ROOT%/*}"
    elif [ -d "${WORKSPACE_DIR}/../TitanBoard开发板资料" ]; then
        TB_REFERENCE_DIR="$(cd "${WORKSPACE_DIR}/.." && pwd -P)/TitanBoard开发板资料"
    else
        TB_REFERENCE_DIR=""
    fi
fi
export TB_REFERENCE_DIR

# pyOCD 默认直接传入的 DFP pack；本地配置优先，否则基于参考目录推导。
if [ -z "${PYOCD_PACK:-}" ] && [ -n "${TB_REFERENCE_DIR}" ]; then
    PYOCD_PACK="${TB_REFERENCE_DIR}/PyOCD_0.2.9/packs/Renesas.RA_DFP.6.1.0.pack"
fi
PYOCD_PACK="${PYOCD_PACK:-}"
export PYOCD_PACK
export ALLOWED_TARGETS
export TB_DEFAULT_PROJECT
