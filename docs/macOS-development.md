# TitanBoard RA8P1 macOS 开发手册

本手册面向在 **Apple Silicon macOS** 上开发 **RT-Thread** + **Renesas RA8P1**（TitanBoard
开发板）的工程师，覆盖环境说明、一次性初始化、构建、清理、探针检测、目标选择、
烧录/调试、串口控制台注意事项，以及一次实际观测到的探针掉线问题记录。

> 说明：本手册尽量区分 **已验证事实**、**假设/推断** 与 **未完成事项**。
> 每一项都带有明确的状态标注，避免把"文档里写了"误当成"硬件上验证过"。
>
> 构建/烧录/调试的推荐入口为 `tools/macos/tb`（v0.3.4）。工具自身说明见
> [tools/macos/README_zh.md](../tools/macos/README_zh.md)；本手册保留硬件排查历史
> 与使用细节。
>
> 本手册中的命令以 `tools/macos/tb` 为准。工作区布局的工程目录是 `projects/`，
> 官方 SDK 布局是 `project/`；配置分别为根 `config/local.env` 与
> `tools/macos/config/local.env`。工具会自动识别布局，说明见
> [tools/macos/README_zh.md](../tools/macos/README_zh.md)。
>
> 占位符：`<reference-dir>` 表示 `TB_REFERENCE_DIR`，`<UID>` 表示探针唯一序列号；
> 本机实际路径/UID/PID 不写入公开文档。

---

## 1. 目录布局：官方 SDK 与独立工作区

工具链支持两种布局，命令通用，路径按下表替换：

| 角色 | 官方 SDK 布局 | 独立工作区布局（可选开发工作区） |
| --- | --- | --- |
| SDK 根（`SDK_ROOT`） | 仓库根（含 `rt-thread/`、`libraries/`、`project/`） | `TB_REFERENCE_DIR` 指向的外部只读 SDK |
| 工程目录 | `<sdk>/project/` | `<workspace>/projects/` |
| 工具目录 | `<sdk>/tools/macos/` | `<workspace>/tools/macos/` |
| 本地配置 | `tools/macos/config/local.env` | `config/local.env` |

- **官方 SDK 布局**：SDK 源码、示例工程与 macOS 工具位于同一仓库；构建产物仍必须
  写入工程 `build/`，不得污染 `libraries/`、`rt-thread/`。
- **独立工作区布局**：SDK 与参考资料保持外部只读；`tb new` 从 SDK 的 `project/`
  复制示例到工作区的 `projects/` 后再适配构建。
- **只读资料**：`TB_REFERENCE_DIR` 指向资料目录（独立工作区中包括 SDK 与
  CMSIS-Pack；官方布局中通常仅用于查找 pack 或参考资料）。不修改原始 zip/SDK 源文件；
  仅在确认是构建误产物时清理生成物。
- `tools/macos/tb setup`（或兼容入口 `scripts/setup.sh`）把 `SDK_ROOT` 下的
  `rt-thread/` 与 `libraries/` **符号链接**挂到工程目录下，供 `SConstruct` /
  `rtconfig.py` 使用；缺省处理当前布局的全部工程，也可传入工程名。它不会覆盖
  已纳入版本控制的脚本，也不修改只读参考目录中的源文件。
- 重要：构建时 `libraries/HAL_Drivers/SConscript` 必须带
  `variant_dir='build/libraries/HAL_Drivers'`，否则对象文件会被写进 SDK 参考目录。
  同时构建环境设置 `PYTHONDONTWRITEBYTECODE=1`，避免留下 `__pycache__`。
  `tb doctor` 的 `reference hygiene` 会检查这一点，详见
  [tools/macos/README_zh.md](../tools/macos/README_zh.md) 与 `tb doctor` 输出。
- 本手册的独立工作区示例使用 `Titan_basic_blink_led`、`Titan_basic_key_irq`、
  `Titan_basic_buzzer`；后两项的实测步骤见第 14 节。官方 SDK 的示例以
  `tb list --sdk` 为准（示例构建覆盖见 [sdk-example-build-matrix.md](sdk-example-build-matrix.md)）。

### 官方 SDK 布局（可提交上游的目录）

```text
sdk-bsp-ra8p1-titan-board/
├── docs/
│   └── macOS-development.md      # 本手册
├── libraries/                    # 外设驱动（构建产物不得写入）
├── project/                      # SDK 示例与新建工程
├── rt-thread/                    # RT-Thread 源码（构建产物不得写入）
├── tools/macos/
│   ├── tb                        # 统一入口
│   ├── tbtool/                   # Python 实现（标准库）
│   ├── env.sh                    # 布局识别/配置解析
│   ├── config/local.env.example  # 官方布局本地配置示例；local.env 被忽略
│   ├── tests/                    # 自测与独立环境测试
│   ├── README.md / README_zh.md  # 工具说明
│   ├── pyocd_noop.py             # 注入给 pyOCD 的空用户脚本
│   └── hold-titanboard-serial.py # 只读保活脚本
├── README.md
└── README_zh.md
```

### 独立工作区布局（可选开发工作区）

```text
.
├── README.md
├── AGENTS.md                 # 其他 agent 的硬规则入口
├── CHANGELOG.md
├── config/
│   ├── local.env.example     # 本地配置示例，复制为 local.env 使用（被忽略）
│   └── packs/                # tb setup 创建的 pack 链接（被忽略）
├── docs/
│   ├── macOS-development.md
│   ├── toolkit.md
│   ├── agent-handoff.md
│   ├── verification-log.md
│   ├── sdk-example-build-matrix.md
│   └── reference-materials.md
├── tools/macos/              # 与官方 SDK 布局共用的工具源码
│   ├── tb / tbtool/ / env.sh
│   ├── config/local.env.example
│   ├── tests/
│   ├── README.md / README_zh.md
│   ├── pyocd_noop.py
│   └── hold-titanboard-serial.py
├── scripts/                  # 旧路径兼容包装（不属于官方 SDK 工具目录）
│   ├── tb / env.sh
│   └── setup.sh / build.sh / clean.sh / flash.sh / debug.sh / serial.sh
├── .vscode/                  # 工具链生成的根任务/启动配置
└── projects/
    ├── Titan_basic_blink_led/
    ├── Titan_basic_buzzer/
    └── Titan_basic_key_irq/
        ├── SConstruct        # 已适配 macOS（含 variant_dir）
        ├── rtconfig.py       # 已适配 macOS
        └── .vscode/          # 工具链生成的单工程配置
```

> 状态说明：以上目录结构和命令已经与当前工具链交叉核对。后续调整命令参数时，
> 也应同步更新本手册。

---

## 2. 硬件与软件前提

**已验证 / 已配置（本工作区）**

- **主机**：Apple Silicon macOS。
- **工具链**：Arm GNU Toolchain 15.3.1（`arm-none-eabi`），已配置在
  `toolchains/arm-gnu-toolchain/bin`（Arm 官方 Apple Silicon 发布包，**不纳入 Git**）。
  脚本会自动**优先使用**这套完整工具链。macOS 上**不使用 MinGW**。
- **Python 3.9+ / SCons / pyOCD**：建议放入工作区 `.venv`。本机 Python 3.12.15、
  SCons 4.11.1、pyOCD 0.45.1。`tools/macos/tb` 依次尝试 `tools/macos/.venv/bin/python`、
  仓库根 `.venv/bin/python`，再回退 `python3`；工具（scons/pyocd/arm-none-eabi-gcc）
  按工作区/`tools/macos` 下的 `.venv/bin` 与 `toolchains/` → `PATH` 解析。
- **离线原则**：本工作区**不会联网安装任何依赖**，请自行提前准备好上述工具。

**关于 pyOCD 版本（重要，避免误判）**

- 请**以实际命令为准**，先运行：

  ```bash
  pyocd --version
  ```

  并记录你自己的版本号。
- 参考资料中的 `PyOCD_0.2.9` 只是**参考资料里 CMSIS-Pack 集合的目录名**，
  **并非**当前运行的 pyOCD 版本。两者不要混淆。
- 本机工作区当前使用 pyOCD `0.45.1`；其他开发者仍应以自己执行
  `pyocd --version` 的输出为准。

**假设 / 待核实（需你在本地确认）**

- `toolchains/`、`.venv/` 等未纳入 Git 的目录需要在本地准备妥当。
- 若 `.venv/bin` 中没有对应可执行文件，脚本会回退到 `PATH`，此时请确保
  `scons` / `pyocd` 在 `PATH` 中可用。

---

## 3. 一次性初始化

1. **复制本地配置示例**（`local.env` 已被忽略，不会进入版本库）：

   ```bash
   cp config/local.env.example config/local.env
   ```

   > 官方 SDK 布局使用 `tools/macos/config/local.env`（示例为
   > `tools/macos/config/local.env.example`）；其中 `SDK_ROOT` 默认是 SDK 仓库根。

2. **设置 `SDK_ROOT`**：指向**正确 SDK** 的根目录，该目录必须**同时包含**
   `rt-thread/` 与 `libraries/` 两个子目录：

   ```bash
   export SDK_ROOT="<reference-dir>/<你的 SDK 目录>"
   ```

   > 注意：上面的 `<reference-dir>/...` 只是文档中给出的**示例路径**，
   > **不是可移植的硬性要求**。请替换为你自己的 SDK 实际位置。
   > 若目标目录没有同时包含 `rt-thread/` 与 `libraries/`，`tb setup` 会报错。

