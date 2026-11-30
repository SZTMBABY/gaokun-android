# recovery 镜像级移植（recovery-port）

把别的机器的现成 recovery ramdisk 改造成 gaokun3 能用的 ramdisk，**不从源码构建**。

这条路成立的前提是：TWRP / OrangeFox 的 `recovery` 主程序是通用的 aarch64 用户态程序，它和 SoC 之间只隔着内核暴露的接口（fbdev、input、device-mapper、vfat/ext4 驱动）。换掉内核与设备配置之后，同一个二进制能在另一台机器上跑起来——前提是补齐它要的分区节点、屏幕参数和电池路径。

三条工具的职责：

| 工具 | 作用 |
| --- | --- |
| `rdtool.py` | ramdisk 容器的解包与重打包：识别 gzip / lz4 / lz4-legacy / zstd / xz / bzip2 / 裸 cpio，解开成目录树，再原样打回去 |
| `bootimg.py` | Android boot / vendor_boot 镜像拆包：解析 header v0–v4，取出 kernel / ramdisk / dtb / cmdline，vendor_boot 还能按片段类型只取 recovery 那一片 |
| `port.py` | 拿本仓库 `device/huawei/gaokun3-fox/` 的配置去改母本目录树：换分区表、换 flags、换设备 rc、改属性、清母本内核模块 |

## 为什么不用 mkbootimg

本机没有 recovery 分区，引导链是 UEFI → systemd-boot → BLS 条目，条目里 `linux` 指向 `Image`、`initrd` 指向 ramdisk，**根本不经过 Android boot.img**。所以最终交付物是一个 initrd（cpio），改一下条目的 `initrd` 一行就能试，不需要 mkbootimg，也不涉及 AVB / boot header 版本这些环节。

`bootimg.py` 在这里的作用是从母本镜像里把 ramdisk 挖出来（母本多半只有 `recovery.img` 或 `vendor_boot.img`）。

## 用法

```bash
py -3 tools/recovery-port/rdtool.py info  <img>              # 看容器格式、条目数
py -3 tools/recovery-port/rdtool.py unpack <img> <dir>       # 解成目录树
py -3 tools/recovery-port/port.py check   <dir>              # 报告母本与本机的差距
py -3 tools/recovery-port/port.py apply   <dir>              # 就地改造
py -3 tools/recovery-port/port.py report  <dir>              # 复核改造结果
py -3 tools/recovery-port/rdtool.py pack  <dir> <out.img> --format gzip
```

母本是 `recovery.img` / `vendor_boot.img` 时，先拆一层：

```bash
py -3 tools/recovery-port/bootimg.py info   <recovery.img>
py -3 tools/recovery-port/bootimg.py ramdisk <recovery.img> out.ramdisk
py -3 tools/recovery-port/rdtool.py unpack  out.ramdisk <dir>
```

`port.py apply` 跑完直接 `rdtool.py pack` 出来的就是可用的 initrd。

## port.py 改了什么

五步，配置全部从 `device/huawei/gaokun3-fox/` 读，不在脚本里另抄一份：

1. **分区表** —— 用本树 `twrp.fstab` 覆盖 `system/etc/twrp.fstab`，并删掉母本残留的 `system/etc/recovery.fstab`。TWRP 优先读 `/etc/twrp.fstab`（`refs/fox-recovery/twrp.cpp:534`），保留旧文件只会让排障分不清谁在生效。
2. **分区标志** —— 用本树 `twrp/recovery/root/system/etc/twrp.flags` 覆盖 `system/etc/twrp.flags`。这个路径不能改：`refs/fox-recovery/partitionmanager.cpp:355` 硬编码 `fopen("/etc/twrp.flags")`。
3. **设备 rc** —— 删掉母本 `init.recovery.<母本代号>.rc`，写入 `init.recovery.gaokun3.rc`。`/init.rc` 里是 `import /init.recovery.${ro.hardware}.rc`，本机 cmdline 有 `androidboot.hardware=gaokun3`，所以文件名必须逐字对上。含 `decrypt`/`usb`/`logd`/`ldconfig`/`mksh` 的通用 rc 保留。
4. **属性** —— 改 `default.prop` / `prop.default` 里的 `ro.product.device`、`ro.product.name`、`ro.product.board`、`ro.board.platform=sc8280xp`、`ro.hardware=gaokun3`、`ro.build.product`、`ro.product.manufacturer`、`ro.product.model`；删掉本机没有的高通专属键（`ro.hardware.keystore` 等）。
5. **清场** —— 删母本的 `.ko`。本机跑自己的主线内核，母本内核模块一个也装不上。

