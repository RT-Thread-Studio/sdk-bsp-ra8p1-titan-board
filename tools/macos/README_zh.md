# TitanBoard macOS 工具链

面向 **Apple Silicon macOS** + **RT-Thread** 的 TitanBoard（RA8P1）开发工具链。
支持两种布局：

| 布局 | 工具位置 | SDK 根 | 工程目录 | 本地配置 |
| --- | --- | --- | --- | --- |
| 官方 SDK 布局 | `<sdk>/tools/macos/` | `<sdk>`（仓库根） | `<sdk>/project/` | `tools/macos/config/local.env` |
| 独立工作区布局 | `<workspace>/tools/macos/` | 外部 `SDK_ROOT` | `<workspace>/projects/` | `config/local.env` |

工具会自动识别布局。把本 `tools/macos/` 目录复制进官方 SDK 仓库即可使用
官方 SDK 布局；`scripts/tb` 与旧 `scripts/*.sh` 只是兼容入口，官方仓库内不需要它们。

硬件、探针、串口与排障细节见 [docs/macOS-development.md](../../docs/macOS-development.md)。

## 依赖

- Apple Silicon macOS
- Python 3.9+
- `scons`、`pyocd`、`arm-none-eabi-gcc` / `arm-none-eabi-gdb`
  - 可位于仓库根或 `tools/macos/` 下的 `.venv/bin`、`toolchains/arm-gnu-toolchain/bin`，
    或直接使用 `PATH`
  - 官方 SDK 布局建议放在 `tools/macos/.venv` 与 `tools/macos/toolchains`，
    这些目录已被工具目录的 `.gitignore` 忽略
- Renesas RA DFP pack（`Renesas.RA_DFP.6.1.0.pack`），用于 doctor/flash/debug/`targets`
  - 工具不捆绑 pack；请在本地配置中设置 `PYOCD_PACK`，或提供可推导的参考目录

## 快速开始（官方 SDK 布局）

```bash
# 在 SDK 仓库根目录执行
cp tools/macos/config/local.env.example tools/macos/config/local.env
# 按需编辑 tools/macos/config/local.env，填写 PYOCD_PACK 等

./tools/macos/tb doctor
./tools/macos/tb setup
./tools/macos/tb list --sdk

./tools/macos/tb new Blink --from Titan_basic_blink_led
./tools/macos/tb build -p Blink -j8 -s
./tools/macos/tb clean -p Blink -- --dry-run
```

## 快速开始（独立工作区布局）

```bash
cp config/local.env.example config/local.env
# 填写 SDK_ROOT（必要时设置 PYOCD_PACK）

tools/macos/tb doctor
tools/macos/tb setup
tools/macos/tb new Blink --from Titan_basic_blink_led
tools/macos/tb build -p Blink -j8 -s
```

## 硬件：保活、串口与多板选择

RA4M2 CMSIS-DAP 探针在虚拟串口未打开时可能从 USB 消失。请保持一个
`tb serial` / `tb hold`，或给 `tb flash` / `tb debug` 加 `--keepalive`。

pyOCD 报告的探针 UID 就是 CMSIS-DAP 的 USB 序列号；工具用该映射把探针绑定到
对应虚拟串口：

```bash
# 按 UID 保持指定探针在线（多板场景）
./tools/macos/tb hold --probe <UID>
./tools/macos/tb serial --probe <UID> --log serial.log

# 用同一探针烧录/调试；--keepalive 会复用或打开对应串口
./tools/macos/tb flash -p Blink --target r7ka8p1kf --probe <UID> --keepalive
./tools/macos/tb debug -p Blink --target r7ka8p1kf --probe <UID> -- --connect attach
```

只有一块板时可省略 `--probe` 自动选择；多块板同时连接时，`flash`/`debug` 以及
自动串口/保活选择都需要 `--probe`。`tb serial` 自动选择检测到多个候选探针/串口时
**立即失败**（交互与 `--send` 都在打开串口/写入前），并提示 `--probe <UID>` 或
`--port <DEV>`，不会等待后改用剩余板卡；零设备等待、显式 `--port` 优先级与
`--probe` 精确 UID 语义不变。设备已有明确 USB 序列号时必须完全匹配 UID
（大小写不敏感）；`ABC12` 等前缀不会通过端口名子串误选 `ABC123`。设备没有 USB
序列号且显式给出 `--probe` 时，工具不再按端口名猜测：`tb serial` 失败并提示用
`--port <DEV>`；`tb hold` 不支持 `--port`，会提示改用
`tb serial --port <DEV>`（同时保活）或修复 USB 序列号。

## 安全规则

- `tb flash`/`tb debug` **必须**显式给出 `--target r7ka8p1jf` 或 `r7ka8p1kf`，
  没有默认值；请查看芯片丝印确认 JF/KF。
