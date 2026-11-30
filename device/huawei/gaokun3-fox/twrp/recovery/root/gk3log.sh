#!/system/bin/busybox sh
#
# gaokun3 的 recovery 现场取证脚本。
#
# 为什么需要它：TWRP 把 /tmp 挂在 tmpfs 上，进程一崩（或被 init 重启）
# 这份日志就随内存消失；屏幕又是纯 ASCII 的 fbcon，重启后什么都拿不到。
# 本脚本由 init.recovery.gaokun3.rc 的 `on fs` 段第一句直接 `start`，
# 比 recovery 服务更早开始写盘。
#
# ★ 时序约束（真机实测）：整机一轮只有 3-4 秒（内核加载 -> logo -> 崩溃 ->
# 再来），而且循环期间不会自行回到 Android，必须人工强制关机。强制关机
# 会丢掉 vfat 页缓存里没落盘的数据，所以本脚本每轮 fsync，并且把
# 「第一件事就是把现场打到屏幕」写死在流程最前面。
#
# ★ 为什么一定要打屏幕（v1-v5 的教训）：
#   v5 已经确认 USB gadget 能枚举成 18D1:D001，说明 init 走完了 on init 的
#   configfs 与 on fs 的 functionfs —— init 没死、on fs 跑过。但硬盘上
#   一个字节都没有。结论只能是：本脚本要么没起来，要么起来了但所有候选
#   设备节点都不存在，于是退回写 /tmp，强制关机即清空。
#   ⇒ 屏幕是唯一能绕开「挂载成功」这个前提的通道，所以服务加了 console
#     关键字，脚本开头就把 /proc/mounts、/dev 现状、/proc/partitions 打出来。
#
# 判据（拍一张屏幕照片即可）：
#   "GK3LOG alive"        脚本起来了，静态 busybox 可用
#   "MOUNTS n"            当时已挂载的文件系统条数
#   "PARTITIONS"          内核认到的块设备（nvme0n1p1 应在其列）
#   "DEVLS ..."           /dev 下真实有什么
#   "BLKLS ..."           /dev/block 下真实有什么（不存在时会写 MISSING）
#   "MNT <dev> OK/FAIL"   每个候选设备的挂载结果
#
# 退路：都挂不上就写 /tmp/gk3-log，并且每轮继续重试 —— 不能一上来就永久
# 退回 /tmp，那样整机一重启证据就没了。

BB=/system/bin/busybox
ESP_MNT=/gk3esp
DATA_MNT=/gk3data

# 候选设备。顺序即优先级：先试 ueventd 按块设备自动建的 by-name，再试
# /dev/block 下的内核名，最后按 sysfs 的设备号自己 mknod。
# 注意 S0 诊断壳当初用的是 /dev/nvme0n1p1（它自己挂了 devtmpfs），而
# Android init 的二进制里 devtmpfs 出现 0 次 —— 它不挂 devtmpfs，/dev 全靠
# ueventd 逐节点 mknod。所以这里不能只认一种形态。
ESP_DEVS="/dev/block/by-name/EFI_system_partition /dev/block/nvme0n1p1 /dev/nvme0n1p1 /sys-mknod:nvme0n1p1"
DATA_DEVS="/dev/block/by-name/userdata /dev/block/nvme0n1p14 /dev/nvme0n1p14 /sys-mknod:nvme0n1p14"

FAST_SYNC_LOOPS=25
TMP_OUT=/tmp/gk3-log
OUT=$TMP_OUT
TARGET=none

uptime_now() {
    # /proc/uptime 第一行第一个字段是秒数，避免依赖 date 的时区处理
    read -r up _ < /proc/uptime
    echo "$up"
}

# 同时打屏幕与 /tmp。屏幕是给用户拍照的，/tmp 是万一能落盘时的副本。
say() {
    echo "$@"
    echo "$@" >> "$TMP_OUT/say.log" 2>/dev/null
}

getprop_() {
    v=$($BB getprop "$1" 2>/dev/null)
    [ -n "$v" ] && { echo "$v"; return 0; }
    /system/bin/getprop "$1" 2>/dev/null
}

is_mounted() {
    # toybox 没有 mountpoint 命令（本机实测），只能自己查 /proc/mounts
    $BB grep -q " $1 " /proc/mounts 2>/dev/null
}

# 解析一个「设备描述」成真实存在可用的设备节点路径。
# 支持 /sys-mknod:<blockname>：按 /sys/class/block/<name>/dev 的主次设备号
# 在 /dev 下补一个节点。ueventd 若没跑到该设备，这条是最后的保险。
resolve_dev() {
    case "$1" in
        /sys-mknod:*)
            bn=${1#/sys-mknod:}
            [ -e "/sys/class/block/$bn/dev" ] || return 1
            read -r dnr < "/sys/class/block/$bn/dev" || return 1
            major=${dnr%%:*}
            minor=${dnr##*:}
            node=/dev/gk3-$bn
            [ -e "$node" ] || $BB mknod "$node" b "$major" "$minor" 2>/dev/null
            [ -e "$node" ] && { echo "$node"; return 0; }
            return 1
            ;;
        *)
            [ -e "$1" ] && { echo "$1"; return 0; }
            return 1
            ;;
    esac
}

