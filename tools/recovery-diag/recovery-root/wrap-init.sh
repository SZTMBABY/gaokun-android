#!/system/bin/busybox sh
# gk3diag S0.5 -- /init wrapper, v12: mount the ESP, start the log mirror in its
# own session, then hand PID 1 to the real init.
#
# WHY THIS EXISTS
# The recovery entry boots the real AOSP recovery ramdisk, and `adb reboot
# recovery` ends in a restart loop that leaves nothing behind: pstore is disabled
# by the inherited cmdline (efi_pstore.pstore_disable=1), there is no `panic=`, and
# the crash is a userspace SIGSEGV, so CONFIG_PRINT_FATAL_SIGNALS (not enabled in
# this kernel) would not have printed a backtrace anyway.
#
# v3 already proved the interesting part with photos of the screen: the kernel does
# exec a custom /init ("Run /init as init process"), init starts service
# 'recovery', and 4 seconds later "Service 'recovery' (pid N) received SIGSEGV".
# service recovery has no `oneshot` in system/etc/init/hw/init.rc, so init restarts
# it forever -- that is the "restart loop" users see. What is still missing is the
# tail of recovery's own output, i.e. which call faults.
#
# WHAT CHANGED IN v11
# v10 finally got the logs onto the ESP (gk3-diag/wrap.log) but the file contained
# only what this wrapper wrote *before* the exec: `echo >>/dev/kmsg` silently fails
# because this initramfs ships an empty /dev and nothing creates the kmsg node
# before init mounts devtmpfs. Every say() since v3 was dropped that way, and
# gk3diag.sh's `read </dev/kmsg` loop never had a single byte to read.
# v11 therefore never touches /dev/kmsg:
#   * say() appends to $SAYLOG once the ESP is up (breadcrumbs that survive), and
#   * the mirror polls `dmesg` (the syslog syscall, no device node needed) and
#     appends the delta, which is how v10's own wrap.log got its kernel log.
#
# WHAT CHANGED IN v12
# v11's mirror wrote its first (full) dmesg copy and then vanished: the log stops
# between `dmesg >> LOG` and the very next `echo baseline captured`, always at the
# same kernel timestamp, and identically whether SELinux was enforcing or
# permissive. That rules out a permission problem and points at the process being
# reaped: init is PID 1 from the exec on, and it kills stray children / process
# groups it does not know about (`Stopping untracked process group`, `killpg`).
# So:
#   * the mirror is started through `setsid`, leaving init's process group, and
#   * it writes a heartbeat line before doing anything else, so the log itself
#     says how far it got instead of just stopping,
#   * core_pattern becomes a pipe to busybox dd: the kernel's own file path aborts
#     with `cannot preserve file permissions` on vfat, but a pipe hands the bytes
#     to a userspace writer that has no such constraint.
#
# WHAT CHANGED IN v14  (the one that explains every earlier mystery)
# system/bin/init mounts a tmpfs over /mnt during its second stage:
#   mount("tmpfs", "/mnt", "tmpfs", MS_NOEXEC|MS_NOSUID|MS_NODEV, "mode=0755,uid=0,gid=1000")
# The ESP used to be mounted at /mnt/esp, so the moment this wrapper exec'd the
# real init, the whole ESP disappeared from the tree. That single fact explains
# every previous result:
#   * the 4 metadata lines got written (before the exec, ESP still visible),
#   * not one heartbeat tick ever appeared (after the exec, path gone),
#   * the core smoke test produced a 3 MB core (also before the exec),
#   * the v13 init.rc channel was silent too (it also wrote /mnt/esp/...),
#   * v7/v8/v9 looked like they "persisted fine" because those versions never
#     exec'd at all, so the ESP stayed visible the whole time.
# The mount point is now /gk3esp, a directory this wrapper creates at the root;
# init takes over /mnt, /dev, /tmp, /storage, /apex, /linkerconfig, /debug_ramdisk,
# /bootstrap-apex and /second_stage_resources, but never a directory of ours.
#
# HISTORY (each version exists because the previous one failed on hardware)
#   v2  /init was a script with a static busybox at /gk3busybox -> "applet not
#       found", exit 127, PID 1 died, kernel panic. busybox dispatches applets by
#       the basename of argv[0] and only accepts the literal name "busybox".
#   v3  works, but the ESP mount fails: an initramfs that supplies /init never
#       reaches prepare_namespace(), so CONFIG_DEVTMPFS_MOUNT does not apply and
#       /dev stays the empty directory from the cpio.
#   v5  errors are printed immediately instead of after the retry loop.
#   v6  RLIMIT_CORE is 0 by default, so set `ulimit -c` before the exec.
#   v7  mount devtmpfs over /dev -- works, but risks losing /dev/console.
#   v8  private tmpfs device directory rebuilt from /sys/class/block/*/dev.
#   v9  never exec, never exit, so the screen holds still and can be photographed.
#   v10 correct log path (gk3-diag/ under the mount point) + mknod
#       /dev/kmsg; the path fix is what made the logs appear at all.
#   v11 persist wrapper breadcrumbs to the ESP, and mirror via dmesg instead of
#       /dev/kmsg.
#   v12 setsid + heartbeat + pipe core_pattern. Pipe core works (3 MB on vfat),
#       heartbeat still zero -- the log stopped right after the 4 metadata lines.
#   v13 three-way heartbeat (console / tmpfs / vfat) plus a second channel started
#       from init.rc; both channels silent after the exec, which is what led to
#       the /mnt tmpfs discovery above.
#
# WHAT IT DOES NOT DO
# It does not modify any Android partition and does not write to the misc
# partition. It only adds files under gk3-diag/ on the ESP partition.

