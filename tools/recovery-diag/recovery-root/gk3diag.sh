#!/system/bin/busybox sh
# gk3diag S0.5 v16 -- mirror the kernel log onto the ESP using the syslog syscall,
# with per-step marks so that a loop that dies in the middle says WHERE it died.
#
# Started by the /init wrapper (see wrap-init.sh, via setsid) while the ESP is
# mounted, then left running as a child that the wrapper's `exec /system/bin/init`
# does not replace.
#
# WHAT CHANGED IN v16
# v13/v14/v15 all wrote exactly one `tick` and then nothing: no `mark`, no
# `baseline captured`, no second tick. The heartbeat itself was proven to work
# (the file has it), so the loop body after `tick` is where the process stops --
# but with one line per iteration there is no way to tell
#   (a) "tick was written, then sync() blocked forever"      -> process alive, stuck
#   (b) "the process was signalled before the next statement" -> process dead
#   (c) "dump_limits or dmesg hung"                           -> process alive, stuck
# apart. Two changes make that distinguishable:
#   * `tick` no longer calls sync on every pass (every 10th only). sync on vfat is
#     the single most likely thing to block, and it was sitting immediately after
#     the heartbeat -- which would explain a heartbeat that never repeats.
#   * four cheap `mark` lines per loop (a/b/c/d) bracket dump_limits, the dmesg
#     line count, and the dmesg append, so the last mark in the file names the
#     call that never returned.
# Every dmesg call is wrapped in `timeout 5` for the same reason.
#
# WHY NOT /dev/kmsg
# v10 read /dev/kmsg and produced a 41-byte file: this initramfs ships an empty
# /dev, the wrapper's mknod of the kmsg node does not survive init mounting
# devtmpfs over /dev, and a `read` on a missing node just exits. `dmesg` uses the
# syslog(2) syscall and needs no device node -- that is how v10's own wrap.log
# managed to capture the kernel log at all. So the mirror polls dmesg and appends
# whatever is new.
#
# WHY POLL INSTEAD OF FOLLOW
# This busybox has no `dmesg -w`, and a SIGSEGV leaves no kernel message anyway
# (CONFIG_PRINT_FATAL_SIGNALS is off), so 1 Hz plus a sync on crash-looking lines
# is enough: the crash we are chasing prints "Service 'recovery' ... received
# SIGSEGV" from init, which is an ordinary log line.
#
# THREE CHANNELS PER HEARTBEAT
# Each tick goes to the vfat, to tmpfs, and to the screen, because a single
# channel cannot tell "process stopped" from "write refused". Read one file after
# the run and the layer that broke is obvious. Every write has an
# `|| echo ... FAILED >>/dev/console` so a refusal is reported, not swallowed.
#
# $1 = directory to write into, $2 = busybox, $3 = scratch dir (optional).

DIR=${1:-/gk3esp/gk3-diag}
BB=${2:-/system/bin/busybox}
SCRATCH=${3:-}
LOG=$DIR/recovery-001.log
TICKCON=/dev/console
TICKS=${SCRATCH:-/tmp}/tick.log
# One line count lives here; the delta against it is what gets appended to $LOG,
# so the file grows by exactly the new lines and not by the whole buffer every
# second. Empty SCRATCH means keep the copy under /tmp.
PREV=${SCRATCH:-/tmp}/gk3diag-prev.txt

uptime_now() {
    cut -d' ' -f1 /proc/uptime 2>/dev/null
}

# Same shell redirection with a bounded wait: a blocking dmesg would otherwise
# consume the whole experiment.
dmesg_t() {
    $BB timeout 5 $BB dmesg 2>/dev/null
}

# One heartbeat, three destinations. Nothing here may abort the loop: a refused
# write on one channel must not stop the other two, because the whole point is to
# find out which channel is refused.
#
# sync is deliberately NOT here. On v16 it runs every tenth pass through
# `sync_periodic`, so "the loop stopped right after a heartbeat" can no longer be
# explained by sync blocking on the vfat.
tick() {
    _m="=== gk3diag v16: tick $(uptime_now) loop $1 ==="
    echo "$_m" >>"$LOG" 2>/dev/null || echo "gk3diag: tick loop $1: vfat write FAILED" >>"$TICKCON" 2>/dev/null
    echo "$_m" >>"$TICKS" 2>/dev/null || echo "gk3diag: tick loop $1: tmpfs write FAILED" >>"$TICKCON" 2>/dev/null
    echo "gk3diag: tick $(uptime_now) loop $1" >>"$TICKCON" 2>/dev/null
}

sync_periodic() {
    [ $(( $1 % 10 )) -eq 0 ] || return 0
    $BB sync 2>/dev/null
}

