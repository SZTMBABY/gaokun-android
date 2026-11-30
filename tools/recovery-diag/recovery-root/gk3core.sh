#!/system/bin/busybox sh
#
# core_pattern 的管道助手。内核在进程崩溃时把 core 喂给本脚本的 stdin。
#
# 为什么要挡一道：init 里的 `service recovery` 没有 oneshot，崩溃一次就重启一次。
# 4 MiB 一份 core 在 115 MiB 的 ESP 上几十次就填满了，填满 ESP 会连带影响启动项
# 写入——这是比「拿不到崩溃现场」更糟的结果。
#
# 所以：每次开机只收第一份。第一份进来的进程 touch 一个标记，之后的进程直接退出；
# 内核往已经关闭的管道写会拿到 EPIPE，于是放弃这次 dump，不落盘、不占空间。
#
# 文件名固定不带 %p：即使标记文件因 ESP 被硬拔而没写成功，最坏也只是反复覆盖
# 同一个文件，占用量仍是 4 MiB 上限，不会滚雪球。
#
# $1 = 内核展开后的目标路径。

DST=${1:-/gk3esp/gk3-diag/core.recovery}
FLAG=$(dirname "$DST")/.core_taken

if [ -e "$FLAG" ]; then
    exit 0
fi
mkdir -p "$(dirname "$DST")" 2>/dev/null
: >"$FLAG" 2>/dev/null
exec /system/bin/busybox dd of="$DST" bs=4096 2>/dev/null
