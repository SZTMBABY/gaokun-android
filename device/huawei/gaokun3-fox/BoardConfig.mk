#
# BoardConfig for Huawei MateBook E Go (sc8280xp / gaokun3) -- OrangeFox recovery
#

# recovery-only 设备树。所有硬件事实与内核侧的值都对齐
# `device/huawei/gaokun3/BoardConfig.mk`（同一台机器、同一个预置内核），
# 差异只在「这次只要 recovery 镜像」这一点上。
#
# ⚠️ 本树不设 COMMON_SOC：本机没有 `<soc>-common` 对应物。公共内容就写在
#    本文件与 `device-gaokun3.mk` 里。

# ---------------------------------------------------------------------------
# 架构
# ---------------------------------------------------------------------------
TARGET_ARCH := arm64
TARGET_ARCH_VARIANT := armv8-2a
TARGET_CPU_VARIANT := generic
TARGET_CPU_ABI := arm64-v8a

# 第二架构只是为了满足构建系统的检查；ramdisk 里全是 64 位二进制。
TARGET_2ND_ARCH := arm
TARGET_2ND_ARCH_VARIANT := armv8-2a
TARGET_2ND_CPU_VARIANT := generic
TARGET_2ND_CPU_ABI := armeabi-v7a
TARGET_2ND_CPU_ABI2 := armeabi

TARGET_BOARD_PLATFORM := sc8280xp
TARGET_BOOTLOADER_BOARD_NAME := gaokun3

# 本机启动链是 UEFI + systemd-boot，没有 Android bootloader，也没有分区表
# 之外的分区别名（`/dev/block/by-name/` 只有 10 项）。
TARGET_NO_BOOTLOADER := true
TARGET_NO_RECOVERY := false

TARGET_OTA_ASSERT_DEVICE := gaokun3

# ---------------------------------------------------------------------------
# 内核与 boot 镜像
# ---------------------------------------------------------------------------
TARGET_NO_KERNEL := false

# 必须显式置空。`refs/fox-vendor-twrp/config/BoardConfigKernel.mk` 里是
# `TARGET_KERNEL_SOURCE ?= $(TARGET_AUTO_KDIR)`，而 TARGET_AUTO_KDIR 由
# `sed 's/^device/kernel/g'` 从 TARGET_DEVICE_DIR 推导、永远非空 ⇒ 不置空就会
# 走「编译内核」分支去找一个不存在的 `kernel/huawei/gaokun3-fox`。
# 本机内核在树外编（主线 + gaokun3 补丁栈），只提供 vmlinuz.efi 预置件。
TARGET_KERNEL_SOURCE :=

TARGET_PREBUILT_KERNEL := device/huawei/gaokun3/prebuilt-boot/vmlinuz.efi
BOARD_USES_GENERIC_KERNEL_IMAGE := false

# header v2：kernel + ramdisk + dtb 全在同一个 boot/recovery 分区里。
# v3 及以上会拆出 vendor_boot，对本机是纯多余复杂度。
BOARD_BOOT_HEADER_VERSION := 2
BOARD_MKBOOTIMG_ARGS += --header_version $(BOARD_BOOT_HEADER_VERSION)

# ⚠️ 变量名是 BOARD_INCLUDE_DTB_IN_BOOTIMG（BOOTIMG 连写）。写错不会静默
#    忽略，而是在 lunch 阶段报
#    `BOARD_PREBUILT_DTBIMAGE_DIR with BOARD_INCLUDE_DTB_IN_BOOTIMG != true
#     is not supported`，表象很像设备树没被拉全。
BOARD_INCLUDE_DTB_IN_BOOTIMG := true
BOARD_PREBUILT_DTBIMAGE_DIR := device/huawei/gaokun3/prebuilt-boot/dtb

BOARD_BOOTIMAGE_PARTITION_SIZE := 67108864
BOARD_RECOVERYIMAGE_PARTITION_SIZE := 67108864
# 本机没有独立 recovery 分区：recovery 镜像只是构建产物，最终把它解出来的
# ramdisk 铺到 ESP 的槽目录里（见 `device/huawei/gaokun3/AndroidBoard.mk`）。
BOARD_USES_FULL_RECOVERY_IMAGE := false

# ⚠️ 绝对不要加 earlycon=efifb，会挂死本机启动。
# ⚠️ 不要加 panic=，也不要去掉 efi_pstore.pstore_disable=1：efi_pstore 会把
#    每次 oops 写进 UEFI 变量，两天就能撑满 NVRAM 让固件建不出新的 Boot####。
BOARD_KERNEL_CMDLINE := \
    androidboot.flash.locked=0 androidboot.verifiedbootstate=orange \
    iommu.passthrough=0 iommu.strict=0 \
    androidboot.hardware=gaokun3 \
    androidboot.boot_devices=soc@0/1c20000.pcie \
    androidboot.selinux=permissive androidboot.veritymode=disabled \
    firmware_class.path=/vendor/firmware/ \
    init=/init printk.devkmsg=on deferred_probe_timeout=10 \
    fw_devlink.sync_state=timeout \
    console=tty0 \
    clk_ignore_unused pd_ignore_unused arm64.nopauth efi=noruntime \
    efi_pstore.pstore_disable=1 \
    fbcon=rotate:1 usbhid.quirks=0x12d1:0x10b8:0x21000000 \
    himax_hx83121a_spi.disable_pressure=0 \
    snd_usb_audio.index=-2,-2,-2,-2

