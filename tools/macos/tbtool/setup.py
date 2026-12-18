"""Create SDK links for workspace projects and a stable CMSIS-Pack link."""
from __future__ import annotations

from pathlib import Path

from .common import ToolkitError
from .config import Config
from .projects import Project


def require_sdk(cfg: Config) -> Path:
    if cfg.sdk_root is None:
        raise ToolkitError(
            "未设置 SDK_ROOT。请在本地配置（config/local.env）中填写 SDK 根目录。"
        )
    if not (cfg.sdk_root / "rt-thread").is_dir() or not (cfg.sdk_root / "libraries").is_dir():
        raise ToolkitError(
            f"SDK_ROOT 不正确（需要同时包含 rt-thread/ 与 libraries/）：{cfg.sdk_root}"
        )
    return cfg.sdk_root


def ensure_sdk_links(cfg: Config, project: Project) -> list[str]:
    sdk_root = require_sdk(cfg)
    messages: list[str] = []
    for name in ("rt-thread", "libraries"):
        source = sdk_root / name
        destination = project.path / name
        if destination.is_symlink():
            if destination.resolve() == source.resolve():
                messages.append(f"已是最新链接：{destination} -> {source}")
                continue
            destination.unlink()
            destination.symlink_to(source, target_is_directory=True)
            messages.append(f"更新链接：{destination} -> {source}")
            continue
        if destination.exists():
            raise ToolkitError(f"{destination} 已存在且不是符号链接，setup 不会覆盖它。")
        destination.symlink_to(source, target_is_directory=True)
        messages.append(f"创建链接：{destination} -> {source}")
    return messages


def ensure_pack_link(cfg: Config) -> str:
    if cfg.pyocd_pack is None:
        raise ToolkitError("未配置 PYOCD_PACK，无法建立 pack 链接。")
    if not cfg.pyocd_pack.is_file():
        raise ToolkitError(f"找不到 PYOCD_PACK 指定的 CMSIS-Pack：{cfg.pyocd_pack}")
    destination_dir = cfg.config_root / "packs"
    destination_dir.mkdir(parents=True, exist_ok=True)
    destination = destination_dir / cfg.pyocd_pack.name
    if destination.is_symlink():
        if destination.resolve() == cfg.pyocd_pack.resolve():
            return f"已是最新 pack 链接：{destination} -> {cfg.pyocd_pack}"
        destination.unlink()
        destination.symlink_to(cfg.pyocd_pack)
        return f"更新 pack 链接：{destination} -> {cfg.pyocd_pack}"
    if destination.exists():
        return f"pack 路径已存在（非符号链接，保持不动）：{destination}"
    destination.symlink_to(cfg.pyocd_pack)
    return f"创建 pack 链接：{destination} -> {cfg.pyocd_pack}"
