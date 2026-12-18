# sdk-bsp-ra8p1-titan-board

**中文** | [**English**](README.md)

## 简介

中文页

sdk-bsp-ra8p1-titan-board 是 RT-Thread 团队对 `Titan Board` 开发板所作的支持包，也可作为用户开发使用的软件SDK，让用户可以更简单方便的开发自己的应用程序。

Titan Board 开发板是 RT-Thread 推出基于瑞萨 Cortex-M85 与 Cortex-M33 双核架构 R7KA8P1 芯片，为工程师们提供了一个灵活、全面的开发平台，助力开发者在嵌入式物联网领域获得更深层次的体验。

![img](figures/big.png)

## 目录结构

```
$ sdk-bsp-ra8p1-titan-board
├── docs
│   ├── ra8p1-datasheet.pdf
│   ├── ra8p1-users-manual.pdf
│   ├── Titan_Board_schematic.pdf
│   ├── macOS-development.md
│   ├── sdk-example-build-matrix.md
│   └── source
├── figures
├── libraries
├── rt-thread
├── project
│   ├── Titan_basic_blink_led
│   ├── Titan_basic_buzzer
│   ├── Titan_basic_key_irq
│   ├── Titan_component_flash_fs
│   ├── Titan_component_netutils
│   ├── Titan_display_camera_ceu
│   ├── Titan_display_camera_mipi_csi
│   ├── Titan_display_mipi_lvgl
│   ├── Titan_display_rgb_lvgl
│   ├── Titan_driver_adc
│   ├── Titan_driver_can
│   ├── Titan_driver_eth
│   ├── Titan_driver_gpt
│   ├── Titan_driver_hyperram
│   ├── Titan_driver_iic_ist8310
│   ├── Titan_driver_mipi_lcd
│   ├── Titan_driver_rgb_lcd
│   ├── Titan_driver_rs485
│   ├── Titan_driver_rtc
│   ├── Titan_driver_sdcard
│   ├── Titan_driver_spi_bmi088
│   ├── Titan_driver_usb_hhid
│   ├── Titan_driver_usb_pcdc
│   ├── Titan_driver_wdt
│   ├── Titan_driver_wifi
│   ├── Titan_dual_core
│   │   ├── Titan_dual_core0
│   │   ├── Titan_dual_core1
│   ├── Titan_factory
│   ├── Titan_mlc_rpmsg_lite
│   │   ├── Titan_rpmsg_master
│   │   └── Titan_rpmsg_remote
│   ├── Titan_Openmv
│   ├── Titan_npu_ai_face_detection
│   └── Titan_template
├── tools
│   └── macos
├── README.md
├── README_zh.md
└── sdk-bsp-ra8p1-titan-board.yaml
```

- sdk-bsp-ra8p1-titan-board.yaml：描述 Titan Board 的硬件信息
- docs：开发板原理图，文档以及 datasheets 等
- libraries ：Titan Board 通用外设驱动
- project：示例工程文件夹
- rt-thread： rt-thread 源码
- tools/macos：Apple Silicon macOS 原生命令行工具链与文档

## 使用方式

`sdk-bsp-ra8p1-titan-board` 支持 **RT-Thread Studio** 开发方式

## **RT-Thread Studio 开发步骤**

1. 打开 RT-Thread Studio ，安装 Titan Board 开发板支持包（如有最新建议安装最新版本，下图版本仅供参考）

2. 新建 Titan Board 工程，选择左上角文件->新建->RT-Thread 项目->基于开发板，可以创建示例工程或模板工程

![image-20250820093045202](figures/image-20250820093045202.png)

3. 进行工程的编译和下载：

<img src="figures/image-20250820093329972.png" alt="image-20250820093329972" style="zoom: 200%;" />


## macOS 开发方式（Apple Silicon）

除 RT-Thread Studio 外，仓库还提供原生 macOS 命令行工具链 `tools/macos/tb`，支持
工程创建/构建/清理、探针检查、烧录、GDB 调试与串口保活。Windows 与 RT-Thread Studio
开发流程保持不变。

### 快速开始

```bash
# 在仓库根目录执行
cp tools/macos/config/local.env.example tools/macos/config/local.env
# 按需编辑 local.env；doctor/flash/debug 需要设置 PYOCD_PACK

./tools/macos/tb doctor
./tools/macos/tb setup
./tools/macos/tb new Blink --from Titan_basic_blink_led
./tools/macos/tb build -p Blink -j8 -s
./tools/macos/tb clean -p Blink -- --dry-run
```

- 依赖：Python 3.9+、SCons、pyOCD 与 Arm GNU Toolchain；可安装到
  `tools/macos/.venv`、`tools/macos/toolchains`，或直接使用 `PATH`。
- 烧录/调试必须显式指定 `--target r7ka8p1jf` 或 `r7ka8p1kf`；多块板用
  `--probe <UID>`。工具只接受 TitanBoard 的 `RA4M2 CMSIS-DAP Probe`。
- `tb build` 与 `tb clean` 共用工程安全检查：未适配（无有效 `variant_dir`，注释中
  的不算）的 SDK 原始示例，以及 `-C`、`-f`、`-D`、`-u`、`-U` 等改变实际工程目录/
  SConstruct 的参数（包括 `SCONSFLAGS`）都会以退出码 2 被拒绝；请用 `tb new`
  创建适配后的副本。参数按 SCons 实际顺序解析（`SCONSFLAGS` 先于 argv；`--` 只
  终止其后的选项），末尾 `--` 不能隐藏环境覆盖。`tb clean` 识别 `SCONSFLAGS` 中的
  预演参数，查询、交互、失败及局部清理均保留固件。SCons 变量赋值（如
  `DEBUG=1`）不视为目标；成功的普通完整清理即使无对象可删也会删除残留固件。
  自动串口选择检测到多板歧义时立即失败，请明确指定 `--probe <UID>` 或 `--port <DEV>`。设备有明确 USB 序列号时
  UID 必须完全匹配（大小写不敏感）；无序列号时显式 `--probe` 无法确认身份会报错，
  `tb serial` 提示 `--port <DEV>`，`tb hold` 提示改用 `tb serial --port <DEV>`。
- 使用说明见 [tools/macos/README_zh.md](tools/macos/README_zh.md)；硬件、探针、串口
  与排障见 [docs/macOS-development.md](docs/macOS-development.md)。