# 通用挂载：$1 = 候选列表，$2 = fstype，$3 = 挂载点，$4 = 目标名
try_mount() {
    if is_mounted "$3"; then
        OUT=$3/gk3-log
        TARGET=$4
        say "MNT $3 ALREADY $4"
        return 0
    fi
    $BB mkdir -p "$3" 2>/dev/null
    for spec in $1; do
        dev=$(resolve_dev "$spec") || { say "MNT $spec NODE-MISSING"; continue; }
        if $BB mount -t "$2" -o rw "$dev" "$3" 2>/dev/null; then
            OUT=$3/gk3-log
            TARGET=$4
            say "MNT $dev OK $4"
            return 0
        fi
        say "MNT $dev FAIL $4"
    done
    return 1
}

try_targets() {
    [ "$TARGET" = "esp" ] && is_mounted "$ESP_MNT" && return 0
    [ "$TARGET" = "data" ] && is_mounted "$DATA_MNT" && return 0
    try_mount "$ESP_DEVS" vfat "$ESP_MNT" esp && return 0
    try_mount "$DATA_DEVS" ext4 "$DATA_MNT" data && return 0
    return 1
}

dump_dmesg() {
    # 内核环形缓冲是唯一能说明「为什么重启」的证据，每轮覆盖写。
    $BB dmesg 2>/dev/null | $BB tail -n 4000 > "$1/dmesg.tmp" 2>/dev/null \
        && $BB mv -f "$1/dmesg.tmp" "$1/dmesg.log"
}

$BB mkdir -p "$TMP_OUT" 2>/dev/null

# ================= 第一优先级：把现场打到屏幕 =================
# 这一段必须最先执行，而且绝不能因为某个命令失败就中断（整机可能 3-4 秒
# 后就没了）。所有 ls 结果压成一行，避免占满屏幕。
say "==== GK3LOG alive uptime=$(uptime_now) ===="
say "MOUNTS $($BB grep -c . /proc/mounts 2>/dev/null)"
say "DEVLS $($BB ls /dev 2>/dev/null | $BB tr '\n' ' ')"
say "BLKLS $($BB ls /dev/block 2>/dev/null | $BB tr '\n' ' ' || echo MISSING)"
say "BYNAME $($BB ls /dev/block/by-name 2>/dev/null | $BB tr '\n' ' ' || echo MISSING)"
say "PARTITIONS $($BB grep nvme /proc/partitions 2>/dev/null | $BB tr -s ' ' | $BB tr '\n' '|')"
say "UDC $($BB cat /sys/class/udc 2>/dev/null || echo NONE)"
say "HW $(getprop_ ro.hardware) SLOT $(getprop_ ro.boot.slot_suffix)"

try_targets
$BB mkdir -p "$OUT" 2>/dev/null
say "TARGET $TARGET OUT $OUT"

# 记录「这次启动了」到持久介质（若能落上）。整机可能 3-4 秒后就没了。
{
    echo "boot at uptime=$(uptime_now) out=$OUT target=$TARGET"
    echo "  cmdline=$($BB cat /proc/cmdline 2>/dev/null)"
    echo "  mounts=$($BB grep -c . /proc/mounts 2>/dev/null)"
} >> "$OUT/boot.log" 2>&1
dump_dmesg "$OUT"
$BB sync

n=0
while :; do
    n=$((n + 1))

    if [ "$TARGET" = "none" ]; then
        if try_targets; then
            $BB mkdir -p "$OUT" 2>/dev/null
            for f in boot.log dmesg.log tick.log say.log recovery.log recovery.log.1; do
                [ -f "$TMP_OUT/$f" ] && $BB cp -f "$TMP_OUT/$f" "$OUT/$f" 2>/dev/null
            done
            echo "  mounted at uptime=$(uptime_now) target=$TARGET" >> "$OUT/boot.log"
            $BB sync
        fi
    fi

    echo "$(uptime_now) loop $n target=$TARGET" >> "$OUT/tick.log"
    dump_dmesg "$OUT"

    # TWRP 的日志分两份：当前与上一份（recovery 每次启动会轮转）
    if [ -f /tmp/recovery.log ]; then
        $BB cp -f /tmp/recovery.log "$OUT/recovery.tmp" 2>/dev/null \
            && $BB mv -f "$OUT/recovery.tmp" "$OUT/recovery.log"
    fi
    if [ -f /tmp/recovery.log.1 ]; then
        $BB cp -f /tmp/recovery.log.1 "$OUT/recovery1.tmp" 2>/dev/null \
            && $BB mv -f "$OUT/recovery1.tmp" "$OUT/recovery.log.1"
    fi

    # 前 FAST_SYNC_LOOPS 轮逐轮落盘：窗口只有 3-4 秒，用户还得强制关机，
    # 页缓存里的东西等于没有。之后放宽到每 25 轮（说明机器撑过去了）。
    if [ "$n" -le "$FAST_SYNC_LOOPS" ] || [ $((n % 25)) -eq 0 ]; then
        $BB sync
    fi

    $BB sleep 1
done
