#!/usr/bin/env bash
#
# 在“只有工具链、没有任何工程”的临时目录中运行自测。
# 不复制 projects/、rt-thread/、libraries/、config/local.env、toolchains/ 或 .venv/，
# 以检查隐藏依赖。
set -euo pipefail

TOOLKIT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
TMP="$(mktemp -d "${TMPDIR:-/tmp}/tb-standalone.XXXXXX")"
cleanup() {
    rm -rf -- "${TMP:?}"
}
trap cleanup EXIT

DEST="${TMP}/tools/macos"
mkdir -p "${DEST}/config" "${DEST}/tests"
for file in tb env.sh hold-titanboard-serial.py pyocd_noop.py; do
    cp "${TOOLKIT_DIR}/${file}" "${DEST}/${file}"
done
cp -R "${TOOLKIT_DIR}/tbtool" "${DEST}/tbtool"
cp -R "${TOOLKIT_DIR}/tests/." "${DEST}/tests/"
mkdir -p "${TMP}/config"

if [ -n "${SDK_ROOT:-}" ]; then
    printf 'export SDK_ROOT=%q\n' "${SDK_ROOT}" > "${TMP}/config/local.env"
fi

echo "[standalone] 临时工具链目录: ${DEST}"
echo "[standalone] 不包含 projects/、rt-thread/、libraries/、.venv/、toolchains/"
cd "${TMP}"
bash "${DEST}/tests/run-tests.sh"
echo "[standalone] 独立环境自测通过。"