3. **检查环境并链接 SDK 到工程**：

   ```bash
   tools/macos/tb doctor
   tools/macos/tb setup
   ```

   `tb setup` 缺省为当前布局的全部工程建链，并在当前配置目录的 `packs/` 建立
   pack 链接；官方 SDK 布局下为 `tools/macos/config/packs/`；
   若脚本缺少可执行权限，可用 `bash tools/macos/tb setup` 运行。

**状态**：`tb setup` 与 `tb doctor` 已在 2026-12-16 验证；本机已完成全部工程的
SDK 符号链接与 pack 链接配置。

---

## 4. 构建与清理

**构建**（通过统一的 `tb build`；附加参数透传给 scons）：

```bash
tools/macos/tb build -p Titan_basic_blink_led -j8 -s
# 在工程目录内可省略 -p；兼容入口 scripts/build.sh 仍可用
```

> **先适配再构建**：不要直接构建 SDK `project/` 中的原始示例；它们没有
> `variant_dir`，会向共享 SDK 的 `libraries/HAL_Drivers/` 写入 `.o`。v0.3.1 起
> `tb build` 会在调用 scons 前检查 SConstruct，未适配工程以退出码 2 拒绝并提示
> 用 `tb new NAME --from <示例>` 创建适配后的副本；v0.3.2 起 `tb clean` 共用同一
> 检查，且只承认非注释的有效 `variant_dir`。build/clean 都拒绝会改变实际工程目录
> 或 SConstruct 的 `-C/--directory`、`-f/--file/--makefile/--sconstruct`、`-D`、
> `-u/--up/--search-up`、`-U`（含 `SCONSFLAGS` 中的写法；按 SCons 的 SCONSFLAGS
> 优先顺序检查，argv 末尾的 `--` 不能隐藏环境参数）。工作区已适配工程与 `tb new`
> 创建的工程不受影响。

**清理**：

```bash
tools/macos/tb clean -p Titan_basic_blink_led
```

- **状态：已验证成功（2026-12-16 重新验证）。** blink、buzzer、key_irq 与
  临时新工程均构建成功；`tb clean` 能清理对象与 hex/elf/map 并重建。
- `tb clean` 在 v0.2.1 起采用严格失败语义：`scons -c` 失败时返回失败码且不删除
  `rtthread.*`；找不到 scons 或 SDK 链接缺失/失效/指向错误 SDK 时也不删除。
- v0.2.2 起，`tb clean -- --dry-run`（以及 `-n` 等 SCons 预演参数）只让 SCons
  预演，不执行工具自己的 `rtthread.*` 删除。v0.3.1 起同时识别 `SCONSFLAGS` 环境
  变量里的预演参数（如 `SCONSFLAGS=-n tools/macos/tb clean -p Blink`），不会再
  误删固件；`rtthread.*` 文件数保持 3 → 3。
- v0.3.2 起，`scons -c` 返回 0 后先比较执行前后的项目文件快照；只有确认 SCons
  实际删除了项目文件，才额外删除 `rtthread.*`。因此 `tb clean ... -- --help`
  或 `--version`（以及 `SCONSFLAGS` 中的同类查询）返回 0 并保留 3 个固件文件；
  不带查询参数的真实清理仍删除固件并可随后重建成功。`tb clean` 也执行与
  `tb build` 共用的工程安全检查，拒绝未适配官方示例，避免删除共享 SDK 对象文件。
- v0.3.3 起区分**局部清理**与完整清理：`tb clean -p NAME -- build/board/ra8_it.o`
  只让 SCons 删除指定目标，`rtthread.*` 保留（实测对象 72→71，固件 3→3）；之后
  `tb build` 可恢复该对象。识别目标时会跳过 `-j 8`、`--jobs 8` 等选项参数值，并
  读取 `SCONSFLAGS`。
- v0.3.4 起按 SCons 4.x 语义区分变量赋值与目标：`SCONSFLAGS.split()` 先于 argv；
  字面 `--` 之前的 `parser.largs` 中含 `=` 的 token（如 `DEBUG=1`）是赋值，不是
  清理目标；字面 `--` 之后的含 `=` token 才是显式目标（`tb` 自身的 `--` 分隔符先
  被移除）。`clean` 显式保护信息查询/交互请求
  （`-h/--help/-H/--help-options/-v/--version/--interactive/--interact/-q/--question`）、预演、显式目标与
  `scons -c` 非零返回，均保留 `rtthread.*`；只有在共享工程安全检查通过、SCons 返回 0
  且上述请求都不存在时，才视为确认的普通完整清理：即使 SCons 已无对象可删，也会
  幂等删除残留的 `rtthread.hex/.bin/.elf/.map`。
- 未知工程名不会回退默认工程；`build`/`clean`/`debug` 的位置参数会作为工程名校验。
- `scons` 参数中带独立取值的选项请放在 `--` 之后（如 `-- -j 8`）；`-j8` 可直接写。
- 所有命令都可**重复执行**。构建后会检查 SDK 参考目录是否出现构建产物。
- SConstruct 必须保留 `variant_dir='build/libraries/HAL_Drivers'`；否则会污染
  SDK 并导致不同工程复用错误对象文件（详细事故见第 14 节与验证日志）。v0.3.1
  的 `tb build` 预检会在 scons 前拦截未适配工程（退出码 2，不调用 scons）。
- 若脚本缺少可执行权限，可用 `bash tools/macos/tb ...` 等方式运行。

---

## 5. 安全的探针检测

**先检测探针，再谈烧录。** 推荐命令：

```bash
pyocd list
```

- 只看**真实探针数据行**。若没有探针数据行，说明当前系统未枚举到可用调试探针。
- `tools/macos/tb flash` / `tools/macos/tb debug`（以及兼容的 `flash.sh` / `debug.sh`）
  在动作前都会自行调用 `pyocd list --no-config --probes` 做检测；
  **未检测到探针时会非零退出**，并明确说明未执行任何烧录/调试操作。
- `tools/macos/tb doctor` 会同时报告探针、串口占用与参考目录卫生。
- 烧录/调试只接受 TitanBoard 的 `RA4M2 CMSIS-DAP Probe`；只有其他探针时拒绝执行。
  多块 TitanBoard 同时连接时必须用 `--probe <Unique ID>` 指定，不能依赖“第一个探针”。

### 5.1 探针（Probe）与目标（Target）不要混淆

这是最关键的概念区分：

| 概念 | 含义 | 在本项目中的取值 |
| --- | --- | --- |
| **探针 / Probe** | 执行烧录与调试的调试器（CMSIS-DAP） | 观测到的枚举名为 `RA4M2 CMSIS-DAP Probe` |
| **目标 / Target** | 被烧录、被调试的 MCU | `r7ka8p1jf` 或 `r7ka8p1kf`（RA8P1 系列） |

> 重要：**`RA4M2 CMSIS-DAP Probe` 是"探针"，不是"目标 MCU"。**
> RA4M2 在这里扮演的是 **CMSIS-DAP 调试探针**的角色；真正的目标芯片是
> `r7ka8p1*`。`--target` 参数针对的是**目标 MCU**，与探针名称无关。

---

## 6. 目标选择与 CMSIS-Pack

**本工作区不提供任何默认 pyOCD 目标。** 烧录/调试前必须**显式指定目标**：

```bash
--target r7ka8p1jf   # 或
--target r7ka8p1kf
```

- `--target` **必填且没有默认值**，只接受 `r7ka8p1jf` 或 `r7ka8p1kf`，
  其他值一律拒绝。
- **请查看芯片丝印确认是 JF 还是 KF**，再选择对应目标。本仓库 Blink
 工程的 `rtconfig.h` 使用 `SOC_R7KA8P1KF`，`board_cfg.h` 使用
  `R7KA8P1KFLCAC`；2026-12-16 的本板实测使用 `r7ka8p1kf`。
- 硬件固定支持列表在 `tools/macos/tbtool/hardware.py`；`ALLOWED_TARGETS` 只能从中缩小，
  写入其他目标会被忽略，不能扩大白名单。
- ⚠️ **保守警示**：选错目标**可能损坏器件**（这是保守的安全提醒，
  并非已确立的结论）。

**关于 CMSIS-Pack：**

- `tools/macos/tb flash` / `debug` 每次都会直接传入 `PYOCD_PACK`（默认值来自
  本地配置或由 `TB_REFERENCE_DIR` 推导）：

  ```
  --pack <TB_REFERENCE_DIR>/PyOCD_0.2.9/packs/Renesas.RA_DFP.6.1.0.pack
  ```

  该路径是**脚本的本地默认值**，**不是可移植的通用要求**。请以你本机实际
  存在的 pack 路径为准；可通过当前布局本地配置（工作区 `config/local.env`；
  官方 SDK `tools/macos/config/local.env`）的 `PYOCD_PACK` 覆盖。
- `PyOCD_0.2.9` 只是**参考目录名**。本机已经确认
  `Renesas.RA_DFP.6.1.0.pack` 存在，并且其中包含 `r7ka8p1jf` 和
  `r7ka8p1kf` 两个目标定义。
