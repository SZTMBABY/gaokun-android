#!/system/bin/busybox sh
# gk3diag S0.5 v16 -- second, independent heartbeat channel, started by init.rc
# as an ordinary service instead of by the /init wrapper.
#
# WHY A SECOND CHANNEL AT ALL
# v12's wrapper-started mirror wrote four metadata lines to the vfat and then
# produced zero heartbeats. Two very different things look identical from the
# outside: the process was killed, or it kept running but its writes were
# refused. The wrapper-started mirror answers that with the console and tmpfs
# channels. This script answers it along a completely different axis: it is
# forked by init (not by the wrapper), it lives in init's own service table, and
# it writes with a plain `>>` -- no /dev/kmsg, no configfs, no liblog. If the
# vfat is writable at all from a post-exec process, this file appears.
#
# WHY THIS SHOULD WORK WHEN THE v10 init.rc ATTEMPT DID NOT
# v10 also added a service to init.rc, and nothing showed up. But that service
# carried its diagnostics in `say()`, which only ever wrote to /dev/kmsg -- and
# /dev/kmsg does not exist in this initramfs. The service may well have run the
# whole time; there was simply no channel that reached the ESP. Here the very
# first statement is an append to a file that the wrapper has already mounted.
#
# WHAT CHANGED IN v16
# v13/v14/v15 declared this service with `class core`, but this init.rc only ever
# runs `class_start default` and `class_start hal` -- there is no `class_start
# core`. So the service was never started, which is why via-initrc.log never
# appeared. It is now `class default` with an explicit `seclabel u:r:init:s0`.
#
# $1 = directory (already mounted), $2 = busybox.

DIR=${1:-/gk3esp/gk3-diag}
BB=${2:-/system/bin/busybox}
LOG=$DIR/via-initrc.log
CON=/dev/console

uptime_now() {
    cut -d' ' -f1 /proc/uptime 2>/dev/null
}

# Announce the fork itself: if this never lands, the service never started, and
# that is a different answer from "it started and stopped at loop N".
echo "gk3diag: v16 init.rc channel up, pid $$" >>"$CON" 2>/dev/null
echo "=== gk3diag v16 init.rc channel: pid=$$ ppid=$PPID uid=$(id -u 2>/dev/null) uptime=$(uptime_now) ===" >>"$LOG" 2>&1
$BB sync 2>/dev/null

n=0
while :; do
    n=$((n + 1))
    echo "=== gk3diag v16 initrc tick $(uptime_now) loop $n ===" >>"$LOG" 2>/dev/null \
        || echo "gk3diag: initrc tick loop $n: vfat write FAILED" >>"$CON" 2>/dev/null
    # Cheaper than the wrapper's loop: init.rc's channel only has to prove the
    # file is still writable, so every 10th line is synced.
    [ $((n % 10)) -eq 0 ] && $BB sync 2>/dev/null
    $BB sleep 2 2>/dev/null || sleep 2
done
