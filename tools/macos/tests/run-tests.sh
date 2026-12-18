#!/usr/bin/env bash
#
# TitanBoard 工具链自测（不烧录、不写入开发板）。
set -euo pipefail

TOOLKIT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"

PYTHON=""
for candidate in \
    "${TOOLKIT_DIR}/.venv/bin/python" \
    "${TOOLKIT_DIR}/../../.venv/bin/python"
do
    if [ -x "${candidate}" ]; then
        PYTHON="${candidate}"
        break
    fi
done
if [ -z "${PYTHON}" ]; then
    PYTHON="$(command -v python3)"
fi

echo "[tests] Python: ${PYTHON}"
export PYTHONDONTWRITEBYTECODE=1
cd "${TOOLKIT_DIR}"
PYTHONPATH="${TOOLKIT_DIR}${PYTHONPATH:+:${PYTHONPATH}}" \
    "${PYTHON}" -m unittest discover -s "${TOOLKIT_DIR}/tests" -p 'test_*.py' -v