- **建议自行核实目标 ID**，可从 pack 的实际定义派生：

  ```bash
  tools/macos/tb targets   # 直接检查允许目标是否存在于 pack
  pyocd list --targets
  # 或查阅 pack 包内的 .pdsc 文件
  ```

  使用其他版本的 DFP Pack 时，应重新执行上述命令确认目标 ID。

---

## 7. 烧录与调试

### 7.1 烧录

```bash
tools/macos/tb flash -p Titan_basic_blink_led --target r7ka8p1kf --probe <UID> [固件文件]
# 兼容入口：scripts/flash.sh --target r7ka8p1kf [固件文件]（默认工程为 Blink）
```

- `--target` 必填、无默认值；只接受 `r7ka8p1jf` 或 `r7ka8p1kf`。
- 只接受 `RA4M2 CMSIS-DAP Probe`；只连接其他探针时拒绝烧录。多个 TitanBoard 探针
  时必须显式 `--probe <Unique ID>`（单板可省略；`tb doctor` 会显示 UID）。
- 固件默认使用工程目录下的 `rtthread.hex`；**不存在时回退到 `rtthread.elf`**。
- 实际命令固定为
  `pyocd flash --no-config --script tools/macos/pyocd_noop.py --pack <pack> -t <target> -u <uid> <firmware>`；
  **不依赖 pyOCD 内置 target、本地 `pyocd.yaml` 或 `pyocd_user.py`**。
- 烧录前会用 `pyocd list` 查找并校验 RA4M2 探针；未检测到/仅其他探针时**非零退出**，
  并明确说明未执行任何烧录操作。
- 打印固件 SHA-256。`--keepalive` 只复用已识别为 `hold-titanboard-serial.py` 或
  `tb serial` 的占用进程；仅有未知进程占用串口时拒绝。没有占用时临时在后台打开
  串口；操作结束后临时保活会关闭，反复烧录请保持
  `tb serial` / `tb hold`。

### 7.2 调试

```bash
tools/macos/tb debug -p Titan_basic_blink_led --target r7ka8p1kf --probe <UID> -- --connect attach
# 兼容入口：scripts/debug.sh --target r7ka8p1kf
```

- 启动 **pyOCD GDB server**（默认监听 `localhost:3333`；`--` 之后的 pyOCD 参数
  可覆盖端口与连接方式）。
- `--target`、RA4M2 探针身份与 `--probe` 约束与 `flash` 相同；启动前同样会检测，
  未检测到/仅其他探针时**不会启动**调试服务。
- **pyOCD 参数必须在 `--` 之后**，且只允许安全白名单（端口、`--connect`、频率、
  日志等）；`-t/--target`、`--pack`、`--config`、`-O`、`--script`、`-u` 等均拒绝。
  工具固定注入 `--no-config`、空用户脚本、`-t`、`-u` 和 `--pack`。

**状态（2026-12-16，v0.2.1 复测）**：

- Blink 烧录经硬化后的 `tb flash --probe ... --keepalive` 重新验证成功；
  硬化后的 `tb debug` 启动 GDB server、`arm-none-eabi-gdb` attach/detach 已验证，
  detach 后目标经 `pyocd commander ... status` 确认为 `Running [Secure]`。
- 实测过程和 pyOCD 警告见第 9 节。

若探针仍会在未打开虚拟串口时掉线，先运行 `tools/macos/tb serial` 或
`tools/macos/tb hold`（等价于旧保活脚本），待串口打开后再烧录/调试。

### 7.3 VS Code `cortex-debug`（2026-12-17 实测）

- `tools/macos/tb vscode` 生成的 launch 配置现在包含 `serverpath`（工作区
  `.venv/bin/pyocd`）、`gdbPath` 与 `armToolchainPath`（工作区 toolchain）；否则
  扩展会从 `PATH` 找 pyocd/gdb，本机因缺少 `arm-none-eabi-gdb` 而在启动 GDB 时失败。
- 配置已经包含 `overrideGDBServerStartedRegex`：cortex-debug 1.12.1 默认等待
  `GDB server started on port`，而 pyOCD 0.45.1 输出
  `GDB server listening on port`；不覆盖时扩展会超时报
  `Failed to launch PyOCD GDB Server: Timeout`。
- **GDB 15.3.1 限制**：Arm GNU Toolchain 15.3.1 自带的 `arm-none-eabi-gdb`
  （GDB 16.3.90）在本项目 ELF 上执行 `-break-insert` 会 `SIGSEGV`（崩溃栈在
  `code_breakpoint::code_breakpoint`）；`tb debug` 的 attach/detach 仍可用，但
  VS Code 的源码断点会令 GDB 崩溃。已验证本机 Renesas e2 studio 自带的
  Arm GNU Toolchain 13.2.Rel1 `arm-none-eabi-gdb`（GDB 13.2.90）可以正常设断点。
- 解决方法：在本地 `local.env` 设置：
  ```bash
  export TB_GDB_PATH="/path/to/working/arm-none-eabi-gdb"
  tools/macos/tb vscode
  ```
  `tb vscode` 会把绝对 `gdbPath` 写进根与工程 launch 配置，并用同目录作为
  `armToolchainPath`；修改本地配置后重新运行即可。未设置时仍用工作区 toolchain 的 GDB。
- 实测（临时 Extension Host，独立 user-data；cortex-debug 1.12.1 + 可用 GDB 13.2）：
  - 根配置 `TitanBoard: Debug [Titan_basic_blink_led]`：`preLaunchTask` 构建 →
    session 启动 → 停在 `main`（`ra_gen/main.c:5`）→ `continue` 命中
    `src/hal_entry.c:44` → `next` 到第 45 行 → 结束。
  - 工程配置 `TitanBoard: Debug (pyOCD)`（在 `projects/Titan_basic_blink_led` 打开）：
    同样构建、停到断点并单步成功。
  - 配置中的 `${input:tbTarget}` 在自动化中解析为 `r7ka8p1kf`；没有覆盖真实 UI 中
    的目标选择器，也没有在 VS Code 中一键选择多探针 UID。

---

## 8. 串口控制台注意事项

- 板载串口设备通常以 `/dev/cu.usbmodem...` 形式出现。
- 该设备名可能随重新枚举改变；此前未打开串口时，插入后约 11 秒会消失。
- **不要把具体的 `/dev/cu.usbmodem...` 设备 ID 硬编码**到脚本或文档里——
  每次枚举的编号都可能变化。
- 建议**按稳定特征选择**（例如用交互式选择、或用 shell 通配匹配
  `/dev/cu.usbmodem*`），而不是写死某个具体编号。
- **注意**：此前掉线时串口设备与探针（`RA4M2 CMSIS-DAP Probe`）
  同时消失；打开虚拟串口可在本板保持探针在线（见第 9 节）。

当前推荐用法：

```bash
tools/macos/tb serial                 # 读写终端；Ctrl-] 退出；打开即保活
tools/macos/tb serial --log app.log   # 同时把原始输出追加到 app.log
tools/macos/tb serial --probe <UID>   # 多板时只打开该探针对应的串口
tools/macos/tb hold                   # 只读保活，丢弃输出（等价于旧脚本）
tools/macos/tb hold --probe <UID>     # 多板时只保持该探针对应的串口
```

- `tb hold` 会读取并丢弃数据，不能用于检查应用日志。
- 多板场景使用 `--probe <UID>`：pyOCD 的探针 UID 即 CMSIS-DAP 的 USB 序列号，
  工具据此定位对应 `/dev/cu.usbmodem...`，`--keepalive`、`tb hold --probe` 与
  `tb serial --probe` 均只操作该串口。设备已有明确 USB 序列号时必须**完全匹配**
  UID（大小写不敏感）；`ABC12`、`ABC1231` 不会通过端口名子串误选 `ABC123`。
  USB 序列号为空的设备**不再按端口名回退**：显式 `--probe` 无法确认身份时返回
  错误；`tb serial` 立即失败并提示 `--port <DEV>`，`tb hold` 立即失败并提示改用
  `tb serial --port <DEV>`（同时保活）或修复 USB 序列号；keepalive 也提示
  `tb serial --port <DEV>`。未给 `--probe` 且存在多个 RA4M2 串口时会明确报告
  ambiguous；`tb serial`（含交互与 `--send`）立即失败并提示 `--probe <UID>` 或
  `--port <DEV>`，不再等待后改用剩余板卡（`tb hold` 仍只支持 `--probe`）。
- 不要同时让 `tb hold` 与 `tb serial` 读同一个串口：两者会争抢输出。`tb serial`
  自身就是保活，应单独运行。
- v0.2.1 起，`--keepalive` 只会把命令行属于 `hold-titanboard-serial.py` 或
  `tb serial` 的占用进程当作有效保活；其他进程（如 `screen`）占用串口时命令会
  报错而不是误以为可依赖。运行中还会持续检查保活进程是否仍在；外部保活退出时
  尝试启动托管保活，仍无法维持会明确警告。**2026-12-16 23:47 实测**：在
  `tb debug --keepalive` 运行期间终止已识别的外部 holder，watcher 约 1 秒内启动
  托管 hold，串口/探针保持在线且 GDB attach/detach 仍成功。**23:50 实测**：探针
  完全离线时先启动 `tb flash ... --keepalive --keepalive-timeout 300`，用户插回
  USB-DBG 后自动打开串口并完成烧录。