PATH=/bin:/sbin
BB=/system/bin/busybox
MNT=/gk3esp
DIR=$MNT/gk3-diag
LOG=$DIR/wrap.log
SCRATCH=/gk3tmp
CORE_PATTERN=/proc/sys/kernel/core_pattern
DEVDIR=/gk3dev
# busybox ash's ulimit counts 512-byte blocks; 40960 is 20 MiB. See v6 above.
CORE_BLOCKS=40960

# SAYLOG stays empty until the ESP is mounted, because a say() that cannot be
# persisted is only worth the console line.
SAYLOG=
say() {
    echo "gk3diag: $*" >/dev/console 2>/dev/null
    [ -n "$SAYLOG" ] && echo "gk3diag: $*" >>"$SAYLOG" 2>/dev/null
    return 0
}

oneline() {
    printf '%s' "$1" | tr '\n\t' '  ' | cut -c1-100
}

node_state() {
    if [ -b "$1" ]; then
        echo yes
    elif [ -e "$1" ]; then
        echo exists-not-block
    else
        echo no
    fi
}

say "[v15] /init wrapper start (pid 1)"

# --- pseudo filesystems ---------------------------------------------------
# busybox mount(1) resolves the fs type through /proc/filesystems, so /proc has to
# be up before any mount is attempted.
for fs in proc sysfs; do
    case $fs in
    proc) d=/proc ;;
    sysfs) d=/sys ;;
    esac
    $BB mount -t "$fs" "$fs" "$d" 2>/dev/null
done
if [ -r /proc/filesystems ]; then
    say "[v15] /proc up, $(wc -l </proc/filesystems) fs types"
else
    say "[v15] /proc NOT mounted (mount will probably fail)"
fi

# --- a few device nodes of our own ----------------------------------------
# /dev/console exists on the rootfs (that is why the screen works). /dev/null is
# needed for ordinary redirects. /dev/kmsg is created only so that a stray writer
# does not corrupt the tree; nothing here depends on it.
[ -e /dev/null ] || $BB mknod -m 666 /dev/null c 1 3 2>/dev/null
[ -e /dev/kmsg ] || $BB mknod -m 600 /dev/kmsg c 1 11 2>/dev/null
say "[v15] nodes: console=$(node_state /dev/console) null=$(node_state /dev/null)"

# --- private device directory for the block devices ------------------------
# Rebuilt from sysfs on purpose: mounting devtmpfs over /dev would work (v7 proved
# it) but it can take away /dev/console, which is the only channel this wrapper
# has. Values come from /sys/class/block/<name>/dev, so there is nothing to wait
# for and no retry loop.
nodes=0
if $BB mkdir -p "$DEVDIR" 2>/dev/null && $BB mount -t tmpfs tmpfs "$DEVDIR" 2>/dev/null; then
    for p in /sys/class/block/*; do
        n=${p##*/}
        [ -e "$p/dev" ] || continue
        maj=$($BB cut -d: -f1 "$p/dev" 2>/dev/null)
        min=$($BB cut -d: -f2 "$p/dev" 2>/dev/null)
        [ -n "$maj" ] && [ -n "$min" ] || continue
        $BB mknod -m 660 "$DEVDIR/$n" b "$maj" "$min" 2>/dev/null && nodes=$((nodes + 1))
    done
    say "[v15] privdev tmpfs ok, $nodes block nodes"
