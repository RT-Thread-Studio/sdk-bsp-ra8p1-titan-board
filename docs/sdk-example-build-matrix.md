# SDK 示例构建覆盖（本地 SDK 1.0.0）

> 记录日期：2026-12-16（Asia/Shanghai）
> 工具链：v0.3.3，工作区模式（`tools/macos/tb`）
> SDK：本地只读参考 SDK 1.0.0（`SDK_ROOT`）
> 目的：检查 `tb new` 的 macOS 构建系统适配能覆盖多少 SDK 示例，以及哪些示例
> 仍需要源码级手工修复。**这些构建成功不代表已在板卡上验证过功能。**

## 方法

1. 在临时工作区复制当前 `tools/macos/`，配置 `SDK_ROOT`/`PYOCD_PACK`，并准备
   工具链/`.venv` 链接（不修改只读 SDK）。
2. 对每个示例执行：
   ```bash
   tb new <NAME> --from <EXAMPLE> --no-vscode
   tb build -p <NAME> -j8 -s
   ```
3. 检查构建退出码和 `tb doctor` 的 `reference hygiene`（无 `.o/.d/.a/.pyc` 污染）。

## 结果

| SDK 示例 | `tb new` | `tb build` | 说明 |
| --- | --- | --- | --- |
| `Titan_basic_blink_led` | 通过 | 通过 | 工作区已有工程，作为基线；此前已烧录验证 |
| `Titan_basic_key_irq` | 通过 | **失败** | `src/hal_entry.c:48`：`rt_pin_attach_irq` 回调参数类型不兼容。已有工作区副本做过手工修复，见开发手册第 14 节 |
| `Titan_template` | 通过 | 通过 | 默认模板；`tb new` 无警告 |
| `Titan_driver_adc` | 通过 | **失败** | SDK `libraries/HAL_Drivers/drv_adc.c:85` 调用 `R_ADC_Close`，FSP 头文件提供的是 `R_ADC_B_Close`（SDK/FSP 版本不匹配） |
| `Titan_driver_gpt` | 通过 | 通过 | 生成 `rtthread.elf` |
| `Titan_driver_rtc` | 通过 | 通过 | 生成 `rtthread.elf` |
| `Titan_driver_wdt` | 通过 | 通过 | 生成 `rtthread.elf` |
| `Titan_driver_rs485` | 通过 | 通过 | 生成 `rtthread.elf` |
| `Titan_driver_sdcard` | 通过 | 通过 | 生成 `rtthread.elf` |
| `Titan_driver_iic_ist8310` | 通过 | **失败** | `packages/ist8310-latest`：`rt_thread_create` 入口类型不兼容，`atan2f` 隐式声明（缺少 math 头/链接） |
| `Titan_component_flash_fs` | 通过 | **失败** | `board/ports/hyperflash/`：缺少 `APP_ERR_RETURN`、`ospi_b_wait_operation`，且 FSP 回调参数类型不兼容 |
| `Titan_dual_core/Titan_dual_core0` | 通过 | 通过 | 仅验证了把嵌套子工程复制为独立工程并构建单核镜像；未验证双核协同/`core1` 联合构建 |
| `Titan_mlc_rpmsg_lite/Titan_rpmsg_master` | 通过 | **失败** | `board/ports/rpmsg-adapt/app/`：`rt_thread_create` 入口类型不兼容 |
| `Titan_dual_core/Titan_dual_core1` | 未测试 | 未测试 | 双核子工程工作流尚未设计 |
| `Titan_mlc_rpmsg_lite/Titan_rpmsg_remote` | 未测试 | 未测试 | 同上 |
| 其他显示/摄像头/网络/WiFi/USB/NPU/Factory 示例 | 未测试 | 未测试 | 未在本轮覆盖 |

统计（不含 `Titan_basic_blink_led` 基线）：共新增测试 12 个示例，**7 个构建通过**
（`Titan_template`、`Titan_driver_gpt`、`Titan_driver_rtc`、`Titan_driver_wdt`、
`Titan_driver_rs485`、`Titan_driver_sdcard`、`Titan_dual_core/Titan_dual_core0` 单镜像），
**5 个失败**（`Titan_basic_key_irq`、`Titan_driver_adc`、`Titan_driver_iic_ist8310`、
`Titan_component_flash_fs`、`Titan_mlc_rpmsg_lite/Titan_rpmsg_master`）。
`tb new` 对全部测试示例（包括嵌套示例）均成功完成复制与构建文件适配。

## 结论与边界

- `tb new` 的复制、SConstruct/rtconfig 适配和链接流程在这些示例上工作正常；
  失败集中在**工程源码或 SDK/FSP/RT-Thread 版本接口不匹配**，不是 macOS 构建
  系统适配问题。这些修复涉及驱动/协议栈语义，工具链不应自动改写；需要按编译
  错误人工处理，或等待上游 SDK 同步。
- 5 个失败的示例已在本文件记录首个阻塞错误，便于后续建立"哪些示例可构建"表。
- `Titan_basic_key_irq` 的已有工作区副本与 SDK 原始示例不同：工作区副本已手工
  修复回调签名，因此工作区中它可以构建；重新从 SDK `tb new` 得到的副本仍需修复。
- 本轮只验证构建，不验证烧录/外设功能；`reference hygiene` 未发现 SDK 参考目录
  产生构建产物。
- 该矩阵基于本地 SDK 1.0.0，不代表官方最新 `main`；官方 `main` 的示例列表还包含
  本地 SDK 没有的工程（如 `Titan_Openmv`、`FAQ_page` 等）。
