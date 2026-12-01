#
# AndroidProducts.mk -- gaokun3 的 OrangeFox recovery 产品清单
#

# 只有 twrp_gaokun3 一个产物。lunch 名必须与 PRODUCT_NAME 一致，
# OrangeFox 的 orangefox.mk 靠 `$(filter twrp_%,$(TARGET_PRODUCT))` 认定这是我们。
PRODUCT_MAKEFILES := \
    $(LOCAL_DIR)/twrp_gaokun3.mk

# Android 16的lunch要求product-release-variant三段，release取
# vendor/twrp/vars/aosp_target_release里的值（当前是bp2a）。
COMMON_LUNCH_CHOICES := \
    twrp_gaokun3-bp2a-eng \
    twrp_gaokun3-bp2a-userdebug
