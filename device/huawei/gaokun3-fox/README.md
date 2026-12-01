# OrangeFox Recovery 设备树（`gaokun3`）

Huawei MateBook E Go（`gaokun3`，Snapdragon 8cx Gen 3 / `SC8280XP`）的 OrangeFox Recovery 设备树。本机是 UEFI + systemd-boot + 主线内核的 Android 设备，**没有 recovery 分区**，recovery 以独立 initrd 的形式经 ESP 上的 BLS 启动条目加载。

本目录只负责 recovery，不构建完整 Android 系统。Android 本体见并列的 [`device/huawei/gaokun3/`](../gaokun3/)。

## 一、目录为什么叫 `gaokun3-fox`

AOSP 的 `build/make/core/board_config.mk` 用 `find device -maxdepth 4 -path '*/$(TARGET_DEVICE)/BoardConfig.mk'` 定位板级配置，且 `TARGET_DEVICE_DIR` 不允许在 makefile 里指定（只能从命令行给）。若本目录直接命名 `gaokun3`，就会与已有的 Android 树撞名：同一棵树里会报 `Multiple board config files for TARGET_DEVICE`，而只拷一棵树时又会命中另一棵。

因此仓库里的目录名带 `-fox` 后缀，`PRODUCT_DEVICE` 仍是 `gaokun3`；构建时把本目录**拷成** OrangeFox 树里的 `device/huawei/gaokun3`：

```sh
cp -a <本仓>/device/huawei/gaokun3-fox <OrangeFox 树>/device/huawei/gaokun3
```

拷贝后的名字与 `PRODUCT_DEVICE` 一致，`lunch twrp_gaokun3-ap2a-eng` 才能正确定位到 `BoardConfig.mk`。`twrp_gaokun3.mk` 里的 `DEVICE_PATH` 从 `$(lastword $(MAKEFILE_LIST))` 派生（即本文件所在目录），既不从 `PRODUCT_DEVICE` 反推、也不是写死的字面量，所以仓库原名与拷贝后的名字都能直接用，拷贝后无需改任何文件。

## 二、构建