- 2026-12-16 早期的真实端口测试中，由于另一个保活进程已占用端口并持续读取，
  `tb serial` 虽然成功打开并在 4 秒后退出，但收到 0 字节。**23:40 重新连接后**，
  停止旧保活并使用 `tb serial --probe <UID> --send help` 成功捕获完整控制台输出
  （见第 19 节）；此前的 0 字节现象可归因于并发 holder 持续读取。

---

## 9. 问题记录：RA4M2 CMSIS-DAP 探针瞬态掉线

> 本节保留历史记录；命令是当时的写法（旧 `flash.sh`/`debug.sh` 现已委托给
> `tools/macos/tb`，等价用法见第 7 节）。

- **首次记录日期**：2026-10-09
- **主机**：Apple Silicon macOS
- **探针识别名**：`RA4M2 CMSIS-DAP Probe`
- **目标**：`r7ka8p1jf` / `r7ka8p1kf`（RA8P1）
- **现象（已观测）**：
  1. 插入探针 USB 后，macOS **短暂枚举**出 `RA4M2 CMSIS-DAP Probe`，
     并同时出现 `/dev/cu.usbmodem...` 串口设备。
  2. 随后**两者都消失**，直到**物理重新插拔**才会再次短暂出现。
  3. 此时运行 `pyocd list` 会报告**没有可用探针**。
- **当时的影响**：`scripts/flash.sh` / `scripts/debug.sh` 因探针预检失败
  而无法继续。2026-12-16 通过打开虚拟串口保持在线后，Blink 烧录已成功；
  当时 GDB 调试服务尚未验证（2026-12-16 稍后已补测 GDB server 与
  `arm-none-eabi-gdb` attach/detach，见第 7、11 节）。
- **状态标注**：
  - **已观测症状**：以上现象为实际观测结果。
  - **根本原因**：**假设 / 未确定（open）**。目前尚无足够证据确定是
    线缆、USB 端口/供电、探针固件、驱动还是 macOS 枚举策略导致。

### 2026-12-16 复测

系统信息截图显示 `RA4M2 CMSIS-DAP Probe` 直接列在 Mac 的 USB 总线下，
连接速率为 12 Mb/s。macOS 统一日志记录了三次设备及其 USB 接口被移除。
下表的时间为北京时间，在线时长按设备被系统添加和移除的日志时间计算。

| 系统添加设备 | 系统移除设备 | 在线时长 |
| --- | --- | ---: |
| 11:55:18.557 | 11:55:29.145 | 10.59 秒 |
| 11:56:08.425 | 11:56:19.259 | 10.83 秒 |
| 11:56:39.558 | 11:56:50.208 | 10.65 秒 |

第三次连接中，系统在设备移除前记录了 USB 2.0 配件已授权。移除后，USB
设备树、`/dev/cu.usbmodem*` 和 `pyocd list` 均未检出探针或其串口。
现有日志可确认系统移除了整个 USB 设备，断开原因仍待确认。

#### 更换数据线后直连 Mac

| 系统添加设备 | 系统移除设备 | 在线时长 |
| --- | --- | ---: |
| 12:01:48.980 | 12:01:59.605 | 10.63 秒 |
| 12:03:05.864 | 12:03:16.722 | 10.86 秒 |

两次均复现了约 11 秒后断开，内核日志显示设备连接时已获 USB 授权。
第二次在掉线前用 pyOCD 成功列出探针，随后 USB 设备和虚拟串口一起消失。
设备描述符为 `VID:PID 045b:201f`，`bcdDevice` 为 `0x0200`，其中
VID/PID 与瑞萨公开的 CMSIS-DAP USB Bulk 版本一致。`bcdDevice` 是 USB
设备版本字段，无法单独确认实际固件版本。

硬件对照使用 Titan Board HW V1.1 原理图第 2、6、10 页。USB-DBG 的数据线
接板载 RA4M2，电源指示灯 LED2 接板上的 3.3 V。掉线时观察这颗灯，
可以初步区分主电源中断与 USB 通信中断。跨主机复测仍待进行。

#### 持续读取探针信息

12:12 的对照测试中，Mac 约每 0.5 秒向探针发送一次 `DAP_Info` 协议版本查询。
探针共成功回复 21 次，协议版本为 `2.1.1`。macOS 日志记录设备于
12:12:03.388 加入，12:12:14.230 移除，在线 **10.84 秒**。
保持 CMSIS-DAP 通信仍复现了断开。当时故障原因和烧录均待验证；
本日稍后的串口保活与烧录结果见下文。

现场观察确认，掉线时板上电源灯保持点亮。同次复测的内核日志记录了 USB 2.0
数据连接消失，同一时间窗口内未见 USB-C 插头脱离事件。整板持续断电的可能性
较低，仍无法排除瞬时压降、板载调试器复位或 USB 兼容性问题。

#### 打开虚拟串口后保持在线

12:14 再次插入后，测试程序在设备出现约 0.4 秒时以只读方式打开虚拟串口，
并持续接收板子输出。探针在整个 35 秒观察窗口内在线。关闭串口后，
pyOCD 仍能识别探针并读取 CMSIS-DAP 协议版本。12:20 换一轮插拔后，
程序从该 USB 设备的 I/O Registry 子节点定位并打开虚拟串口。保持 45 秒时，
串口仍有数据，pyOCD 仍能识别探针。两轮测试均越过约 11 秒的掉线点。

#### 自动打开虚拟串口

在 macOS 的工程根目录先启动前台脚本，再插入 TitanBoard 的 USB-DBG。
脚本使用 Python 3 标准库，只打开 USB ID 为 `045b:201f` 的 RA4M2 探针
对应的虚拟串口。它以只读方式打开串口，读取并丢弃收到的数据。

```bash
python3 tools/macos/hold-titanboard-serial.py
```

看到 `Opened … read-only.` 后，可以在另一个终端运行 `pyocd list`。
拔出后脚本会回到等待状态。按 Ctrl-C 结束，关掉脚本后可用自己的串口工具读取日志。
如果需要限时复测，可以运行下面的命令。串口打开后开始计时，若提前断开则返回非零。

```bash
python3 tools/macos/hold-titanboard-serial.py --wait-timeout 60 --duration 45
```

正式脚本在同一轮已连接的硬件上验证了自动匹配、打开和持续在线 45 秒。