# 上面这一串只进 recovery.img 的 cmdline 字段，本机启动时用不到：设备只消费
# 镜像里的 ramdisk 段，内核与命令行由往 ESP 写 BLS 条目的那一方决定（安装器与
# postinstall 用的是 Android 侧的命令行）。保留它是因为 mkbootimg 要求这个字段，
# 方便单独分析产物；真要改实际生效的命令行，去改写条目的地方，改这里没有效果。

# ---------------------------------------------------------------------------
# 分区与文件系统
# ---------------------------------------------------------------------------
BOARD_SUPER_PARTITION_SIZE := 12884901888
BOARD_SUPER_PARTITION_GROUPS := gaokun3_dynamic_partitions
BOARD_GAOKUN3_DYNAMIC_PARTITIONS_PARTITION_LIST := system system_ext product vendor
BOARD_GAOKUN3_DYNAMIC_PARTITIONS_SIZE := 12683575296

# 少了它 init 在 switch_root 时会因
# `Unable to move mount at '/metadata' to '/system/metadata'` 复位。
BOARD_USES_METADATA_PARTITION := true

TARGET_USERIMAGES_USE_EXT4 := true
TARGET_USERIMAGES_USE_F2FS := true

# TeamWin 12.1要求独立的product和system_ext声明镜像文件系统类型。
# 两个逻辑分区均与Android设备树一致，使用ext4。
BOARD_PRODUCTIMAGE_FILE_SYSTEM_TYPE := ext4
BOARD_SYSTEM_EXTIMAGE_FILE_SYSTEM_TYPE := ext4
TARGET_COPY_OUT_VENDOR := vendor
TARGET_COPY_OUT_SYSTEM_EXT := system_ext
TARGET_COPY_OUT_PRODUCT := product

BOARD_FLASH_BLOCK_SIZE := 262144

# 本机是 Virtual A/B（`launch.mk` 在 device-gaokun3.mk 里继承）。
# ⚠️ 不要设 OF_AB_DEVICE_WITH_RECOVERY_PARTITION：`orangefox.mk` 里
#    `ifeq ($(AB_OTA_UPDATER),true) → FOX_AB_DEVICE := 1` 已自动成立，再设会
#    额外定义 -DOF_AB_DEVICE_WITH_RECOVERY_PARTITION，让 data.cpp、
#    partitionmanager.cpp、twrp-functions.cpp、twrpRepacker.cpp 去找本机
#    根本不存在的 /recovery 分区。
AB_OTA_UPDATER := true
AB_OTA_PARTITIONS += boot system system_ext product vendor

# 关掉「刷完包自动重刷当前 OrangeFox」。本机 AB_OTA_UPDATER 为真又没有 recovery
# 分区，OrangeFox 会把自己当成「recovery 在 boot 里」的 A/B 设备：装完一个带
# payload.bin 的包之后，默认动作是把当前 OrangeFox 重打包写进两个槽，结果
# gk3boot 之后两槽都进 recovery，系统再也起不来。
# 它只改默认值：跑过旧版本的机器若已在设置文件里存了 tw_auto_reflashtwrp=1，
# 仍要手工清掉那个设置。
OF_NO_REFLASH_CURRENT_ORANGEFOX := 1

# 本机没有 AVB（cmdline 是 androidboot.veritymode=disabled，也没有
# BOARD_AVB_* 系列变量）⇒ 不要设 BOARD_AVB_ENABLE，也不要抄 sm84xx 的
# BOARD_AVB_RECOVERY_*。

# ---------------------------------------------------------------------------
# recovery 布局
# ---------------------------------------------------------------------------
# 让构建系统把本目录的 twrp.fstab 装成 /system/etc/twrp.fstab。
# TWRP 的读取顺序是 /etc/twrp.fstab 优先、找不到才退 /etc/recovery.fstab
# （`refs/fox-recovery/twrp.cpp:534`），所以文件名必须叫 twrp.fstab。
#
# 用 TARGET_DEVICE_DIR 而不是 DEVICE_PATH：board_config.mk 在 include 本文件
# **之前** 就把 TARGET_DEVICE_DIR 定成了 BoardConfig.mk 所在目录
# （`TARGET_DEVICE_DIR := $(patsubst %/,%,$(dir $(board_config_mk)))`），
# 而 DEVICE_PATH 是产品 makefile 里的变量，board 配置阶段不保证已经求值。
TARGET_RECOVERY_FSTAB := $(TARGET_DEVICE_DIR)/twrp.fstab

# ---------------------------------------------------------------------------
# 显示
# ---------------------------------------------------------------------------
# 本机面板 1600x2560、bpp 32、stride 6400。fbdev 自己会按 red.offset 判格式
# （32bpp + red.offset=24 ⇒ RGBX_8888），这里只是给 DRM/overlay 路径与编译期
# 缺省一个正确的值。
TARGET_RECOVERY_PIXEL_FORMAT := RGBX_8888