- `ALLOWED_TARGETS` 只能缩小代码中固定的 `SUPPORTED_TARGETS`，不能扩大。
- 只接受 TitanBoard `RA4M2 CMSIS-DAP Probe`。
- pyOCD 始终带 `--no-config`、空用户脚本，并固定 target/probe/pack；工程内
  pyOCD 配置不能篡改目标、探针或 pack。
- `tb clean` 在 `scons -c` 失败、命令行或 `SCONSFLAGS` 带 SCons 预演参数
  （`-n`、`--dry-run`、`--just-print`、`--recon`、`--no-exec`）、带查询/交互参数
  （`-h/--help`、`-H/--help-options`、`-v/--version`、`--interactive/--interact`、`-q/--question`）、或是
  **指定目标的局部清理**（`tb clean ... -- build/x.o`）时，不删除 `rtthread.*`。
  目标解析跳过 `-j 8` 等选项值，也读取 `SCONSFLAGS` 中的目标，并按 SCons 4.x
  语义区分：`SCONSFLAGS.split()` 先于 argv；字面 `--` 之前含 `=` 的 token 是变量
  赋值（如 `DEBUG=1`），不是目标；字面 `--` 之后即使含 `=` 也是显式目标。通过共享
  工程安全检查、SCons 返回 0 且没有上述请求时视为确认的普通完整清理：即使 SCons
  已无对象可删，也会幂等删除残留的 `rtthread.hex/.bin/.elf/.map`。
- `tb build` 与 `tb clean` 在调用 scons 前共用工程安全检查：未适配工程（例如官方
  `project/` 下没有有效 `variant_dir` 的原始示例；注释中的 `variant_dir` 不算）以
  退出码 2 被拒绝；会改变实际工程目录或 SConstruct 的 `-C/--directory`、
  `-f/--file/--makefile/--sconstruct`、`-D`、`-u/--up/--search-up`、`-U` 在 argv 与
  `SCONSFLAGS` 中均拒绝。参数按 SCons 实际顺序解析：`SCONSFLAGS`（空白分词）先于
  argv，`--` 只终止其后的选项，因此末尾 `--` 不能隐藏环境参数。请用
  `tb new NAME --from <示例>` 创建适配后的副本。
- `tb vscode` 生成文件带 SHA-256 记录；人工修改后不会被静默覆盖，需 `--force`。

## 自测

```bash
bash tools/macos/tests/run-tests.sh
SDK_ROOT=<SDK> bash tools/macos/tests/run-standalone.sh
```

`run-standalone.sh` 只复制工具链与测试到临时目录，不包含工程、`.venv`、
`toolchains`，用于检查隐藏的工作区依赖。测试不会烧录或打开真实串口
（串口测试用伪终端）。

## 布局识别

- 工具位于 `<sdk>/tools/macos/` 且仓库根同时存在 `rt-thread/`、`libraries/`、
  `project/` 时，进入官方 SDK 布局，`SDK_ROOT` 默认为仓库根。
- 否则以工具目录的祖父目录作为工作区，工程目录使用 `projects/`。
- `scripts/tb` 只是 `tools/macos/tb` 的兼容包装。

## VS Code 调试

`tb vscode` 会在 launch 配置里写入 `serverpath`、`gdbPath`、`armToolchainPath`
及 pyOCD 启动正则 `overrideGDBServerStartedRegex`。不写工具路径时 cortex-debug
会到 `PATH` 找 pyocd/gdb；pyOCD 0.45.1 输出 `GDB server listening on port ...`，
而 cortex-debug 1.12.1 需要该正则覆盖才能识别就绪。

默认 Arm GNU Toolchain 15.3.1 的 GDB（16.3.90）对本项目 ELF 执行 `-break-insert`
会 SIGSEGV（attach/detach 仍正常）。请在本地配置设置 `TB_GDB_PATH` 指向可用的
`arm-none-eabi-gdb`（例如 Renesas e2 studio 自带的 Arm GNU Toolchain 13.2.Rel1
GDB），然后重新运行 `tb vscode`。根配置和工程配置已用 GDB 13.2 验证：
preLaunchTask 构建 → session → `main` → `src/hal_entry.c:44` 断点 → next → 结束。

## 已知限制

- 默认 GDB 15.3.1 断点会崩溃（见“VS Code 调试”）；需用 `TB_GDB_PATH` 指定可用 GDB。
  尚未在真实 UI 中点击目标选择器，也未验证多探针选择。
- 真实串口控制台、`--keepalive` 从零启动（探针已枚举）、未知占用者拒绝、
  运行中保活接管、官方 main 固件烧录与 GDB server + gdb attach/detach 已完成
  硬件验证；也验证了探针离线时先启动 `--keepalive`、再等待重新插入探针的分支。
- 多板 `--probe` 串口映射已实现并有单元测试与单板硬件验证，但尚未在真实双板
  硬件环境验证。
- 双核示例及其他 SDK 示例仍需逐个验证。
- Python 依赖与 ARM 工具链需单独安装（`PATH`、仓库 `.venv` 或
  `tools/macos/.venv`）。