**为什么要整体换分区表而不是逐行删**：母本的分区表里列着 recovery / dtbo / vbmeta / persist / modem 等等，本机 `/dev/block/by-name/` 一共只有 10 项，一个都没有。这些行大多带 `wait`，TWRP 会逐个等到超时，表现是「开机黑屏几十秒才出界面」。逐行删容易漏（母本还有 `slotselect` 变体、`_a`/`_b` 后缀、`emmc` 与 `ext4` 双写），整体替换才是可验证的做法。

## 本机的事实来源

`port.py` 里的 `LOCAL_PARTITIONS` 是设备实测的 10 项（`adb shell ls /dev/block/by-name/`），不是从母本推的：

```
boot_a boot_b metadata misc super userdata
EFI_system_partition Basic_data_partition Microsoft_reserved_partition nvme0n1
```

设备树九文件里的显示与电池参数同样来自实测，`port.py` 只引用不复制：

- 面板 1600×2560、`stride` 6400、`bpp` 32 → `TW_ROTATION := 0`、`OF_SCREEN_H := 2560`
- 背光 `/sys/class/backlight/ae96000.dsi.0`，`max_brightness` 4095 → `TW_MAX_BRIGHTNESS := 4095`
- 电池 `gaokun-ec-battery`（没有标准的 `battery` 节点）→ `TW_CUSTOM_BATTERY_PATH`

## 母本选型

要求：aarch64、走 fbdev 而不是纯 drm、不依赖 health HAL。屏幕分辨率相同的机器最省事。

首选 **Xiaomi Pad 5（`nabu`）**：面板同为 1600×2560，同样是 Virtual A/B 且没有 recovery 分区，OrangeFox 有现成发布版（`OrangeFox-R12.0-Unofficial-nabu.img`）。它是原生横屏、本机竖屏，`TW_ROTATION` 与 `OF_SCREEN_H` 的取值已经算好，改配置即可。

拿到母本后 `port.py check` 会先告一遍差距再动手，`report` 负责改完复核。

## 校验

```bash
py -3 tools/recovery-port/test/test_roundtrip.py
```

自造夹具覆盖：cpio 三类魔数、目录 / 文件 / 软链 / 硬链接 / 字符设备、名字长度非 4 倍数、gzip / xz / lz4 / zstd 四种容器往返、boot header v2、vendor_boot v4 片段表。

另外拿真实镜像做过往返验证：`tools/recovery-diag/build/aosp/recovery-ramdisk.img`（gzip，15423748 字节）解出的 cpio 与既有 `ramdisk.cpio` 逐字节相同；`unpack` + `pack` 走一遍 640 个条目，字段差异为 0。

## Windows 上的两个坑

`rdtool.py` 把 cpio 的元数据与磁盘文件分开存：解包时在输出目录写 `.cpio-manifest.json`，重打包一律从清单还原。原因是 Windows 上 `chmod` 是空操作、`ln -s` 直接报 `EPERM`——权限位和软链只能存在清单里，不能指望磁盘。软链在磁盘上退化成 `<path>.__link`（内容是目标路径的文本文件）。

所以：**别手工改动解包目录里的文件权限或软链**，改了也不会进镜像；要改软链目标就改 `.cpio-manifest.json`。
