#
# twrp_gaokun3.mk -- gaokun3 的 OrangeFox 产品定义
#

# 本目录在仓库里叫 gaokun3-fox，是为了和已有的 Android 树 device/huawei/gaokun3
# 并存；但 AOSP 的 board_config.mk 用 `find device -maxdepth 4 -path
# '*/<TARGET_DEVICE>/BoardConfig.mk'` 定位 BoardConfig，且 TARGET_DEVICE_DIR
# 不允许在 makefile 里手工指定（只能在命令行给）。所以构建时必须把本目录拷成
# OrangeFox 树里的 device/huawei/gaokun3，见 README.md。

# 产品名。OrangeFox 的三处消费者都要求它以 twrp_ 开头、第二段是设备名：
#   orangefox.mk:60        DEVICE := $(subst twrp_,,$(TARGET_PRODUCT))
#   OrangeFox_vendor.sh:40 FOX_DEVICE=$(cut -d'_' -f2 <<<$TARGET_PRODUCT)
# 于是产物名是 OrangeFox-<build>-gaokun3，default.prop 里的 twrp_gaokun3
# 会被 ox 脚本替换成 fox_gaokun3。
PRODUCT_NAME := twrp_gaokun3
PRODUCT_DEVICE := gaokun3

# 本目录。不能从 PRODUCT_DEVICE 反推（模板 refs/fox-device-mondrian 是
# `DEVICE_PATH := device/$(PRODUCT_BRAND)/$(PRODUCT_DEVICE)`，本机 PRODUCT_DEVICE
# 是 gaokun3，反推会指到隔壁的 Android 树上去）；也不能写死字面量
# device/huawei/gaokun3-fox —— 构建时本目录会被拷成 OrangeFox 树里的
# device/huawei/gaokun3，写死就指到不存在的路径了。
#
# 因此从本文件自己的位置派生。用 lastword 而不是 firstword：MAKEFILE_LIST
# 会在每个 makefile 被读入时追加，执行到本行时**本文件就是表尾**；
# firstword 拿到的是 AOSP 顶层的 main.mk，不是这里。
DEVICE_PATH := $(patsubst %/,%,$(dir $(lastword $(MAKEFILE_LIST))))

# 没有 <soc>-common 那样的公共子树，公共内容直接写在 device-gaokun3.mk 和
# BoardConfig.mk 里，两个路径都指回本目录。
COMMON_PATH := $(DEVICE_PATH)

PRODUCT_RELEASE_NAME := $(PRODUCT_DEVICE)
CUSTOM_VENDOR := twrp
BOARD_VENDOR := Huawei

PRODUCT_BRAND := Huawei
PRODUCT_MODEL := MateBook E Go
PRODUCT_MANUFACTURER := Huawei

# 平台名。只用于 orangefox.mk:791 的 -DPRODUCT_PLATFORM 与 twrp-functions.cpp
# 的版本行打印，取与 TARGET_BOARD_PLATFORM 一致的值。
PRODUCT_PLATFORM := sc8280xp

# OrangeFox 的公共产品配置：PRODUCT_BRAND 缺省值、ro.build.selinux=1、
# persist.sys.disable_rescue=true、PRODUCT_EXTRA_RECOVERY_KEYS 指向 lineage keys。
$(call inherit-product, vendor/$(CUSTOM_VENDOR)/config/common.mk)

# inherit-product 会给 PRODUCT_DEVICE 追加继承标记，路径使用固定文件名。
$(call inherit-product, $(DEVICE_PATH)/device-gaokun3.mk)
