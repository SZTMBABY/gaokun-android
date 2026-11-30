#!/usr/bin/env bash
#
# 把 S0 诊断 ramdisk 铺到 ESP，并生成一个独立的 systemd-boot 条目。
#
#   bash tools/recovery-diag/deploy.sh            # 铺设（**不重启**）
#   bash tools/recovery-diag/deploy.sh --status   # 只看现在铺了什么
#   bash tools/recovery-diag/deploy.sh --remove   # 撤掉条目与 ramdisk
#
# 铺完不会自动重启，也不会改 loader.conf 的 default：本机切启动项靠 EFI 变量
# LoaderEntryOneShot，用 scripts/boot-oneshot.sh 指定下一次启动即可。
#
# ★ 条目从【当前槽的 android 条目】派生，只替换 initrd/title/version/sort-key，
#   linux 与 devicetree 指向同一份内核与 dtb。这是刻意的：诊断壳要回答的问题正是
#   「同一个内核 + 同一套 cmdline，换成我们自己的 ramdisk 还能不能起来」，
#   任何一处不继承都会让结论失去意义。
#
# ★ 诊断壳与系统共用内核，所以它的 ramdisk 必须放在该槽目录里（跟
#   recovery-ramdisk.img 同一个位置），OTA 换内核时才不会两边不一致。
set -uo pipefail

HERE=$(cd "$(dirname "$0")" && pwd)
# 铺哪个镜像默认是 S0 的诊断壳；S0.5 的探针（重打包过的真 recovery ramdisk）用
#   IMG=tools/recovery-diag/build/recovery-probe.img bash tools/recovery-diag/deploy.sh
# 覆盖。两者铺到同一个条目名上，所以必须一次只铺一个，别交错。
IMG=${IMG:-$HERE/build/gk3-diag.img}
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
TMPD=/data/local/tmp/gk3-diag
S() { adb -s "$SER" shell "$@" 2>&1 | tr -d '\r'; }
die() { echo "✗ $*" >&2; exit 1; }
log() { echo "  $*"; }

ACTION=${1:---deploy}

[ "$ACTION" = "--deploy" ] && { [ -f "$IMG" ] || die "没有 $IMG，先跑 bash tools/recovery-diag/build.sh"; }

command -v adb >/dev/null 2>&1 || die "找不到 adb"
S true >/dev/null 2>&1 || die "adb 连不上 $SER（adb devices 看看）"
[ "$(S id -u)" = "0" ] || die "需要 root"

