#!/usr/bin/env bash
#
# 从 ESP 上取回 S0 诊断壳写下的日志。
#
#   bash tools/recovery-diag/collect.sh              # 落到 build/logs/
#   bash tools/recovery-diag/collect.sh <目录>       # 落到指定目录
#
# ★ 诊断壳每次启动都会把日志写到 ESP 的 gk3-diag/boot-NNN.log（NNN 每次加一），
#   所以这台机器上「第几次跑诊断壳」看文件名就知道，不需要另记编号。
#
# ★ 取回前先确认设备已经在 Android 里（诊断壳自己不带 adb：它只是把日志写盘，
#   读完日志要重新开机才会回到系统）。
set -uo pipefail

DEST=${1:-$(cd "$(dirname "$0")" && pwd)/build/logs}
# 序列号会漂（换机器/重装未必同名），没显式给就按 product 名找。
# 不能默认成字面量 gaokun3：那是 product 名不是序列号，`adb -s gaokun3` 会 device not found。
if [ -z "${SER:-}" ]; then
    for _c in $(adb devices | tr -d '\r' | awk 'NR>1 && $2=="device"{print $1}'); do
        if [ "$(adb -s "$_c" shell getprop ro.product.device 2>/dev/null | tr -d '\r')" = gaokun3 ]; then
            SER=$_c
            break
        fi
    done
fi
[ -n "${SER:-}" ] || { echo "✗ adb devices 里找不到 gaokun3" >&2; exit 1; }
MNT=/mnt/gk3-diag
S() { adb -s "$SER" shell "$@" 2>&1 | tr -d '\r'; }
die() { echo "✗ $*" >&2; exit 1; }

command -v adb >/dev/null 2>&1 || die "找不到 adb"
S true >/dev/null 2>&1 || die "adb 连不上 $SER"
[ "$(S id -u)" = "0" ] || die "需要 root"

DEV=$(S "mkdir -p $MNT
        for d in /dev/block/by-name/esp /dev/block/by-name/EFI_system_partition; do
          [ -b \$d ] || continue
          mountpoint -q $MNT || mount -t vfat \$d $MNT 2>/dev/null || continue
          ls $MNT/loader/entries/*.conf >/dev/null 2>&1 && { echo \$d; exit 0; }
          umount $MNT 2>/dev/null
        done
        exit 1") || die "找不到 ESP"

LIST=$(S "ls $MNT/gk3-diag/ 2>/dev/null")
[ -n "$LIST" ] || {
    S "umount $MNT 2>/dev/null; rmdir $MNT 2>/dev/null"
    die "ESP 上没有 gk3-diag/ 目录 —— 那一次启动什么都还没来得及写盘
（S0 诊断壳是在第 5 步才切到 ESP 的；S0.5 探针是等 by-name 软链与 NVMe 就位后才挂 ESP 的。
 这种情况屏幕上应该有输出，但盘上不会留东西 —— 请记下屏幕停在哪一行/哪一步）"
}

mkdir -p "$DEST"
echo "  ESP: $DEV"
echo "  取回 $MNT/gk3-diag/ → $DEST/"

for f in $LIST; do
    case "$f" in
    boot-*.log|recovery-*.log|wrap.log|boots|core.*)
        adb -s "$SER" pull "$MNT/gk3-diag/$f" "$DEST/$f" >/dev/null || die "拉 $f 失败"
        ;;
    *)  echo "  跳过 $f" ;;
    esac
done

S "sync; umount $MNT 2>/dev/null; rmdir $MNT 2>/dev/null"

echo
COUNT=$(ls "$DEST"/boot-*.log 2>/dev/null | wc -l | tr -d ' ')
echo "✓ 已取回 $COUNT 份日志到 $DEST/"
CORES=$(ls "$DEST"/core.* 2>/dev/null | wc -l | tr -d ' ')
[ "$CORES" != "0" ] && echo "✓ 另有 $CORES 个 core 文件（recovery 段错误的现场）"
LAST=$(ls "$DEST"/boot-*.log 2>/dev/null | sort | tail -1)
[ -n "$LAST" ] && {
    echo
    echo "最新一份（$LAST）的屏幕输出部分："
    echo "────────────────────────────────────────"
    sed -n '/^\[/p' "$LAST" | tail -40
    echo "────────────────────────────────────────"
    echo "完整日志（含 dmesg 与 /proc 全量）在文件里。"
}
exit 0