# 竖屏。不要用 OF_LANDSCAPE_MODE —— 它会强制 TW_ROTATION=270。
TW_ROTATION := 0

# 屏幕分辨率（实测 1600x2560，自然方向为竖屏）
# 设置这两个变量让 TWRP/OrangeFox 自动选择合适的主题
TARGET_SCREEN_WIDTH := 1600
TARGET_SCREEN_HEIGHT := 2560

# 主题只有 portrait_hdpi 存在（`refs/fox-recovery/gui/theme/` 下只有
# common、extra-languages、portrait_hdpi 三个目录），选错会在构建期
# `theme selection failed` 直接失败。
TW_THEME := portrait_hdpi
TW_FRAMERATE := 60

# OF_SCREEN_H 缺省是 "1920"，本机实际 2560，必须显式给。
OF_SCREEN_H := 2560
OF_STATUS_H := 96
OF_STATUS_INDENT_LEFT := 48
OF_STATUS_INDENT_RIGHT := 48
OF_CLOCK_POS := 1

# 背光：`/sys/class/backlight/ae96000.dsi.0/brightness`，max_brightness=4095。
# TW_MAX_BRIGHTNESS 让 data.cpp 直接用编译期值算百分比，不会去读 max_brightness。
# ⚠️ 不要定义 TW_NO_SCREEN_BLANK：那条路径会 `write(fd, ..., 3)` 只写 3 字节，
#    4095/2=2047 会被截成 "204"。让 fbdev 走 FBIOBLANK 即可。
TW_MAX_BRIGHTNESS := 4095
TW_BRIGHTNESS_PATH := "/sys/class/backlight/ae96000.dsi.0/brightness"
TW_DEFAULT_BRIGHTNESS := 2047

# ---------------------------------------------------------------------------
# 电池
# ---------------------------------------------------------------------------
# 本机没有 health HAL 服务，主电池节点是 `gaokun-ec-battery`（标准名
# `battery` 不存在）。TW_CUSTOM_BATTERY_PATH 非空时 Android.mk 会连带把
# TW_USE_LEGACY_BATTERY_SERVICES 置真，直接读 <path>/capacity 与 <path>/status；
# 这里再显式写一遍，免得将来那处隐式副作用被上游改掉。
# 判据：不接电源、电量不满时看读数会跟着变；若退化成 GetBatteryInfo()，
# 没有 health 服务时会静默返回「100% 且正在充电」。
TW_CUSTOM_BATTERY_PATH := "/sys/class/power_supply/gaokun-ec-battery"
OF_USE_LEGACY_BATTERY_SERVICES := 1

# ---------------------------------------------------------------------------
# 功能裁剪
# ---------------------------------------------------------------------------
# MTP 走 FunctionFS（协议在用户态实现），不是内核的 f_mtp；不开它的原因是
# recovery 的 init.rc 里没建 ffs.mtp 的 functions 与 mtp,adb 触发器，切过去
# 只会报错刷屏。要开得先在设备树的 rc 里补齐那两段。
TW_EXCLUDE_MTP := true

# 本机 /data 是明文 ext4，没有 FBE/FDE，也没有 /persist /recovery /dtbo。
# 这两项要整行删掉而不是写成 false：Android.mk 判断的是变量「非空」，
# 写 false 仍然算非空，会把 vold_prepare_subdirs、keystore2、keystore_auth 等
# 八个模块连带编进 ramdisk。TW_INCLUDE_FBE 也不是 makefile 变量（对应的是
# TW_INCLUDE_CRYPTO_FBE），它只是 TW_INCLUDE_CRYPTO 为真时随附的一个宏。

TW_EXTRA_LANGUAGES := true
TW_INCLUDE_NTFS_3G := true
TW_INCLUDE_RESETPROP := true
TARGET_USES_MKE2FS := true
TARGET_USES_LOGD := true
TWRP_INCLUDE_LOGCAT := true

# /data 上的模拟存储（内置存储 = /data/media/0）。
RECOVERY_SDCARD_ON_DATA :=

# 动态分区用 dmctl 读 dm-linear 表（super 里的 system/system_ext/product/vendor）。
OF_USE_DMCTL := 1

# 一键备份只列本机真有的两个大件（没有 /dtbo）。super 的挂载点是 /super，
# 少了斜杠就匹配不上，界面上只会勾中 /boot，再点掉任一复选框时 super 也一起丢。
OF_QUICK_BACKUP_LIST := /boot;/super;

# ---------------------------------------------------------------------------
# 收尾
# ---------------------------------------------------------------------------
# 本目录的 recovery/root 由 TARGET_RECOVERY_DEVICE_DIRS 覆盖进 ramdisk，
# 不在 BoardConfig 里再加 BOARD_RECOVERY_IMAGE_PREPARE（没有需要改写的上游文件）。
#
# 需要额外拉进 ramdisk 的库登记在 `device-gaokun3.mk`，不在这里再写一遍。