实验分支的CI使用OrangeFox 14.1的独立源码树。按[OrangeFox构建指南](https://wiki.orangefox.tech/dev/building)用官方同步脚本准备源码，应用[Recovery补丁队列](../../../patches/android/bootable-recovery/)，再复制设备树：

```sh
git clone https://gitlab.com/OrangeFox/sync.git orangefox-sync
(cd orangefox-sync && ./orangefox_sync.sh --branch 14.1 --path "$HOME/fox_14.1")
cd "$HOME/fox_14.1"

repo_dir=/path/to/Gaokun-Android
python3 "$repo_dir/scripts/crdroid-tree-fixes.py" --orangefox-14.1 "$PWD"
mkdir -p device/huawei
cp -a "$repo_dir/device/huawei/gaokun3-fox" device/huawei/gaokun3

export FOX_BUILD_DEVICE=gaokun3
source build/envsetup.sh
lunch twrp_gaokun3-ap2a-eng
mka recoveryimage
```

14.1与12.1同属「精简manifest加补丁」的老路：同步脚本拉[TWRP的minimal manifest](https://github.com/nebrassy/platform_manifest_twrp_aosp)再打OrangeFox自己的四个补丁（`patch-manifest`、`patch-remove-minimal`、`patch-vendor-twrp`、`patch-system`），`bootable/recovery`与`vendor/twrp`由脚本另外克隆。树比12.1大（约1357个project对1061个），首次同步需要更多磁盘与时间。

lunch名从两段变成三段：Android 14的envsetup把`twrp_gaokun3-eng`拆成product`twrp_gaokun3`、release`eng`、variant空，直接判非法。release段决定用`build/release`里的哪份配置，这份清单由源码树自己提供，写错会在config阶段报「未找到TARGET_RELEASE的发布配置」并列出可用值。本机的vendor/twrp不带`vars/aosp_target_release`（16.0才有），设备树也没有自己的release配置，只能用树里现成的那份`ap2a`，所以是`lunch twrp_gaokun3-ap2a-eng`。`FOX_BUILD_DEVICE`必须在`source build/envsetup.sh`之前导出，设备树的`vendorsetup.sh`靠它判断该不该启用本设备的OrangeFox选项。

`prebuilt-boot/`不入库（二进制整目录忽略、只放行README）。CI在构建前现造占位件，只为让构建系统过检查，产出的`recovery.img`内核段与DTB段都是无意义数据，**整镜像不可刷**；本机自建时用真实的`vmlinuz.efi`和`dtb/gaokun3.dtb`替换（要求见[预编译启动资源说明](prebuilt-boot/README.md)）。`BoardConfig.mk`显式清空`TARGET_KERNEL_SOURCE`，让构建使用预编译内核。

本机从UEFI加载独立的recovery ramdisk。这里的`recoveryimage`用于生成供提取ramdisk的`$(PRODUCT_OUT)/recovery.img`。

## 三、文件说明

| 文件 | 作用 |
| --- | --- |
| `AndroidProducts.mk` | 声明唯一产物 `twrp_gaokun3` 与 lunch 名 |
| `twrp_gaokun3.mk` | 产品定义：`PRODUCT_NAME` / `PRODUCT_DEVICE` / `DEVICE_PATH` / 品牌型号 |
| `device-gaokun3.mk` | 产品内容：继承 AOSP 基础件、动态分区、Virtual A/B、recovery 工具集、`TARGET_RECOVERY_DEVICE_DIRS` |
| `BoardConfig.mk` | 板级配置：架构、预编译内核与 dtb、boot 镜像格式、super 尺寸、TWRP/OrangeFox 全部开关 |
| `vendorsetup.sh` | OrangeFox 的构建期环境变量（`FOX_*`），由 `envsetup.sh` 自动 source |
| `twrp.fstab` | TWRP 分区表。TWRP 优先读 `/etc/twrp.fstab`，不存在才退 `/etc/recovery.fstab` |
| `twrp/recovery/root/init.recovery.gaokun3.rc` | 设备专用 init 片段，由 `/init.rc` 的 `import /init.recovery.${ro.hardware}.rc` 引入 |
| `twrp/recovery/root/system/etc/twrp.flags` | 分区在界面上的显示名与可用操作，安装到 ramdisk 的 `/etc/twrp.flags` |

`twrp/` 下的内容通过 `TARGET_RECOVERY_DEVICE_DIRS` 覆盖进 `$(TARGET_RECOVERY_ROOT_OUT)`，这是 TWRP 设备树的通用机制，不需要额外的 make 规则。

## 四、本机硬件与内核带来的取舍

这些是本设备树的实际依据，改任何一个之前请先确认设备侧事实没有变。

### 分区布局（`/dev/block/by-name/` 只有 10 项）

`EFI_system_partition`(p1)、`Microsoft_reserved_partition`(p2)、`Basic_data_partition`(p6)、`misc`(p9)、`metadata`(p10)、`boot_a`(p11)、`boot_b`(p12)、`super`(p13)、`userdata`(p14)，以及一个回环项 `nvme0n1`。

**没有** `recovery`、`cache`、`dtbo`、`vbmeta`、`vendor_boot`、`persist`、`modem`、`bluetooth`、`dsp`、`efs*`、`vendor_dlkm`、`odm`。参考设备（如 `sm84xx-common`、`mondrian`）的 fstab 与 flags 里这些条目全部删除，否则 TWRP 会去找不存在的节点并在分区列表里留下错误项。

### 显示（`1600x2560`，竖屏）

面板原生 `1600x2560@32bpp`，`fb0` 的 `virtual_size` 与 `stride` 分别是 `1600,2560` 与 `6400`。内核 cmdline 里的 `fbcon=rotate:1` 只影响 fbcon 文本控制台，不改变 `fb0` 的几何，所以 `TW_ROTATION := 0`（`OF_LANDSCAPE_MODE` 会强制 270，本机不能用）。

`TW_THEME` 取 `portrait_hdpi`——OrangeFox 的 `gui/theme/` 下只有 `common`、`extra-languages`、`portrait_hdpi` 三个目录，取不到主题会让构建在 `theme selection failed` 处直接退出。

`TW_MAX_BRIGHTNESS := 4095` 取自 `/sys/class/backlight/ae96000.dsi.0/max_brightness`。注意**不要**定义 `TW_NO_SCREEN_BLANK`：`minuitwrp/graphics_fbdev.cpp` 的亮度分支用 `snprintf(buf, 4, "%03d", TW_MAX_BRIGHTNESS/2)` 只写 3 字节，`4095/2 = 2047` 会被截成 `"204"`。不定义它则走 `FBIOBLANK`，亮度仍可由 `data.cpp` 的滑杆（`std::stringstream`，无 3 字节限制）设置。

### framebuffer 节点路径

`minuitwrp` 硬编码 `open("/dev/graphics/fb0")`。本机 `fb` 设备的 sysfs name 是 `graphics/fb0`，ramdisk 里的 `system/etc/ueventd.rc` 带 `subsystem graphics` + `dirname /dev/graphics` 规则，ueventd 会自动建出 `/dev/graphics/fb0`，`init.recovery.gaokun3.rc` 里**不需要**手工 `mknod` 或 `symlink`。

### `/dev/block/bootdevice`

TWRP 大量硬编码 `/dev/block/bootdevice/by-name/...`，而 UEFI 启动没有 bootloader 传 `ro.boot.bootdevice`（实测 `getprop` 为空），无法照抄高通设备的 `${ro.boot.bootdevice}` 插值。`init.recovery.gaokun3.rc` 里写死 PCIe 控制器路径 `soc@0/1c20000.pcie` 建立软链。

### 电池

内核与 ramdisk 都没有 health HAL 服务，`GetBatteryInfo()` 取不到值。`TW_CUSTOM_BATTERY_PATH` 指向 `/sys/class/power_supply/gaokun-ec-battery`——设了这个变量会自动打开 `TW_USE_LEGACY_BATTERY_SERVICES`（见 `refs/fox-recovery/Android.mk`），直接读 sysfs。

### `/data` 与内置存储

`/data` 是**明文 ext4，不加密**，所以 `TW_INCLUDE_CRYPTO`、`TW_INCLUDE_FBE` 都是 `false`，`twrp.fstab` 里也没有 `fileencryption` / `metadata_encryption` / `keydirectory`。内置存储走 `/data/media/0`，由 TWRP 的 datamedia 机制自动处理（不定义 `RECOVERY_SDCARD_ON_DATA`）。

`/cache` 分区不存在。TWRP 的 `TWFunc::get_log_dir()` 在 `/cache` 不可写时会退到 `/data`，不会崩。

### MTP

MTP的协议在用户态走FunctionFS，与内核的`CONFIG_USB_CONFIGFS_F_MTP`无关。这里关掉它的原因是recovery的`init.rc`只建了`ffs.adb`与`ffs.fastboot`，没有`ffs.mtp`的functions与`mtp,adb`触发器，切到MTP只会报错。要开得先在设备树的rc里补齐那两段，`TW_EXCLUDE_MTP := true`才可以去掉。

### Virtual A/B

`AB_OTA_UPDATER := true`，`system` / `system_ext` / `product` / `vendor` 都在 `super` 里。`twrp.fstab` 里这四条必须带 `logical`（→ `Is_Super = true`，走 `Prepare_Super_Volume` 建 dm 节点），只写 `slotselect` 不够。

当前14.1配置的`vendorsetup.sh`只启用Bash、sed和tar工具，Virtual A/B产品配置由`device-gaokun3.mk`继承。

`BoardConfig.mk` 里**不要**设 `OF_AB_DEVICE_WITH_RECOVERY_PARTITION`。`refs/fox-recovery/orangefox.mk` 在 `AB_OTA_UPDATER=true` 时已自动置 `FOX_AB_DEVICE := 1`；再设前者会额外定义 `-DOF_AB_DEVICE_WITH_RECOVERY_PARTITION`，让 `data.cpp`、`partitionmanager.cpp`、`twrp-functions.cpp`、`twrpRepacker.cpp` 都去找本机不存在的 `/recovery` 分区。参考设备 `mondrian` 设了这一项，不要照抄。

### selinux

`BOARD_KERNEL_CMDLINE` 与 Android 树基本逐字一致，唯独 `androidboot.selinux` 取 `permissive`。recovery 用的是另一套 sepolicy，本机从未在 recovery 域里跑过任何东西，先 permissive 保证能起来；等真机验证通过、策略理顺之后再收紧成 `enforcing`。

### 已废弃的变量

`fox_14.1` 与 `fox_16.0` 都把一批旧名字改成了硬错误（`$(error ... is obsolete)`），照抄老设备树会直接构建失败。本设备树已避开：`FOX_USE_NANO_EDITOR`（nano 现在默认从源码构建，要排除用 `FOX_EXCLUDE_NANO_EDITOR=1`）、`FOX_USE_DMCTL`（改成 `OF_USE_DMCTL`）、`OF_VIRTUAL_AB_DEVICE`（改成 `FOX_VIRTUAL_AB_DEVICE`）、`OF_AB_DEVICE`、`OF_VANILLA_BUILD`、`TW_INCLUDE_INJECTTWRP` 等。

## 五、验证

完整构建在同步了OrangeFox 14.1源码的Linux环境中验证。先确认`lunch twrp_gaokun3-ap2a-eng`选中了`gaokun3`，再构建并检查ramdisk。设备树还可以做以下检查：

- 语法：`grep -c $'\t' BoardConfig.mk`（AOSP makefile 用空格缩进），`bash -n vendorsetup.sh`
- 分区表里出现的每个块设备都必须在设备上真实存在：
  ```sh
  adb shell ls -l /dev/block/by-name/
  ```
- `twrp.fstab` 与 `twrp/recovery/root/system/etc/twrp.flags` 里同一挂载点的块设备必须一致（flags 文件的条目会覆盖 fstab 的块设备）

真机验证走 ESP：把 `recovery.img` 的 ramdisk 取出铺到 ESP 对应槽目录，写一条 BLS 启动条目，重启选择。相关工具见仓库根目录的 `tools/recovery-diag/`。

## 六、已知限制

- **没有 recovery 分区**，recovery 只能从 ESP 引导，无法用 `fastboot flash recovery`。
- **只出 recovery.img**，不做 OTA、不做整机 Android 构建。
- `twrp.fstab` 里 `/data` 写的是 ext4 明文；若将来设备改成 FBE，需要同步改 fstab 与打开 `TW_INCLUDE_CRYPTO`。
- MTP 不可用：不是内核缺功能（MTP 走用户态 FunctionFS），而是 recovery 的 `init.rc` 没建 `ffs.mtp` 与 `mtp,adb` 触发器。
- 屏幕输出为 8x16 点阵字体（内核未开 `CONFIG_FONTS`，无 CJK 字形），recovery 的 fbcon 文本输出只能是 ASCII；图形界面由 TWRP 自己的 FreeType 渲染，不受此限。