CDC-ACM 定义了 DTR、RTS 等串口控制状态，打开串口时系统驱动可能发送相关的
USB 类请求，并开始读取串口数据。CDC-ACM 没有规定 CMSIS-DAP 或整个 USB
设备必须靠应用程序打开串口来维持连接。上述行为是当前 Mac 和这块板上
实测可用的临时处理方法，尚未确认是哪条 USB 请求或哪个设备状态影响了掉线。
参见 [USB-IF CDC 规范](https://www.usb.org/document-library/class-definitions-communication-devices-12)
和 [Arm CDC-ACM 控制线说明](https://arm-software.github.io/MDK-Middleware/main/USB/group__usbd__cdcFunctions__acm__api.html)。

#### 保活状态下连接 RA8P1 并烧录 Blink（2026-12-16）

1. 运行 `python3 tools/macos/hold-titanboard-serial.py`；重新插入 USB-DBG 后，
   脚本自动匹配 `045b:201f`，打开 `/dev/cu.usbmodem...`（只读）。
2. `pyocd list --no-config --probes` 列出 `Renesas RA4M2 CMSIS-DAP Probe`。
   使用本地 `Renesas.RA_DFP.6.1.0.pack`，以 `r7ka8p1kf`、1 MHz SWD
   和 `--connect attach` 执行 `pyocd commander ... --command status`，
   得到 `Core 0 (CPU0): Running [Secure]`。这是按所选 RA8P1 目标
   成功连接并读取运行状态的证据；**本次没有独立读取芯片型号寄存器**。
3. 执行 `scripts/flash.sh --target r7ka8p1kf`，默认烧录此前编译的
   `projects/Titan_basic_blink_led/rtthread.hex`。该文件的 SHA-256 为
   `4e09653a89708aabd22e8645897056a8b5351e399407da23ccd035153ffe3ade`。
   pyOCD 0.45.1 退出码为 0，报告擦除 98,304 字节（3 个 sector），
   写入 81,920 字节（10 个 page）。烧录后再次执行上述 `status`，
   仍得到 `CPU0: Running [Secure]`；`pyocd list` 仍列出探针。
   另外从 `0x02000000` 读回的首个 32 位字为 `0x22000860`，
   与 HEX 文件的首个向量字一致。这是局部回读检查，不代表全镜像校验。
4. 用户现场确认：板上的 **RGB 用户 LED** 周期性闪烁或变色。
   这与示例 `src/hal_entry.c` 中每 500 ms 切换一组 RGB 状态的逻辑一致。
   **Blink 的烧录和实际灯光表现已验证成功**。

连接和烧录过程中，pyOCD 报告 SVD 解析线程的 `AttributeError`、
`AP#2: SWD/JTAG communication failure (WAIT ACK)`，以及两条
`Invalid coresight component` 警告。这些信息没有阻止上述连接、烧录
和运行，但其根因未查明；不要把本次结果等同于 GDB 调试全流程已验证。

为检查串口日志而结束保活程序及临时读取程序后，Mac 再次无法枚举探针；
这说明这次连接**没有证明关闭串口后也能长期在线**。用户重新拔插后，
保活脚本再次自动打开串口，`pyocd list` 恢复列出探针。临时读取程序得到
的字节未能解码为可用日志，因此串口控制台输出仍待验证；LED 的运行结论
依据现场目视观察。

---

## 10. 有序排查清单（逐项执行并记录结果）

按顺序逐条尝试，**每做一步就记录 `pyocd list` 的输出与现象变化**：

1. **重新插拔线缆**，并确认插紧；观察是否再次短暂枚举。
2. **确认线缆是数据线**（而非仅充电线）——相当多"枚举即掉"由劣质/充电线导致。
3. 插好后**立即**运行：

   ```bash
   pyocd list
   ```

   记录是否有探针数据行。
4. **更换 USB 端口 / 直连主机**：避免使用**无供电的 USB Hub**，优先直插
   主机端口，或使用**带独立供电**的 Hub。
5. **重启 / 复位探针**：断电后重新上电，或按需硬复位探针。
6. **重新插拔后立刻**再运行 `pyocd list`，对比与第 3 步的差异。
7. 若以上仍无改善，**记录每一步的原始输出**，作为后续进一步诊断的证据。

> 判定原则：只有当 `pyocd list` 稳定出现探针数据行、且能持续保持（不再瞬态
> 消失）时，才可继续尝试烧录/调试。否则保持"未验证"状态，不要跳过预检。

---

## 11. 验证状态表

| 项目 | 命令 | 状态 | 说明 |
| --- | --- | --- | --- |
| 环境诊断 | `tools/macos/tb doctor` | **已验证成功** | 2026-12-16：17 通过 / 0 警告 / 0 失败 |
| 初始化（链接 SDK） | `tools/macos/tb setup` | **已验证成功** | 为全部工程建立链接并创建 pack 链接；工作区与 SDK 布局均验证 |
| 新工程脚手架 | `tools/macos/tb new NAME` | **已验证成功** | 以 `Titan_template`/`Titan_basic_blink_led` 创建并构建；v0.3.0 修复了已 setup 源工程链接被复制的问题 |
| 构建 | `tools/macos/tb build -p NAME -j8 -s` | **已验证成功** | blink、buzzer、key_irq 与临时新工程；v0.3.2 起构建前预检未适配 SConstruct（注释 variant_dir 不算）并拒绝改变工程目录/SConstruct 的 SCons 参数 |
| 清理 | `tools/macos/tb clean -p NAME` | **已验证成功（含预演/查询）** | 清理对象与 hex/elf/map，随后重建成功；`--dry-run/-n`、`SCONSFLAGS` 预演、`--help/--version` 查询均保留固件；未适配工程拒绝清理；v0.3.2 实测 |
| 构建/清理工程安全检查 | `ProjectScopeSafetyTest` + 真实命令 | **已验证成功** | `-C/--directory`、`-f`、`-D`、`-u`、`-U`（argv 与 SCONSFLAGS）均返回 2 未调用 scons；注释 `variant_dir` 被拒绝；未适配工程 clean 返回 2，SDK 对象保留 |
| VS Code 配置生成 | `tools/macos/tb vscode` | **已验证生成** | 根/工程配置含 `serverpath`、`gdbPath`、`armToolchainPath` 与 pyOCD 启动正则；哈希标记保护；支持本地 `TB_GDB_PATH` 覆盖 GDB 路径 |
| VS Code cortex-debug 调试 | Extension Host + `TitanBoard: Debug [Blink]` / `Debug (pyOCD)` | **已验证成功（GDB 13.2）** | 构建 → session → main → `hal_entry.c:44` 断点 → 下一步 45 行 → 结束；默认 GDB 15.3.1 的 `-break-insert` 会 SIGSEGV，详见第 20 节 |
| 参考目录卫生 | `tools/macos/tb doctor` 的 `reference hygiene` | **已验证通过** | SDK 中没有 `.o/.d/.a/.pyc`；见第 14 节污染事故 |
| 探针检测 | `pyocd list --no-config --probes` | **已验证成功** | 保活时稳定列出 RA4M2 CMSIS-DAP 探针 |
| RA4M2 身份绑定 | `tb flash/debug --probe <UID>` + 假 pyOCD/单元测试 | **已验证（单元/假 CLI + 单板）** | 仅其他探针拒绝、多探针必须 `--probe`；`--probe` 同时映射到对应 USB 串口；真实多板场景未测 |
| 串口 UID 严格匹配 | 模拟双板 + `select_port()` 单元测试 | **已验证（单元）** | 有明确 USB 序列号的设备必须完整 UID 匹配；`ABC12`/`ABC1231` 不误选 `ABC123`；无序列号设备无法确认时返回错误；serial 提示 `--port`，hold 提示改用 `tb serial --port <DEV>`，不再端口名回退 |
| 局部清理保护 | `tb clean -p Titan_basic_blink_led -- build/board/ra8_it.o` | **已验证成功** | 指定对象被删（72→71 个 `.o`），`rtthread.*` 保留 3→3，随后 rebuild 恢复；SCONSFLAGS 目标与 `-j 8` 选项值识别见单元测试 |
| SCONSFLAGS 优先顺序 | `SCONSFLAGS="-C ../Titan_basic_blink_led" tb build -p Titan_basic_blink_led -- --`（及 clean 组合） | **已验证成功** | 均返回 2、未调用 scons；`--` 不再隐藏环境中的 `-C`；预演参数同样按环境优先解析 |
| SWD 连接 | `pyocd commander --target r7ka8p1kf ... --command status` | **已验证成功** | 读到 `CPU0: Running [Secure]`；未独立读取芯片型号寄存器 |
| 烧录与 Blink | `tools/macos/tb flash -p Titan_basic_blink_led --target r7ka8p1kf --probe <UID>` | **已验证成功** | 2026-12-16 v0.2.1 硬化命令复测，pyOCD 退出码 0；LED 目视确认来自前序会话 |
| 按键中断示例 | `tools/macos/tb flash -p Titan_basic_key_irq --target r7ka8p1kf` | **已验证成功（源码未变）** | 前序会话：蓝灯闪烁、USER_KEY 切换绿灯；修复 SConstruct 后仅重新构建，未再次烧录 |
| 蜂鸣器示例 | `tools/macos/tb flash -p Titan_basic_buzzer --target r7ka8p1kf` | **已验证成功（源码未变）** | 前序会话：发送 `buzzer_test` 后听到旋律；修复 SConstruct 后仅重新构建，未再次烧录 |
| 调试（GDB server + gdb） | `tools/macos/tb debug ... --probe <UID> -- --connect attach --port 3334` + `arm-none-eabi-gdb` | **部分验证** | v0.2.1 硬化命令：server 监听、attach/detach 成功；detach 后目标 Running。VS Code 流程见下方独立行 |
| 串口保活 | `tools/macos/tb hold` / `tools/macos/tb serial` | **已验证成功** | 前序会话验证；v0.3.0 用 `--probe` 按 USB 序列号匹配端口；`--keepalive` 复用与从零启动均实测 |
| 串口读/写日志（代码） | `tools/macos/tests/` 伪终端测试 | **已验证成功** | 伪终端写入后应用能读取并写入日志 |
| 串口控制台日志（真实板卡） | `tools/macos/tb serial --probe <UID> --send help` | **已验证成功** | 捕获 boot banner、`Hello RT-Thread!`、`msh >` 提示符、`help` 命令列表与 LED 日志（2026-12-16 23:40 起，5,014 / 2,998 字节） |
| `--keepalive` 从零启动 / 等待重新插入 | 停止 holder 后 `tb flash ... --keepalive`；以及探针离线时先启动命令再插回 USB-DBG | **已验证成功** | 探针已枚举时完成官方 main 固件烧录；探针离线时成功等待用户插回、打开串口并烧录 workspace Blink；结束后恢复持久 `tb hold --probe` |
| 未知串口占用者拒绝 | 独立 Python 进程持串口 + `tb flash ... --keepalive` | **已验证成功** | 返回 2 并明确报未知进程 PID，未烧录；停止占用后恢复保活 |
| 运行中保活接管 | `tb debug ... --keepalive` 运行中终止外部 holder | **已验证成功** | watcher 约 1 秒内启动托管 hold（`--wait-timeout 30 --probe <UID>`）；串口/探针持续在线，GDB attach/detach 成功；退出后持久 hold 保持在线 |
| 官方 SDK 布局（本地构造） | 本地 SDK 构造的 `tools/macos/` 暂存目录 | **已验证成功** | 82 项测试、doctor 17/17、setup/new/build、clean 预演、flash（复用既有保活）及 VS Code 路径均通过 |
| 官方 `main` 真实克隆 | `sdk-bsp-ra8p1-titan-board` `main` @ `fb9aecf` | **已验证构建+烧录** | 82 项测试、doctor 17/17（硬件在线）、setup/new/build、clean 预演（3→3）、VS Code 路径；官方 main 构建的 Blink 已烧录并成功运行；GDB server + gdb attach/detach 通过；真实串口控制台已捕获 |
| SDK 示例构建覆盖 | 本地 SDK 1.0.0 + `tb new` + `tb build` | **部分验证** | 12 个新增示例中 7 个构建通过、5 个源码/API 不匹配；详见 [sdk-example-build-matrix.md](sdk-example-build-matrix.md) |
| 自测 | `tools/macos/tb selftest` / `run-tests.sh` / `run-standalone.sh` | **已验证成功** | 82 项全部通过（不访问真实硬件）；独立环境有 SDK 时 82 项通过，无 SDK 时 81 通过 + 1 跳过 |

本表为本地验证记录摘要。

---

## 12. 问题记录模板（可复用）

> 复制下面模板，为每次新的开发/调试问题建档。**不要**把具体的瞬态设备 ID
> 写成"必须值"——只作为当次观测记录即可。

```
### 问题标题：<一句话描述现象>

- 日期：<YYYY-MM-DD>
- macOS 版本：<sw_vers 输出，如 15.x>
- 机型：<Apple Silicon 型号，如 MacBook Pro M3>
- 探针识别名：<pyocd list 显示的探针名，如 RA4M2 CMSIS-DAP Probe>
- 目标 `--target`：<r7ka8p1jf 或 r7ka8p1kf，需与丝印核对>
- pyOCD 版本：<pyocd --version 输出>
- 执行的命令：<完整命令，逐条列出>
- 现象：<客观描述发生了什么>
- 复现步骤：<1. 2. 3. ...>
- 期望 vs 实际：<期望……；实际……>
- 已尝试排查：<对照第 10 节逐条记录结果、pyocd list 输出>
- 结论：<验证的结论 / 仍为假设 / 未完成步骤>
```

**模板使用要点**

- 每条记录都要**明确标注**结论属于"已验证""假设"还是"未完成"。
- 保留原始命令与原始输出，便于后来者复核。
- 设备/串口编号仅作为**当次观测值**记录，**不作为对后续开发者的要求**。

---

## 13. 上游权威资源

- **RT-Thread 文档**：<https://www.rt-thread.io/document/site/>
- **pyOCD 文档**：<https://pyocd.io/>
- **Arm GNU Toolchain（arm-none-eabi）**：<https://developer.arm.com/downloads/-/arm-gnu-toolchain-downloads>
- **Arm CMSIS-Pack 规范**：<https://open-cmsis-pack.github.io/Open-CMSIS-Pack-Spec/main/html/index.html>
- **Renesas RA DFP（Device Family Pack）**：<https://www.renesas.com/>（在 Renesas 官网查找 RA 系列的
  DFP / CMSIS-Pack 发布页）

---

## 14. 其他示例实测：按键中断与蜂鸣器（2026-12-16）

两个示例从参考 SDK 的 `project/` 复制到独立工作区 `projects/`（官方布局为 `project/`），在工程副本
适配了 `SConstruct` 和 `rtconfig.py` 的 macOS 工具链配置。`rt-thread/` 与
`libraries/` 仍通过符号链接引用只读 SDK。首次在新电脑上使用时，
在 `config/local.env` 中设置 `SDK_ROOT` 并运行 `tools/macos/tb setup`（本机已完成）。
等价的手工命令为：

```bash
export SDK_ROOT="/本机路径/sdk-bsp-ra8p1-titan-board-1.0.0"
for name in Titan_basic_key_irq Titan_basic_buzzer; do
  ln -s "$SDK_ROOT/rt-thread" "projects/$name/rt-thread"
  ln -s "$SDK_ROOT/libraries" "projects/$name/libraries"
done
```

构建推荐使用统一入口（在仓库根目录执行）：

```bash
tools/macos/tb build -p Titan_basic_key_irq -j8 -s
tools/macos/tb build -p Titan_basic_buzzer -j8 -s
```

首次构建按键示例时，SDK 源码的 `key_callback(void)` 与当前
`rt_pin_attach_irq` 所需的 `void (*)(void *)` 签名不符。只在工程副本中
改为 `key_callback(void *args)` 并忽略未使用的 `args` 后，重新构建成功。
蜂鸣器示例首次构建成功。两个工程均使用 `SOC_R7KA8P1KF`。

| 示例 | 烧录命令 | 本板结果（前序会话） |
| --- | --- | --- |
| 按键中断 | `tools/macos/tb flash -p Titan_basic_key_irq --target r7ka8p1kf` | pyOCD 退出码 0，擦除 98,304 字节、写入 90,112 字节；用户确认蓝灯持续闪烁，按 USER_KEY 后绿灯亮，再按后熄灭，蓝灯全程继续闪烁。**功能已验证**。 |
| 蜂鸣器 | `tools/macos/tb flash -p Titan_basic_buzzer --target r7ka8p1kf` | pyOCD 退出码 0，擦除 163,840 字节、写入 155,648 字节；发送 `buzzer_test` 后，用户确认听到旋律且蓝灯闪烁。**功能已验证**。 |

两次烧录时，第 9 节的虚拟串口保活脚本均保持运行，烧录后
`pyocd list --no-config --probes` 仍列出探针。两次也都出现第 9 节记录的
SVD 解析、AP#2 和 CoreSight 警告，但没有阻止烧录与示例运行。

蜂鸣器源码以 `MSH_CMD_EXPORT(buzzer_test, ...)` 注册命令。
参考 SDK 的中英文 README 在“运行效果”段落误写为 `buzzer_sample`；
工作区工程副本已修正为 `buzzer_test`。蜂鸣器**不会开机自动播放**。
本次在保活脚本同时运行时，按 USB `045b:201f` 定位其虚拟串口，
用 Python 标准库以 115200 8N1 发送 `\r\nbuzzer_test\r\n`，随后听到旋律。
这验证了命令输入链路；串口日志文本的稳定读取仍未单独验证。
当前也可用 `tools/macos/tb serial --send buzzer_test --duration 5` 做同类发送
（注意不要与另一个读取者并发）。

```bash
python3 - <<'PY'
import os, runpy, termios, time

scan = runpy.run_path('tools/macos/hold-titanboard-serial.py')['scan_ports']
ports, error = scan()
if error or len(ports) != 1:
    raise SystemExit(f'探针串口不可用：{error or ports}')
fd = os.open(ports[0], os.O_RDWR | os.O_NONBLOCK | os.O_NOCTTY)
try:
    attrs = termios.tcgetattr(fd)
    attrs[0] = attrs[1] = attrs[3] = 0
    attrs[2] = ((attrs[2] & ~(termios.PARENB | termios.CSTOPB | termios.CSIZE))
                | termios.CS8 | termios.CREAD | termios.CLOCAL)
    attrs[4] = attrs[5] = termios.B115200
    attrs[6][termios.VMIN] = attrs[6][termios.VTIME] = 0
    termios.tcsetattr(fd, termios.TCSANOW, attrs)
    time.sleep(0.5)
    os.write(fd, b'\r\nbuzzer_test\r\n')
finally:
    os.close(fd)
PY
```

后续重复测试时，每次烧录都会替换板上当前程序；重新烧录 Blink、按键或
蜂鸣器示例时，使用对应工程的 `rtthread.hex`，并显式指定 `r7ka8p1kf`。

### 2026-12-16 工具链适配后的变化

- 三个工作区工程与 `tb new` 模板工程的 `libraries/HAL_Drivers` 调用都加上了
  `variant_dir='build/libraries/HAL_Drivers'`。这是因为未设置时 SCons 会把
  `drv_*.o` 写入 SDK 参考目录，导致不同工程复用错误对象文件，甚至出现链接
  时源路径指向已删除其他工程的怪异错误。
- 该问题在 2026-12-16 构建临时模板工程时被发现：SDK
  `libraries/HAL_Drivers/` 下出现了 4 个 `.o`，`rt-thread/tools/__pycache__`
  中出现了 `.pyc`。已确认原始 SDK zip 不包含这些文件，清理后修复构建配置；
  `tb doctor` 的 `reference hygiene` 现在会检查此问题。
- 修复后 blink、buzzer、key_irq 均重新构建成功；Blink 经新 CLI 重新烧录并
  验证 pyOCD 退出码 0。按键与蜂鸣器此次只重新构建，未再次烧录验证功能
  （源码未改，前序功能结论仍记录在上表）。

---

## 15. 2026-12-16 工具链 v0.2.0（摘要）

- 统一入口 `tools/macos/tb`：`doctor`、`list`、`targets`、`setup`、`new`、`build`、
  `clean`、`flash`、`debug`、`serial`、`hold`、`vscode`、`selftest`。
- 新工程脚手架 `tb new`：自动应用本手册中的 macOS 构建适配；模板工程已实测。
- 新串口终端 `tb serial`：读写、日志、定时退出；第 8 节原有只读保活
  `tb hold` 继续可用。
- 新验证：GDB server + `arm-none-eabi-gdb` attach/detach；目标 detach 后
  `Running [Secure]`；`tb flash` 经新 CLI 退出码 0。
- 工具链说明见 [tools/macos/README_zh.md](../tools/macos/README_zh.md)。

---

## 16. 2026-12-16 工具链 v0.2.1（安全/可靠性修复，摘要）

针对审查报告修复：

- `tb debug` 的 pyOCD 参数改为 `--` 之后的白名单；`tb flash`/`debug` 固定注入
  `--no-config`、空用户脚本、`-t`、`-u`、`--pack`；项目内 `pyocd.yaml` 与
  `pyocd_user.py` 不能再改变目标/pack/探针。
- 只接受 `RA4M2 CMSIS-DAP Probe`；多探针用 `--probe <UID>`；`tb doctor` 显示
  探针身份并对多探针/其他探针给出提示。
- 错误工程名不再回退默认工程；`tb clean` 在 scons 失败或 SDK 链接无效时不再
  删除 `rtthread.*`；未指定工程而使用默认工程时打印警告。
- `config/local.env` 的 `TB_PROJECT` 现在生效；SDK 链接检测覆盖断链/错链。
- VS Code 标记记录生成文件哈希，人工修改默认跳过，`--force` 才覆盖；根 Debug
  配置按工程固定并配对同工程的 build 任务。
- `--keepalive` 只依赖已识别的 `hold-titanboard-serial.py`/`tb serial` 占用进程，
  并持续检查；未知占用进程会被拒绝。
- 时间参数拒绝 `NaN`/无穷大/非正值。

当时自测 52 项；硬化后的 flash/debug 已在本板复测。仍未验证：真实串口
控制台日志、`--keepalive` 从零启动与监视器接管、多板硬件、VS Code
`cortex-debug` 完整流程。

---

## 17. 2026-12-16 工具链 v0.2.2（可靠性修复，摘要）

- `tb clean` 检测 SCons 预演参数（`-n`、`--dry-run`、`--just-print`、`--recon`、
  `--no-exec`）；即使 SCons 预演返回 0，也不再删除 `rtthread.*`。
- 目标支持规则固定到 `tbtool/hardware.py`；`ALLOWED_TARGETS` 只能缩小，
  `tb doctor` 会报告被忽略的不支持目标，`tb targets` 显示固定支持列表。
- 自测不再依赖预置 Blink/Buzzer 或默认工程：工程相关用例改用临时目录或假环境；
  已在无 `projects/` 的独立临时副本中运行测试并通过。
- 公开文件已去除个人绝对路径、真实探针 UID、串口设备名与临时 PID；本机状态不写入
  公开文档。`TB_REFERENCE_DIR` 不再有作者机器的硬编码兜底。
- `tb doctor` 当前为 17 项检查（新增目标配置检查）。

仍未验证：真实串口控制台日志、`--keepalive` 从零启动与监视器接管、多板保活与
探针串口绑定、VS Code `cortex-debug` 完整流程、官方 SDK `tools/macos/` 目录迁移
（v0.3.0 方向）。

---

## 18. 2026-12-16 工具链 v0.3.0（官方布局与多板保活，摘要）

- **源码迁入 `tools/macos/`**：该目录可直接复制进官方 SDK；工具自动识别工作区
  布局（`projects/`、根 `config/`）与官方 SDK 布局（`project/`、
  `tools/macos/config/`）。独立工作区可保留 `scripts/tb`、`scripts/*.sh` 兼容包装。
- `--probe <UID>` 现在按 CMSIS-DAP USB 序列号匹配虚拟串口；`--keepalive`、
  `tb hold --probe`、`tb serial --probe` 只操作该探针对应端口；多板且未指定
  `--probe` 时明确报 ambiguous。
- `tb new` 复制示例时忽略源工程中的 `rt-thread`/`libraries` 符号链接（以及
  `.vscode`），避免在官方布局中先 `setup` 后 `new` 时把 SDK 内容解引用复制。
- VS Code 任务/启动配置按布局生成相对路径；旧版未修改配置可自动升级。
- 新增 `tools/macos/README.md`、`README_zh.md`；开发手册更名为
  `docs/macOS-development.md` 以对应官方 PR 结构。
- 当时自测 **65 项**；在本地 SDK 构造的官方布局暂存目录中通过全部测试、
  doctor 17/17、setup/new/build、clean 预演与一次硬件烧录（复用既有保活进程）。
- 在官方 `main` 真实克隆（commit `fb9aecf`）上复制 `tools/macos/` 后验证：
  当时 65 项测试、doctor（硬件离线时 15 通过/1 警告）、setup、先 setup 后 new、
  Blink 构建、clean 预演（3→3）与 VS Code 路径；同时完成本地 SDK 1.0.0 的
  示例构建覆盖矩阵（12 个新增示例：7 通过、5 个源码/API 不匹配）。
- 23:30 后本机开发板/探针/串口曾短暂离线；**23:40 用户重新连接后**补做了真实串口、
  官方 main 固件烧录、`--keepalive` 从零启动、未知占用者拒绝与 GDB attach/detach
  验证，见第 19 节。

后续均已补测：等待重新插入探针、VS Code `cortex-debug`（见第 20 节）。
仍未验证：真实双板硬件、显示/网络/USB/NPU 等更多示例与完整双核/rpmsg 工作流。

---

## 19. 2026-12-16 23:40 硬件恢复后的补测（摘要）

- **真实串口控制台**：`tb serial --probe <UID> --send help` 捕获 RT-Thread 启动 banner、
  `Hello RT-Thread!`、RGB flicker 启动文本、`msh >` 提示符、`help` 命令列表与
  周期性 LED 调试日志（5,014 字节；官方 main 固件烧录后又捕获 2,998 字节的 shell 输出）。
- **官方 main 固件上板**：在官方 main 克隆中构建 `project/Blink`，分别用“复用既有
  保活”和“停止保活后 `--keepalive` 从零启动”两种方式烧录，均 pyOCD 退出码 0；
  固件 SHA-256 为 `66015f607ec5014f759580dc87b2db7c2815e2a26fac8afe12f160ff1c210a16`。
- **`--keepalive` 从零启动**：无任何 holder 时启动托管保活、打开 `<serial-port>` 并完成
  烧录；随后成功切回 `tb serial --probe` / `tb hold --probe` 保持在线。
- **未知占用者拒绝**：独立 Python 进程持有串口时，`tb flash --keepalive` 返回 2 并报
  未知 PID，未烧录；终止占用后恢复保活。
- **GDB server + gdb CLI**：官方 main 固件上 `tb debug ... --probe <UID> --keepalive
  -- --connect attach --port 3334` 启动成功；`arm-none-eabi-gdb` attach 到
  `idle_thread_entry`、detach 成功，server 退出。
- **运行中保活接管**：在 debug server 运行期间终止已识别外部 holder，watcher 自动
  启动托管保活；串口/探针未掉线，随后 GDB attach/detach 仍成功。
- **等待重新插入探针**：探针离线时先启动 `tb flash ... --keepalive --keepalive-timeout 300`，
  用户插回 USB-DBG 后托管保活自动打开串口、选择正确 UID 并完成烧录；命令结束后恢复
  持久 `tb hold --probe`，`tb doctor` 17/17。
- **环境诊断**：运行 `tb setup` 补齐链接后 `tb doctor` 为 17 通过 / 0 警告 / 0 失败。
- 详细命令与结果见第 11 节与本手册第 19 节；原始串口/GDB 日志不纳入版本库。

仍未验证：真实双板硬件、官方 main 全部示例与其他外设示例、完整双核/rpmsg
工作流。

---

## 20. 2026-12-17 00:00 VS Code cortex-debug 实测与 GDB 15.3.1 断点崩溃（摘要）

- 用户授权联网安装 `marus25.cortex-debug` 1.12.1（及 `mcu-debug.*` 依赖），在 VS Code
  1.149.0 上验证。
- 修复 `tb vscode` 生成配置：增加 `serverpath`/`gdbPath`/`armToolchainPath`；增加
  `overrideGDBServerStartedRegex`（pyOCD 0.45.1 输出 `GDB server listening on port`，
  cortex-debug 1.12.1 默认等待 `GDB server started on port`）；支持本地
  `TB_GDB_PATH` 覆盖 GDB 路径。
- **默认 GDB 15.3.1 的断点崩溃**：`arm-none-eabi-gdb`（GDB 16.3.90）对项目 ELF 执行
  `-break-insert` 即 SIGSEGV（`code_breakpoint::code_breakpoint`，`EXC_BAD_ACCESS`），
  与 cortex-debug/路径无关；attach/detach 不受影响。VS Code 会表现为 session 启动后
  在 `setBreakpoints` 阶段崩溃。
- **可用 GDB 13.2**：将 `TB_GDB_PATH` 指向 e2 studio 自带的 Arm GNU Toolchain 13.2.Rel1
  GDB（13.2.90）并重新 `tb vscode` 后，根配置与工程配置均验证成功：
  preLaunchTask 构建 → session → main (`ra_gen/main.c:5`) → `hal_entry.c:44` 断点 →
  next 到第 45 行 → 正常结束。
- 未在真实 UI 中点击 `${input:tbTarget}` 选择器；多板时在 VS Code 里选择探针未验证。
  本手册第 7.3 节与第 20 节记录了结果；原始 DAP/GDB server 输出不纳入版本库。

---

## 21. 2026-12-17 v0.3.1：审查问题修复（摘要）

本轮只修复 2026-12-17 审查指出的三个问题，不新增功能；未执行烧录，官方 PR 仍暂缓。

- **`clean` 预演经 `SCONSFLAGS` 误删固件**：`_cmd_clean` 原来只检查命令行参数。
  v0.3.1 的 `_is_scons_dry_run(args, env)` 同时解析命令行与 `SCONSFLAGS`（`shlex` 分词，
  支持 `-n` 短选项组合及 `--dry-run` 等长选项）。真实执行
  `SCONSFLAGS=-n tools/macos/tb clean -p Titan_basic_blink_led` 后 `rtthread.*` 保持
  3 个文件，未再误删。
- **直接构建官方原始示例污染 SDK**：`tb build` 新增 `build_preflight_issues()`；
  未将 `HAL_Drivers` 重定向到 `build/libraries/HAL_Drivers` 的 SConstruct（典型为
  官方 `project/` 原始示例）会在 scons 前被拒绝（退出码 2），不再写入
  `libraries/HAL_Drivers/*.o`。提示使用 `tb new NAME --from <示例>` 创建适配副本；
  `tb new` 的适配流程与已适配工程构建不受影响。
- **多板串口 UID 误匹配**：`select_port()` 对有明确 USB 序列号的设备只做完全匹配；
  端口名子串回退仅用于 USB 序列号为空的设备。模拟 `ABC123` 设备时，
  `ABC123` 命中，`ABC12`/`ABC1231` 均返回未选中；防止向错误串口发送指令。
- 新增回归测试：`SCONSFLAGS` 预演保留固件（含非预演对照）、构建前预检拒绝/适配后
  放行、UID 严格匹配。自测 **70 项通过**；无 SDK 的独立测试 69 通过 + 1 跳过。
- 本轮命令与结果见本手册第 11 节与第 21 节。

---

## 22. 2026-12-17 晚 v0.3.2：SCons 参数边界与清理确认修复

- **`clean -- --help/--version` 不再误删固件**：`_cmd_clean` 在 scons 返回 0 后比较
  项目文件快照，只有实际发生文件删除时才删除 `rtthread.*`；查询类命令返回 0 并
  保留固件。真实运行 `tb clean -p Titan_basic_blink_led -- --help`、`--version`
  及 `SCONSFLAGS=--help` 均为 3 → 3；正常 `tb clean` 仍 3 → 0 并可 `tb build` 重建。
- **build/clean 共用工程安全检查**：
  - `build_preflight_issues()` 改用 `tokenize` 检查活跃的 `SConscript(HAL_Drivers)` 调用
    上的 `variant_dir`，注释里的配置不算数。
  - 拒绝 `-C/--directory`、`-f/--file/--makefile/--sconstruct`、`-D`、
    `-u/--up/--search-up`、`-U`，argv 与 `SCONSFLAGS` 都检查。真实
    `SCONSFLAGS="-C ../Titan_basic_buzzer" tb build -p Titan_basic_blink_led` 返回 2，
    不调用 scons。`tb clean` 对未适配官方示例同样拒绝（返回 2，SDK 中已有对象保留）。
- **USB 序列号缺失时拒绝选择**：`select_port()` 不再做端口名模糊匹配；无法确认时
  返回错误提示 `--port`。`tb serial` 等待函数对这类错误立即抛 `ToolkitError`，
  `tb hold` 返回 1；`_inspect_holders` 也立即报错。
- 新增回归测试覆盖 help/version、SCONSFLAGS 查询、目录/SConstruct 覆盖参数、注释
  `variant_dir`、未适配 clean、无序列号 UID 以及 serial/keepalive 快速失败；
  自测 70 → **77 项**（无 SDK 独立测试 76 通过 + 1 跳过）。
- 本轮未烧录、未修改硬件；官方 PR 仍暂缓。本轮命令与结果见本手册第 11 节
  与第 22 节。

---

## 23. 2026-12-17 深夜 v0.3.3：局部清理、SCONSFLAGS 顺序与 hold 提示

- **局部清理保留其他产物**：`tb clean -p Titan_basic_blink_led -- build/board/ra8_it.o`
  只删除指定对象（`.o` 72→71），固件 3→3 保留；随后 `tb build` 恢复对象成功。
  只有没有显式目标且快照确认实际清理时才额外删除 `rtthread.*`；目标识别会跳过
  `-j 8`/`--jobs 8` 等选项值，并覆盖 `SCONSFLAGS` 中的目标。
- **SCONSFLAGS 先于 argv**：Toolkit 按 SCons 的 `SCONSFLAGS.split() + argv[1:]` 顺序
  统一做工程切换、预演和目标检查，`--` 只终止其后的选项。真实
  `SCONSFLAGS="-C ../Titan_basic_blink_led" tb build -p Titan_basic_blink_led -- --`
  与对应 clean 组合均返回 2，未调用 scons；预演参数顺序也有回归测试。
- **按命令给出串口提示**：`select_port()` 的通用错误不再硬编码 `--port`；`tb serial`
  仍提示 `--port <DEV>`，`tb hold` 返回 1 并提示不支持 `--port`、改用
  `tb serial --port <DEV>`（同时保活）或修复 USB 序列号；keepalive 路径同理。
- 新增/更新回归测试覆盖局部清理目标、`SCONSFLAGS` 目标、`-j 8` 选项值、环境变量
  预演优先、`-- --` 顺序、hold 专有提示；自测 77 → **82 项**（无 SDK 82 项中 81 通过
  + 1 跳过）。本轮未烧录、未修改硬件；官方 PR 仍暂缓。本轮命令与结果见本手册
  第 11 节与第 23 节。

---

## 24. v0.3.4：SCons 赋值/清理语义与串口歧义快速失败

本轮只修复 v0.3.3 的两项已确认缺陷，不新增功能；先在隔离工作区运行硬件无关自测，
未执行烧录、未修改硬件；独立测试最终有 SDK 时 97/97、无 SDK 时 96 通过 + 1 跳过。

- **SCons 变量赋值不再被当作清理目标**：`_scons_positional_args` 对齐 SCons 4.x
  `Main.py`：`SCONSFLAGS.split()` 先于 argv；字面 `--` 之前的 `parser.largs` token
  中含 `=` 的按变量赋值处理（例如 argv 或 `SCONSFLAGS` 里的 `DEBUG=1`），不再触发
  “局部清理”而保留固件；字面 `--` 之后即使含 `=` 也按显式目标处理。`tb` 自身的
  `--` 分隔符先被移除。共享工程安全检查与 `SCONSFLAGS` 优先顺序保持不变。
- **查询/交互请求显式保护**：新增 `_scons_flags_info_or_interactive`，显式识别
  `-h/--help/-H/--help-options/-v/--version/--interactive/--interact/-q/--question`（仅选项区域，跳过带值
  选项的参数；`-i` 是 ignore-errors，不当作交互）；这些调用保留 `rtthread.*`。
- **确认的普通完整清理幂等删除残留固件**：`_cmd_clean` 在共享工程安全检查通过、
  `scons -c` 返回 0，且没有预演/查询/交互/显式目标时，无条件删除
  `rtthread.hex/.bin/.elf/.map`；即使 SCons 已无对象可删也会清理残留固件，重复执行
  仍返回 0。失败返回、预演、查询/交互与局部清理继续保留固件。
- **`tb serial` 多板歧义立即失败**：自动选择（无 `--port`、无 `--probe`）检测到多个
  候选探针/串口时，`_wait_for_port` 立即抛错，不再等待后选中剩余板卡；交互会话与
  `--send` 都在 `os.open`/写入前失败，并提示 `--probe <UID>` 或 `--port <DEV>`。
  零设备等待、显式 `--port` 优先级、`--probe` 精确 UID 语义与未知序列号快速失败不变。
- **测试**：新增/更新回归测试（82 → **97 项**）：argv/`SCONSFLAGS` 赋值、字面 `--`
  后含 `=` 目标、无对象时幂等清理、局部清理保留额外固件、失败保留固件、查询/交互/
  预演保留固件、版本文本、双板歧义快速失败（含 `--send` 与交互）、两板变一板不打开/
  写入、零设备等待后选择、显式 `--port` 绕过扫描、已知 UID 与未知序列号。
- 隔离环境测试结果：`python3 -m unittest discover -s tools/macos/tests -p test_toolkit.py`
  → **97 项，96 通过，1 跳过**（SDK_ROOT 未配置时的 SDK 检查）。详见
  [verification-log.md](verification-log.md) 顶部 v0.3.4 条目。

---

- 最终复验：带 SDK 自测及独立测试 97/97，未配置 SDK 时 96 通过 + 1 跳过；官方 SDK 临时副本真实构建、赋值清理、重复清理、局部清理、查询/预演保护及工程隔离均通过，SDK 残留 0。真实双板仍待验证。

## 附：一句话总结

- 工具链在 `tools/macos/`、项目在工程目录、参考资料在只读目录，**别改参考目录**。
- 构建、清理、脚手架、SWD 连接、Blink 烧录、GDB server + gdb attach/detach
  以及按键/蜂鸣器示例（前序会话）均有成功记录；
  `--probe` 串口映射、真实串口控制台、`--keepalive` 从零启动/等待重新插入、未知
  占用者拒绝、运行中保活接管、官方 main 布局与固件上板均已实测；
  VS Code cortex-debug 的构建/连接/断点/单步/结束已用 GDB 13.2 + `TB_GDB_PATH`
  验证（默认 GDB 15.3.1 断点会崩溃）。真实多板硬件仍待验证。
- 探针（`RA4M2 CMSIS-DAP Probe`）≠ 目标（`r7ka8p1*`），**`--target` 必须显式指定**；
  只接受 RA4M2 探针，多探针用 `--probe`。
- 工具链不会因工程名拼错而回退默认工程，也不会在 `clean` 失败后继续删文件。
- 遇到问题请用第 12 节模板记录，并**如实区分**已验证 / 假设 / 未完成。
