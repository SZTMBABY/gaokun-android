# 预编译内核与设备树目录

本目录按与本仓 Android 树 `device/huawei/gaokun3/prebuilt-boot/` 相同的规矩处理：**二进制不入库**，整目录忽略、只放行本文件。构建前由 CI 现造占位件，或由本机自备真实产物放进来。

## 为什么需要这两个文件

OrangeFox 的 `build/tasks/kernel.mk` 看不到内核源码树时（`BoardConfig.mk` 显式把 `TARGET_KERNEL_SOURCE` 置空），必须由 `TARGET_PREBUILT_KERNEL` 给出内核，否则在配置阶段就报 `"NO KERNEL"` 中止。`BOARD_PREBUILT_DTBIMAGE_DIR` 同理，它一旦非空，`kernel.mk` 就跳过「自己编 dtb」的整段规则，改由该目录提供。这是即使只做 recovery 也绕不开的构建系统前置。

## 目录内容

- `vmlinuz.efi`：`TARGET_PREBUILT_KERNEL` 指向它。
- `dtb/gaokun3.dtb`：`BOARD_PREBUILT_DTBIMAGE_DIR` 指向 `dtb/`。该目录下必须**只有一个** `.dtb`，否则会把 `*.dtb` 按文件名排序首尾拼接。

两者都不入库。CI 用 `.github/workflows/build-orangefox.yml` 的 *Generate build placeholders* 步骤现造最小占位件，只为让构建系统过检查：这样产出的 `recovery.img` 里内核段与 DTB 段都是无意义数据，**整镜像不可刷**，只能从中取出 ramdisk。

## 用真实产物替换

本机是 UEFI + 主线内核，recovery 由 ESP 上的 BLS 条目加载，实际生效的是 ramdisk；内核与 DTB 来自 Android 侧同一套 `device/huawei/gaokun3/prebuilt-boot/`。要从 `recovery.img` 里取出可直接用的构件时，在构建前把真实文件放到这两个位置：

```sh
cp /path/to/vmlinuz.efi        device/huawei/gaokun3-fox/prebuilt-boot/vmlinuz.efi
cp /path/to/gaokun3.dtb        device/huawei/gaokun3-fox/prebuilt-boot/dtb/gaokun3.dtb
```

要求见 [Android 树的预编译启动资源说明](../../gaokun3/prebuilt-boot/README.md)。
