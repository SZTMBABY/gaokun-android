# 预编译内核与设备树占位目录

**注意**：本目录中的文件是用于 GitHub Actions 云构建的**占位文件**。

## 当前文件

- `vmlinuz.efi`: 从 nabu (Xiaomi Pad 5) OrangeFox 提取的内核（4.14.336，骁龙 870），**仅作构建占位**
- `dtb/gaokun3.dtb`: 最小占位文件

## Recovery 构建说明

OrangeFox recovery 构建系统要求提供 `TARGET_PREBUILT_KERNEL` 和 `BOARD_PREBUILT_DTBIMAGE_DIR`，即使是 recovery-only 构建。这些文件用于满足构建系统的检查，实际 recovery.img 可能不会包含或使用这些内核/dtb。

真正的 gaokun3 内核（主线 Linux 7.2.y + SC8280XP 补丁）和设备树应在外部构建，参见 `device/huawei/gaokun3/prebuilt-boot/README.md`。

## 构建流程

GitHub Actions workflow 会将 `device/huawei/gaokun3-fox/` 链接为 `device/huawei/gaokun3/`，因此 `BoardConfig.mk` 中的路径 `device/huawei/gaokun3/prebuilt-boot/` 会正确指向本目录。