# ---------------------------------------------------------------- 挂 ESP
# 与 device/huawei/gaokun3/bin/gaokun3-ota-postinstall.sh 的 find_esp() 同一判据：
# 先按名字试，挂上后必须能看到 loader/entries/*.conf 才算找到。
esp_up() {
    S "mkdir -p $MNT
       for d in /dev/block/by-name/esp /dev/block/by-name/EFI_system_partition; do
         [ -b \$d ] || continue
         mountpoint -q $MNT || mount -t vfat \$d $MNT 2>/dev/null || continue
         ls $MNT/loader/entries/*.conf >/dev/null 2>&1 && { echo \$d; exit 0; }
         umount $MNT 2>/dev/null
       done
       exit 1"
}
esp_rw() {
    S "mount -o remount,rw $MNT 2>/dev/null || { umount $MNT 2>/dev/null; mount -t vfat -o rw $DEV $MNT; }"
}

DEV=$(esp_up) || die "找不到 ESP：/dev/block/by-name/esp 挂上后没有 loader/entries/*.conf"
log "ESP: $DEV"

# 当前槽：cmdline 里的 androidboot.slot_suffix，缺省按 _a
SUF=$(S "tr ' ' '\n' < /proc/cmdline | sed -n 's/^androidboot.slot_suffix=_//p'" | tr -d ' ')
case "$SUF" in
a|b) : ;;
*)   SUF=a; log "cmdline 没有 slot_suffix，按 _a 处理" ;;
esac
log "当前槽: _$SUF"

# machine-id 从该槽的 android 条目反推（不 ls | head -1：与另一个 systemd-boot
# 系统共用 ESP 时会取到别人的目录，gaokun3-ota-postinstall.sh 的 OTA-9 就栽在这）
# 直接按 gaokun3-ota-postinstall.sh 的 is_direct_entry() 收窄：只认 <32 位小写十六进制>-android-<槽>.conf。
# 不过滤的话 gk3boot-android-a.conf（gk3boot 自己的加载器条目，machine-id 位置是 "gk3boot"）也会命中。
ID=$(S "ls $MNT/loader/entries/ | sed -n 's/^\([0-9a-f]\{32\}\)-android-$SUF\.conf\$/\1/p'")
N=$(printf '%s' "$ID" | grep -c . || true)
[ "$N" = "1" ] || die "loader/entries 里匹配 *-android-$SUF.conf 的条目有 $N 个（应当恰好 1 个）：$ID"
case "$ID" in
*[!0-9a-f]*|"") die "machine-id 不是 32 位小写十六进制：'$ID'" ;;
esac
[ "${#ID}" -eq 32 ] || die "machine-id 长度不是 32：'$ID'"
log "machine-id: $ID"

ENT=$MNT/loader/entries/$ID-diag-$SUF.conf
RD=$MNT/$ID/android/slot_$SUF/gk3-diag.img

case "$ACTION" in
--status)
    S "ls -l $MNT/loader/entries/ | grep -E 'diag|android' ; echo
       echo '── diag 条目 ──'
       cat $ENT 2>/dev/null || echo '(没有)'
       echo '── diag ramdisk ──'
       ls -l $RD 2>/dev/null || echo '(没有)'"
    S "umount $MNT 2>/dev/null; rmdir $MNT 2>/dev/null"
    exit 0
    ;;
--remove)
    S "rm -f $ENT $RD"
    S "[ -f $ENT ] || [ -f $RD ]" && die "没删干净"
    log "条目与 ramdisk 已删除"
    S "umount $MNT 2>/dev/null; rmdir $MNT 2>/dev/null"
    exit 0
    ;;
--deploy) : ;;
*) die "用法: $0 [--deploy|--status|--remove]" ;;
esac

# ---------------------------------------------------------------- 传产物
esp_rw >/dev/null
AVAIL=$(S "df -Pk $MNT | awk 'NR==2{print \$4}'")
[ "${AVAIL:-0}" -gt 4096 ] || die "ESP 剩余空间只有 ${AVAIL:-0} KiB，不足 4 MiB"
log "ESP 剩余 ${AVAIL} KiB"

adb -s "$SER" push "$IMG" "$TMPD.img" >/dev/null || die "push 失败"
WANT=$(cut -d' ' -f1 "$IMG.sha256" 2>/dev/null || sha256sum "$IMG" | cut -d' ' -f1)
GOT=$(S "sha256sum $TMPD.img | cut -d' ' -f1")
[ "$WANT" = "$GOT" ] || die "传上去的 sha256 不一致：want $WANT got $GOT"
log "sha256 一致: $GOT"

# ---------------------------------------------------------------- 铺 ramdisk
# 先写临时名再改名：中途断电不会留下半个 ramdisk 让启动时读到。
S "cp $TMPD.img $RD.tmp && mv -f $RD.tmp $RD && rm -f $TMPD.img" || die "写 ramdisk 失败"
S "[ -s $RD ]" || die "ramdisk 没写进去"
log "ramdisk: ${RD#$MNT} ($(S "stat -c %s $RD") 字节)"

# ---------------------------------------------------------------- 写条目
# 从该槽 android 条目派生，只换四行（同 gaokun3-ota-postinstall.sh 的理由：
# 这样 cmdline 永远与主条目一致，不会漂）。
S "[ -f $MNT/loader/entries/$ID-android-$SUF.conf ]" || die "源条目不见了"
# 两种画像共用同一个条目名（一次只铺一个），只有 title/version 用不同的字，
# 这样 --status 里一眼能看出 ESP 上当前躺的是诊断壳还是探针。
case "$(basename "$IMG")" in
gk3-diag.img) TITLE="GK3 diag (S0)";               VERS="gaokun3-diag-$SUF" ;;
*)            TITLE="GK3 recovery probe (S0.5)";   VERS="gaokun3-probe-$SUF" ;;
esac
S "sed -e 's|^initrd .*|initrd     /$ID/android/slot_$SUF/gk3-diag.img|' \
       -e 's|^title .*|title      $TITLE — slot _$SUF|' \
       -e 's|^version .*|version    $VERS|' \
       -e 's|^sort-key .*|sort-key   zzdiag$SUF|' \
       $MNT/loader/entries/$ID-android-$SUF.conf > $ENT.tmp && mv -f $ENT.tmp $ENT" \
    || die "写条目失败"
S "grep -q '^initrd .*gk3-diag.img' $ENT" || die "条目里没换上 diag 的 initrd"
S "sync"
S "umount $MNT 2>/dev/null; rmdir $MNT 2>/dev/null"

echo
echo "✓ 已铺设。条目名：$ID-diag-$SUF.conf"
echo
echo "下一步（都不会自动执行，需要你确认现场有人能按电源键）："
echo "  bash scripts/boot-oneshot.sh $ID-diag-$SUF.conf   # 让下一次启动走这一条"
echo "  adb reboot                                        # 重启"
echo
if [ "$(basename "$IMG")" = "gk3-diag.img" ]; then
    echo "起来以后屏幕会逐步打印 [秒] 前缀的行，最后停在 'S0 diag: holding'。"
    echo "日志写在 ESP 的 gk3-diag/boot-NNN.log，取回："
    echo "  bash tools/recovery-diag/collect.sh"
else
    echo "这一条跑的是 v16 探针：它会正常启动 AOSP recovery（recovery 照旧崩溃），不留在屏幕上等拍照。"
    echo "  v14 修的机制：init 第二阶段会挂 tmpfs 盖住 /mnt，而 ESP 原本挂在 /mnt/esp ——"
    echo "  一 exec 真 init，整个 ESP 就从树上消失。现在挂 /gk3esp（根目录下自建，init 不碰）。"
    echo "  v16 修的两处探针自身缺陷："
    echo "    1) 注入的 init.rc 服务写了 class core，但这份 init.rc 只有 class_start default / hal，"
    echo "       没有 class_start core ⇒ 那条通道从来没起过（via-initrc.log 一行都没有是这个原因）。"
    echo "    2) tick 后面紧跟 sync，sync 若卡在 vfat 上就再也打不出第二个 tick —— 现在 sync 每 10 轮一次。"
    echo "★ 屏幕要看这几行（从上到下）："
    echo "  gk3diag: v16 init.rc channel up, pid N                  → 第二条通道真的起来了"
    echo "  gk3diag: [v15] /init wrapper start (pid 1)              → 我们的 /init 起来了"
    echo "  gk3diag: [v15] mount ok at /gk3esp, breadcrumbs ...     → ESP 可写"
    echo "  gk3diag: [v15] core_pattern = |/system/bin/sh /gk3core.sh ..."
    echo "  gk3diag: [v15] core smoke test: OK (N bytes via the helper)"
    echo "  gk3diag: v16 mirror up, pid N, log follows              → 镜像进主循环"
    echo "  gk3diag: tick <秒> loop <n>                             → ★心跳，每 1 秒一行"
    echo "  gk3diag: mark a|b|c|d loop <n>                          → ★逐步打点"
    echo "  gk3diag: [v15] exec /system/bin/init -- recovery now runs"
    echo "★ 判定表（看屏幕上 tick 与 mark 走到哪）："
    echo "  tick 一直涨、mark 停在某个字母  ⇒ 进程活着，卡在 mark 之后的那个调用"
    echo "  tick 与 mark 同时停           ⇒ 进程被信号杀掉（init 第二阶段清进程组）"
    echo "  v16 init.rc channel 有 tick    ⇒ init 那条通道也能写 vfat，ESP 侧没权限问题"
    echo "★ 之后就是正常的 recovery 崩溃循环（SIGSEGV），约 50 秒后设备自行回到 Android。"
    echo "★ 日志与 core 都在 ESP 的 gk3-diag/ 子目录里，取回：bash tools/recovery-diag/collect.sh"
fi
