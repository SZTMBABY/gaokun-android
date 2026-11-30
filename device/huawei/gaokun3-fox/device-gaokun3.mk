#
# device-gaokun3.mk -- gaokun3 的 recovery 产品内容
#

# 这是 recovery-only 的产品配置：只出 recovery.img，不出一套完整 Android。

# AOSP 基础件。core_64_bit_only 是因为本机只有 arm64 一套 ABI 实机可跑。
$(call inherit-product, $(SRC_TARGET_DIR)/product/base.mk)
$(call inherit-product, $(SRC_TARGET_DIR)/product/core_64_bit_only.mk)

# /data 上的模拟存储（TWRP 用 /data/media 当内置存储）。
$(call inherit-product, $(SRC_TARGET_DIR)/product/emulated_storage.mk)

# 动态分区：system/system_ext/product/vendor 都在 super 里。
PRODUCT_USE_DYNAMIC_PARTITIONS := true

# Virtual A/B。device/huawei/gaokun3 走的是 launch.mk（不做压缩快照，因为
# 内核有 CONFIG_DM_SNAPSHOT 但缺 CONFIG_DM_USER），这里保持一致。
$(call inherit-product, $(SRC_TARGET_DIR)/product/virtual_ab_ota/launch.mk)

# Product 层。AB_OTA_UPDATER 在 BoardConfig.mk 里（它是 board 变量）；
# 这里的 AB_OTA_PARTITIONS 只影响 update_engine，recovery-only 构建用不到，
# 但仍然写对，免得将来加 OTA 时漏掉。
AB_OTA_PARTITIONS := boot system system_ext product vendor

# 语言。recovery 只需要 en + zh_CN。
PRODUCT_LOCALES := en_US zh_CN

# 不需要额外列 fsck/mkfs 工具：OrangeFox 的 `prebuilt/Android.mk` 已经把
# e2fsck、e2fsdroid、mke2fs、tune2fs、resize2fs 放进
# RECOVERY_BINARY_SOURCE_FILES，并在 TARGET_USERIMAGES_USE_F2FS=true 时
# 自动带上 make_f2fs、fsck.f2fs、sload_f2fs；fsck.fat 在 TWRP_REQUIRED_MODULES 里。
# 重复登记只会在模块名写错时把构建打挂。

# TWRP 的库与工具。sm84xx 的 device-common.mk 抄了一份等价清单，
# 这里只留本机真的需要的部分（没有 crypto/fastbootd 相关的 HAL）。
TARGET_RECOVERY_DEVICE_MODULES += \
    libion \
    libnetutils \
    libdebuggerd_client

# Soong 命名空间：本目录下有 Android.bp 时才有意义，先留着以便将来加模块。
PRODUCT_SOONG_NAMESPACES += $(DEVICE_PATH)

# recovery 的 device tree 覆盖目录。AOSP 的 build/make 会把这些目录下的
# recovery/root 依次覆盖进 $(TARGET_RECOVERY_ROOT_OUT)，后加的覆盖先加的。
TARGET_RECOVERY_DEVICE_DIRS += $(DEVICE_PATH)/twrp

# OTA 的内核 VINTF 检查对 recovery-only 构建没意义（没有 vendor 侧
# release/config 元数据可取），mondrian 关掉，这里同样关掉。
PRODUCT_OTA_ENFORCE_VINTF_KERNEL_REQUIREMENTS := false

# 指纹：本机没有 AVB，也没有 otacert，别继承 sm84xx 的
# PRODUCT_EXTRA_RECOVERY_KEYS（vendor/twrp/config/common.mk 已经给了 lineage keys）。
