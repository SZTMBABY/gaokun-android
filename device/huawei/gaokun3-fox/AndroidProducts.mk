#
# AndroidProducts.mk -- gaokun3 的 OrangeFox recovery 产品清单
#

# 只有 twrp_gaokun3 一个产物。lunch 名必须与 PRODUCT_NAME 一致，
# OrangeFox 的 orangefox.mk 靠 `$(filter twrp_%,$(TARGET_PRODUCT))` 认定这是我们。
PRODUCT_MAKEFILES := \
    $(LOCAL_DIR)/twrp_gaokun3.mk

# Android 14的lunch同样要求product-release-variant三段。release段决定使用哪份
# build/release配置，设备树没有自己的release配置，用每个版本都有的trunk_staging。
COMMON_LUNCH_CHOICES := \
    twrp_gaokun3-trunk_staging-eng \
    twrp_gaokun3-trunk_staging-userdebug