# A mark names the statement that is ABOUT to run. The last mark in the file is
# therefore the step that did not complete, which is the whole point of v16.
mark() {
    echo "=== gk3diag v16: mark $1 (loop $2, $(uptime_now)) ===" >>"$LOG" 2>/dev/null
    echo "gk3diag: mark $1 loop $2" >>"$TICKCON" 2>/dev/null
}

# First thing on disk: prove pid and session, and that appending to $LOG works at
# all. If even this line is missing from the file, the process never started (or
# could not write), which is a completely different diagnosis from a heartbeat
# that stops at loop 7.
{
    echo "=== gk3diag v16: polling dmesg, appending the delta ==="
    echo "pid=$$ ppid=$PPID sid=$($BB ps -o sid,pid 2>/dev/null | $BB tail -n +2 | $BB head -n1)"
    echo "log=$LOG scratch=${SCRATCH:-none} ticks=$TICKS"
    echo "uptime=$(uptime_now)"
} >>"$LOG" 2>&1
echo "gk3diag: v16 mirror up, pid $$, log follows" >>"$TICKCON" 2>/dev/null
$BB sync 2>/dev/null

# vfat loses anything not synced, and the event under investigation IS a crash --
# so sync on every line that looks like the tail of one, otherwise every 25 lines.
cnt=0
first=1
loop=0
limits_done=0

# The service is spawned once per recovery run, so the pid changes on every
# restart; re-read it on every pass that has not succeeded yet.
dump_limits() {
    _pid=
    for _p in /proc/[0-9]*; do
        _c=$(cat "$_p/comm" 2>/dev/null)
        [ "$_c" = recovery ] && _pid=${_p#/proc/} && break
    done
    if [ -z "$_pid" ]; then
        return 1
    fi
    {
        echo "=== gk3diag v16: recovery pid $_pid ==="
        echo "--- /proc/$_pid/limits ---"
        cat "/proc/$_pid/limits" 2>&1
        echo "--- /proc/$_pid/status ---"
        cat "/proc/$_pid/status" 2>&1
        echo "--- /proc/$_pid/cmdline ---"
        tr '\0' ' ' <"/proc/$_pid/cmdline" 2>/dev/null
        echo
    } >>"$LOG" 2>&1
    echo "gk3diag: captured limits of recovery pid $_pid" >>"$TICKCON" 2>/dev/null
    $BB sync 2>/dev/null
    limits_done=1
    return 0
}

while :; do
    loop=$((loop + 1))

    # Heartbeat BEFORE any work: this is the marker that tells a later reader how
    # far the loop got before the process disappeared.
    tick "$loop"
    sync_periodic "$loop"

    # Cheap, and only until it succeeds: who is the recovery process and what core
    # limit did it actually inherit.
    if [ "$limits_done" = 0 ]; then
        mark a "$loop"
        dump_limits
        mark b "$loop"
    fi

    mark c "$loop"
    cur=$(dmesg_t | $BB wc -l)
    case $cur in ''|*[!0-9]*) cur=0 ;; esac
    mark d "$loop"

    if [ "$first" = 1 ]; then
        # First pass: the whole buffer is new.
        mark e "$loop"
        dmesg_t >>"$LOG" 2>&1
        echo "=== gk3diag v16: baseline captured ($cur lines) ===" >>"$LOG" 2>&1
        $BB sync 2>/dev/null
        # The baseline copy is only needed for the delta bookkeeping; keep it small
        # and cheap by storing just the line count.
        echo "$cur" >"$PREV" 2>/dev/null
        prev=$cur
        first=0
        mark f "$loop"
    elif [ "$cur" -gt "$prev" ]; then
        # The ring buffer does not scroll here (it never fills between polls), so
        # "the last N lines" is precisely the delta when N = cur - prev.
        mark g "$loop"
        n=$((cur - prev))
        dmesg_t | $BB tail -n "$n" >>"$LOG" 2>&1
        cnt=$((cnt + n))
        prev=$cur
        echo "$cur" >"$PREV" 2>/dev/null
        # Crash-looking tails are synced immediately; anything else every 25 lines.
        if dmesg_t | $BB tail -n "$n" | $BB grep -qE 'panic|Panic|Oops|oops|BUG:|Call trace|SIGSEGV|SIGABRT|Fatal exception|Unable to handle|reboot'; then
            $BB sync 2>/dev/null
        else
            [ $((cnt % 25)) -lt "$n" ] && $BB sync 2>/dev/null
        fi
        mark h "$loop"
    elif [ "$cur" -lt "$prev" ]; then
        # The buffer was cleared or wrapped -- treat everything as new.
        echo "=== gk3diag v16: dmesg shrank $prev -> $cur, resyncing ===" >>"$LOG" 2>&1
        dmesg_t >>"$LOG" 2>&1
        $BB sync 2>/dev/null
        echo "$cur" >"$PREV" 2>/dev/null
        prev=$cur
    fi

    $BB sleep 1 2>/dev/null || sleep 1
done