else
    DEVDIR=
    say "[v15] privdev tmpfs FAILED"
fi

# nvme0n1p1 is the ESP on this machine (PARTLABEL EFI_system_partition). The
# by-name links do not exist yet -- init builds them, and init has not run.
ESP_NODE=${DEVDIR:+$DEVDIR/nvme0n1p1}
[ -b "$ESP_NODE" ] || ESP_NODE=/dev/nvme0n1p1
say "[v15] esp node $ESP_NODE=$(node_state "$ESP_NODE")"

# --- mount the ESP --------------------------------------------------------
# Command substitution rather than a redirect: /tmp does not exist yet (init.rc
# creates it), so redirecting stderr to a file would lose the message being
# captured. This busybox has no `mountpoint` applet, so success is judged by
# "mount printed nothing".
mounted=0
if [ -b "$ESP_NODE" ]; then
    $BB mkdir -p "$MNT" 2>/dev/null
    for opts in rw rw,shortname=mixed ro; do
        m=$($BB mount -t vfat -o "$opts" "$ESP_NODE" "$MNT" 2>&1)
        if [ -z "$m" ]; then
            mounted=1
            break
        fi
        say "[v15] mount $opts -> $(oneline "$m")"
    done
fi

if [ "$mounted" = 1 ]; then
    SAYLOG=$LOG
    say "[v15] mount ok at $MNT, breadcrumbs now go to $LOG"
else
    # No ESP means no evidence, so put the kernel log on the screen instead of
    # letting it scroll away silently.
    say "[v15] ESP NOT mounted -- kernel log will not be persisted"
    $BB dmesg 2>/dev/null | $BB tail -n 30 >/dev/console 2>/dev/null
fi

# --- core-dump target -----------------------------------------------------
# Done before the exec, not after: exec preserves rlimits, so init -- and every
# service it starts, recovery included -- inherits the raised RLIMIT_CORE. Left at
# the kernel default do_coredump() returns immediately and no core file is ever
# produced.
ulimit -c $CORE_BLOCKS 2>/dev/null
say "[v15] ulimit -c = $(ulimit -c 2>/dev/null || echo unknown)"

