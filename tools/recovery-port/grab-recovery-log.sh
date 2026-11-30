#!/usr/bin/env bash
# 轮询 adb，一旦设备进入 OrangeFox recovery 就把它能给的证据全部抓下来。
#
# 判据：recovery 里没有 sys.boot_completed，且带了 ro.twrp.version。
# Android 侧这两条恰好相反，所以不会误抓。
#
# 用法：bash tools/recovery-port/grab-recovery-log.sh [轮数]
#   轮数默认 450（约 15 分钟，每轮 2 秒）。
#   产物落 tools/recovery-port/build/recovery-logs/。

set -u

# adb 从 PATH 里找；找不到再看 ANDROID_SDK_ROOT / ANDROID_HOME（脚本不写死个人路径）。
if ! command -v adb >/dev/null 2>&1; then
    for _sdk in "${ANDROID_SDK_ROOT:-}" "${ANDROID_HOME:-}"; do
        [ -n "$_sdk" ] && [ -x "$_sdk/platform-tools/adb" ] || continue
        PATH="$_sdk/platform-tools:$PATH"; export PATH; break
    done
fi
command -v adb >/dev/null 2>&1 || { echo "✗ 找不到 adb：装 platform-tools，或设 ANDROID_SDK_ROOT" >&2; exit 1; }

# 序列号不写死：没显式给 SER 就按 ro.product.device 认机（`adb -s gaokun3` 会失败，
# 因为那是 product 名不是序列号）。判据与 scripts/boot-oneshot.sh 一致。
if [ -z "${SER:-}" ]; then
    for _c in $(adb devices | tr -d '\r' | awk 'NR>1 && $2=="device"{print $1}'); do
        if [ "$(adb -s "$_c" shell getprop ro.product.device 2>/dev/null | tr -d '\r')" = gaokun3 ]; then
            SER=$_c
            break
        fi
    done
fi
OUT=${OUT:-tools/recovery-port/build/recovery-logs}
ROUNDS=${1:-450}

mkdir -p "$OUT"

grab() {
    local dev=$1 tag=$2
    adb -s "$dev" exec-out 'cat /tmp/recovery.log'  > "$OUT/$tag-recovery.log" 2>/dev/null
    adb -s "$dev" exec-out 'cat /tmp/recovery.log.1' > "$OUT/$tag-recovery.log.1" 2>/dev/null
    adb -s "$dev" exec-out 'cat /cache/recovery/last_log' > "$OUT/$tag-last_log" 2>/dev/null
    adb -s "$dev" exec-out 'dmesg'                    > "$OUT/$tag-dmesg.txt" 2>/dev/null
    adb -s "$dev" exec-out 'getprop'                  > "$OUT/$tag-props.txt" 2>/dev/null
    adb -s "$dev" exec-out 'ps -A'                    > "$OUT/$tag-ps.txt" 2>/dev/null
    adb -s "$dev" exec-out 'ls -l /dev/graphics /dev/dri /dev/block/by-name /dev/block/bootdevice/by-name' \
        > "$OUT/$tag-devnodes.txt" 2>/dev/null
    adb -s "$dev" exec-out 'cat /proc/fb 2>/dev/null; cat /sys/class/graphics/fb0/virtual_size 2>/dev/null; cat /sys/class/graphics/fb0/bits_per_pixel 2>/dev/null' \
        > "$OUT/$tag-fb.txt" 2>/dev/null
    adb -s "$dev" exec-out 'cat /proc/last_kmsg'      > "$OUT/$tag-last_kmsg.txt" 2>/dev/null
}

i=0
while [ "$i" -lt "$ROUNDS" ]; do
    i=$((i + 1))

    # 认出了 gaokun3 就只认它；没认出来（比如 recovery 里 getprop 还没起来）就退化成
    # 「只要有一台 device 就试」，免得空等一整个 ROUNDS。
    if [ -n "${SER:-}" ]; then
        DEV=$(adb devices 2>/dev/null | awk -v s="$SER" '$1 == s && $2 == "device" { print $1; exit }')
    else
        DEV=$(adb devices 2>/dev/null | tr -d '\r' | awk 'NR>1 && $2=="device"{print $1; exit}')
    fi
    if [ -n "$DEV" ]; then
        TWRP=$(adb -s "$DEV" shell 'getprop ro.twrp.version' 2>/dev/null | tr -d '\r\n')
        BOOT=$(adb -s "$DEV" shell 'getprop sys.boot_completed' 2>/dev/null | tr -d '\r\n')
        if [ -n "$TWRP" ] || [ -z "$BOOT" ]; then
            echo "== 第 $i 轮（约 $((i * 2)) 秒）命中 recovery：ro.twrp.version='$TWRP' sys.boot_completed='$BOOT' =="
            grab "$DEV" "run-$(date +%H%M%S)"
            echo "== 已落盘到 $OUT =="
            ls -l "$OUT"
            exit 0
        fi
        if [ "$i" -eq 1 ] || [ $((i % 15)) -eq 0 ]; then
            echo "-- 第 $i 轮：仍是 Android（twrp='' boot_completed='$BOOT'）"
        fi
    fi

    sleep 2
done

echo "== $ROUNDS 轮（约 $((ROUNDS * 2)) 秒）内没有看到 recovery 上线 =="