if [ "$mounted" = 1 ]; then
    $BB mkdir -p "$DIR" 2>/dev/null
    # v12: a pipe, not a filename. Handing the kernel a path makes it create the
    # file itself and then try to fix up ownership and mode, which vfat cannot
    # represent -- it gives up with `cannot preserve file permissions` and leaves
    # a 0-byte file. A pipe helper receives the bytes on stdin and writes them as
    # an ordinary user-space file, so vfat is fine.
    #
    # v15: the target is a helper script, and it only accepts one core per boot.
    # `service recovery` has no oneshot, so a plain `dd` target grows by one 3 MiB
    # core per crash -- dozens of crashes would fill the 115 MiB ESP, and a full
    # ESP breaks boot-entry writes, which is worse than losing the evidence.
    #
    # That one-per-boot rule means the smoke test below MUST NOT use the real
    # target: it would burn the single slot and then the core we actually care
    # about would be dropped. So the smoke test gets its own pattern, and the real
    # one is installed only after the smoke core has been measured and deleted.
    SMOKE_CORE="$DIR/core.smoke"
    CORE_HELPER_SH="/gk3core.sh"

    # --- core-dump smoke test ---------------------------------------------
    # Everything below assumes the kernel will write `recovery`'s core to this vfat
    # volume. That assumption needs proving before a run that costs a reboot, so a
    # throwaway child is made to segfault here. If no core appears, the mechanism
    # does not work on vfat (or the rlimit was refused) and the rest of the run is
    # pointless -- better to know now.
    # v12 counts *bytes*, not files. v11 compared file counts, and on the kernel's
    # own (path-based) core writer it reported OK twice while every core was 0
    # bytes -- the file existed, the contents did not. A check that cannot fail is
    # worse than no check.
    if [ -w "$CORE_PATTERN" ]; then
        echo "|/system/bin/sh $CORE_HELPER_SH $SMOKE_CORE" >"$CORE_PATTERN" 2>/dev/null
        say "[v15] smoke core_pattern = $(cat "$CORE_PATTERN" 2>/dev/null)"
    else
        say "[v15] core_pattern not writable"
    fi
    $BB rm -f "$SMOKE_CORE" "$DIR/.core_taken" 2>/dev/null
    # -11 rather than -SEGV: signal names are a busybox build option and this one
    # need not have been built with them.
    ( ulimit -c $CORE_BLOCKS 2>/dev/null; exec $BB sh -c 'kill -11 $$' ) 2>/dev/null
    $BB sleep 2 2>/dev/null || sleep 2
    smoke_size=$($BB wc -c <"$SMOKE_CORE" 2>/dev/null)
    case $smoke_size in ''|*[!0-9]*) smoke_size=0 ;; esac
    if [ "$smoke_size" -gt 0 ]; then
        say "[v15] core smoke test: OK ($smoke_size bytes via the helper)"
    else
        say "[v15] core smoke test: FAILED (helper produced nothing) --"
        say "[v15]   recovery's core will not be captured either"
    fi
    # 关键：把冒烟的产物和「本次开机已收一份」的标记一起删掉，否则真正的
    # recovery 崩溃会被助手当成第二次而直接丢弃。
    $BB rm -f "$SMOKE_CORE" "$DIR/.core_taken" 2>/dev/null

    # 装终值。到这一步 `.core_taken` 已被清掉，所以下一个崩溃（就是 recovery）
    # 会被助手正常收下。
    if [ -w "$CORE_PATTERN" ]; then
        echo "|/system/bin/sh $CORE_HELPER_SH $DIR/core.recovery" >"$CORE_PATTERN" 2>/dev/null
        say "[v15] core_pattern = $(cat "$CORE_PATTERN" 2>/dev/null)"
    fi

    # Scratch space for the mirror: tmpfs, so nothing is written back to the ESP
    # except the lines we actually want.
    if $BB mkdir -p "$SCRATCH" 2>/dev/null && $BB mount -t tmpfs tmpfs "$SCRATCH" 2>/dev/null; then
        say "[v15] scratch tmpfs ok at $SCRATCH"
    else
        SCRATCH=
        say "[v15] scratch tmpfs FAILED (mirror will keep one big copy in RAM)"
    fi

    {
        echo "=== S0.5 v12: wrapper handed PID 1 to /system/bin/init ==="
        echo "--- setup ---"
        echo "privdev nodes = $nodes"
        echo "esp node = $ESP_NODE ($(node_state "$ESP_NODE"))"
        echo "mount = ok at $MNT"
        echo "scratch = ${SCRATCH:-none}"
        echo "ulimit -c = $(ulimit -c 2>/dev/null)"
        echo "core_pattern = $(cat "$CORE_PATTERN" 2>/dev/null)"
        echo "--- /proc/cmdline ---"
        $BB cat /proc/cmdline 2>/dev/null
        echo
        echo "--- dmesg snapshot before exec ---"
        $BB dmesg 2>/dev/null
        echo
        echo "--- live tail follows (poller, 1 Hz, dmesg based) ---"
    } >>"$LOG" 2>&1
    $BB sync
    say "[v15] wrote $(wc -c <"$LOG" 2>/dev/null) bytes to $LOG"

    # The mirror has to be a background child: the exec below replaces PID 1, and
    # a child survives that. It also has to leave init's process group, or init's
    # `Stopping untracked process group` / killpg sweep takes it down the moment it
    # takes over -- which is exactly the v11 symptom (the log ends inside the very
    # first loop iteration). setsid puts it in a new session with no controlling
    # terminal, so a group kill aimed at init does not reach it.
    $BB setsid $BB sh /gk3diag.sh "$DIR" "$BB" "$SCRATCH" >/dev/null 2>&1 &
    say "[v15] dmesg mirror started as pid $! (setsid, own session)"
fi

# --- hand over to the real init -------------------------------------------
# From here on this is an ordinary recovery boot: recovery starts, SIGSEGVs, and
# init restarts it forever. The mirror keeps appending meanwhile, so the last
# lines recovery printed before the fault are on the ESP.
say "[v15] exec /system/bin/init -- recovery now runs and will crash as usual"
exec /system/bin/init
