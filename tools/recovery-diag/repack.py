#!/usr/bin/env python3
"""在原始 AOSP recovery ramdisk 上做最小改动，产出 S0.5 探针 ramdisk。

为什么不重建目录树：原始 ramdisk 有 640 个条目、207 个软链、权限位各异（`init`
是 `120750` 软链，`data` 是 `40771`），Windows 上既建不出软链也存不住权限位。
所以这里**直接改写 cpio 条目**：逐条读出来，只替换/新增需要的那几个，其余字节、
模式、mtime 原样写回。

改动三处（全部可逆、不碰任何 Android 分区）：
  1. `/init` —— 原来是软链 `/system/bin/init`，改成一个脚本（本脚本同目录的
     `recovery-root/wrap-init.sh`）。内核 exec 它作为 PID 1，它先挂 ESP、把
     dmesg 落盘、起一个后台的 kmsg 镜像，然后 `exec /system/bin/init` 把 PID 1
     交还给真 init。
  2. `/system/bin/busybox` —— 新增，静态链接的 aarch64 busybox，给上面两个脚本当解释器。
  3. `/gk3diag.sh` —— 新增，后台镜像 /dev/kmsg 到 ESP。
  4. `/gk3tick.sh` —— 新增，init.rc 起的第二条心跳通道，用裸 `>>` 写 ESP。
  5. `init.rc` —— 加一个 service 跑 `/gk3tick.sh`。

为什么现在又要动 init.rc：v10 那次往 init.rc 塞的 service 没有产出任何东西，但那个
service 的诊断全走 `say()` → `/dev/kmsg`，而这份 ramdisk 里根本没有 kmsg 节点 ——
service 很可能一直在跑，只是没有一条通道能到 ESP。这一版反过来：v12 由包装层起的
镜像写了 4 行元信息就再没有心跳，而"进程被杀"与"写 vfat 被拒"从文件上看完全一样。
两条从不同父进程 fork 出来、写盘方式也不同的通道同时沉默的概率，远低于其中一条。

为什么改成换 /init 而不是继续改 init.rc：上一版探针往 init.rc 里塞了一个 service
和几个 `on <trigger>` 打点，结果屏幕上没有任何 `gk3diag` 行、ESP 上也没有新日志 ——
说明 init 根本没走到那一步（或者没解析那个文件）。换 /init 这一层严格早于 init 的
任何解析，连 init 自己崩了也能留下内核日志。

**不碰 efi_pstore**。本机 NVRAM 被 dump-type* 撑满过一次，后果是固件建不了新启动项、
U 盘起不来（`BoardConfig.mk` 里 `efi_pstore.pstore_disable=1` 的注释，以及
`scripts/pstore-ctl.sh` 头注释里的两条实测）。探针本来就要反复重启，在没有人在旁边
清理的机器上打开 pstore 不是可接受的代价；日志走 ESP 已经把该看的都看得到。

用法：
    python3 repack.py --src build/aosp/recovery-ramdisk.img \
                      --out build/recovery-probe.img [--no-gzip]
"""

import argparse
import gzip
import os
import stat
import sys

for _s in (sys.stdout, sys.stderr):
    try:
        _s.reconfigure(errors="replace")
    except Exception:
        pass

MAGIC = b"070701"
TRAILER = "TRAILER!!!"

INIT = "/init"
REAL_INIT = "/system/bin/init"
# busybox 靠 argv[0] 的 basename 分派 applet，只认字面量 "busybox"。
# 之前放在 /gk3busybox 导致 "applet not found" + 退出码 127，PID 1 死亡后内核 panic。
BUSYBOX = "/system/bin/busybox"
GK3DIAG_SH = "/gk3diag.sh"
GK3TICK_SH = "/gk3tick.sh"
CORE_HELPER = "/gk3core.sh"
INIT_RC = "/system/etc/init/hw/init.rc"


# ---------------------------------------------------------------- cpio 读写

class Ent:
    __slots__ = ("name", "mode", "data", "maj", "mi", "mtime")

    def __init__(self, name, mode, data, maj=0, mi=0, mtime=0):
        self.name = name
        self.mode = mode
        self.data = data
        self.maj = maj
        self.mi = mi
        self.mtime = mtime


def pad4(n):
    return (-n) % 4


def read_cpio(raw):
    out = []
    off = 0
    while off + 110 <= len(raw):
        if raw[off:off + 6] != MAGIC:
            raise SystemExit("偏移 %d 处不是 070701（源文件不是 newc cpio？）" % off)
        f = [int(raw[off + 6 + 8 * i: off + 14 + 8 * i], 16) for i in range(13)]
        mode, mtime, size, maj, mi, namesize = f[1], f[5], f[6], f[9], f[10], f[11]
        name_end = off + 110 + namesize
        name = raw[off + 110:name_end - 1].decode()
        # 名字之后按 110+namesize 对齐；110 % 4 == 2，写成 pad4(namesize) 会错 2 字节。
        off = name_end + pad4(110 + namesize)
        if name == TRAILER:
            break
        data = raw[off:off + size]
        off += size + pad4(size)
        out.append(Ent("/" + name.lstrip("/"), mode, data, maj, mi, mtime))
    return out


def write_cpio(ents):
    buf = bytearray()
    for i, e in enumerate(ents, start=1):
        name = e.name.encode() + b"\x00"
        fields = [i & 0xFFFFFFFF, e.mode & 0xFFFFFFFF, 0, 0, 1, e.mtime & 0xFFFFFFFF,
                  len(e.data), 0, 0, e.maj, e.mi, len(name), 0]
        h = MAGIC + b"".join(b"%08X" % v for v in fields) + name
        assert len(h) == 110 + len(name)
        buf += h + b"\x00" * pad4(len(h))
        buf += e.data + b"\x00" * pad4(len(e.data))
    name = TRAILER.encode() + b"\x00"
    fields = [len(ents) + 1, 0, 0, 0, 1, 0, 0, 0, 0, 0, 0, len(name), 0]
    h = MAGIC + b"".join(b"%08X" % v for v in fields) + name
    buf += h + b"\x00" * pad4(len(h))
    return bytes(buf)


# ---------------------------------------------------------------- 打包

def read_asset(here, name):
    with open(os.path.join(here, "recovery-root", name), "rb") as f:
        return f.read()


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--src", required=True, help="原始 recovery ramdisk（gzip 或裸 cpio）")
    ap.add_argument("--out", required=True)
    ap.add_argument("--busybox", default=None,
                    help="静态 aarch64 busybox，缺省用 refs/fox-vendor/prebuilt/arm64/busybox")
    ap.add_argument("--no-gzip", action="store_true")
    a = ap.parse_args()

    here = os.path.dirname(os.path.abspath(__file__))
    repo = os.path.dirname(os.path.dirname(here))
    bb_path = a.busybox or os.path.join(repo, "refs", "fox-vendor", "prebuilt",
                                        "arm64", "busybox")

    with open(a.src, "rb") as f:
        raw = f.read()
    if raw[:2] == b"\x1f\x8b":
        raw = gzip.decompress(raw)
    ents = read_cpio(raw)
    print("源: %d 条目, cpio %d 字节" % (len(ents), len(raw)))

    idx = {e.name: i for i, e in enumerate(ents)}
    for need in (INIT, REAL_INIT):
        if need not in idx:
            raise SystemExit("源 ramdisk 里没有 %s" % need)
    for exist in (BUSYBOX, GK3DIAG_SH, GK3TICK_SH, CORE_HELPER):
        if exist in idx:
            raise SystemExit("%s 已经存在，源文件是不是已经被改过了？" % exist)
    for need in (INIT_RC,):
        if need not in idx:
            raise SystemExit("源 ramdisk 里没有 %s" % need)

    # 1) /init：软链 -> 脚本
    i = idx[INIT]
    old = ents[i]
    if not stat.S_ISLNK(old.mode):
        raise SystemExit("/init 不是软链（模式 %o），和预期不符，先看一遍再改" % old.mode)
    if old.data.decode(errors="replace").rstrip("\x00").strip() != REAL_INIT:
        raise SystemExit("/init 指向 %r 而不是 %r" %
                         (old.data, REAL_INIT))
    wrap = read_asset(here, "wrap-init.sh")
    ents[i] = Ent(INIT, stat.S_IFREG | 0o755, wrap)
    print("  换 /init: 软链 -> 脚本 %d 字节" % len(wrap))

    # 2) 静态 busybox
    with open(bb_path, "rb") as f:
        bb = f.read()
    ents.append(Ent(BUSYBOX, stat.S_IFREG | 0o755, bb))
    print("  加 %s: %d 字节（来自 %s）" % (BUSYBOX, len(bb), bb_path))

    # 3) kmsg 镜像
    sh = read_asset(here, "gk3diag.sh")
    ents.append(Ent(GK3DIAG_SH, stat.S_IFREG | 0o755, sh))
    print("  加 %s: %d 字节" % (GK3DIAG_SH, len(sh)))

    # 4) 第二条心跳通道 + 让它跑起来的 service
    tick = read_asset(here, "gk3tick.sh")
    ents.append(Ent(GK3TICK_SH, stat.S_IFREG | 0o755, tick))
    print("  加 %s: %d 字节" % (GK3TICK_SH, len(tick)))

    # 5) core_pattern 的管道助手。
    # 内核把 core 喂到它的 stdin；它负责「每次开机只收第一份」，免得几十次崩溃
    # 把 115 MiB 的 ESP 填满 —— 填满 ESP 会连带影响启动项写入，比拿不到现场更糟。
    helper = read_asset(here, "gk3core.sh")
    ents.append(Ent(CORE_HELPER, stat.S_IFREG | 0o755, helper))
    print("  加 %s: %d 字节" % (CORE_HELPER, len(helper)))

    i = idx[INIT_RC]
    rc = ents[i].data
    rc_before = len(rc)
    if b"gk3tick" in rc:
        raise SystemExit("init.rc 里已经有 gk3tick 了，别重复打")
    # 插在 `on early-init` 之前：service 定义与 trigger 的相对顺序由 init 保证，
    # 但把定义放在文件最前面读起来最清楚。
    anchor = b"\non early-init\n"
    pos = rc.find(anchor)
    if pos < 0:
        raise SystemExit("init.rc 里找不到 'on early-init'，格式变了，先看一遍再改")
    # class 必须是 default：这份 init.rc 只有 `class_start default` 与
    # `class_start hal` 两条，没有 `class_start core`。v15 用了 `class core`，
    # 于是这个服务从来没有被拉起过（via-initrc.log 一行都没有的真正原因）。
    # selabel 显式给 init：`/system/bin/sh` 的默认执行域是 shell，而这份精简
    # 策略只保证 init 自己的域可用；诊断通道宁可用最保守的域。
    block = (
        b"\n# gk3diag S0.5: second heartbeat channel, started by init itself.\n"
        b"service gk3tick /system/bin/sh /gk3tick.sh /gk3esp/gk3-diag /system/bin/busybox\n"
        b"    class default\n"
        b"    user root\n"
        b"    group root\n"
        b"    seclabel u:r:init:s0\n"
        b"    oneshot\n"
    )
    rc = rc[:pos] + block + rc[pos:]
    # `on init` 段末尾追加 start：ESP 已在包装层挂好，init 到 on init 时就能写。
    anchor2 = b"\non boot\n"
    pos2 = rc.find(anchor2)
    if pos2 < 0:
        raise SystemExit("init.rc 里找不到 'on boot'，格式变了，先看一遍再改")
    rc = rc[:pos2] + b"on init\n    start gk3tick\n" + rc[pos2:]
    # 6) 给 recovery 服务开 core dump 额度。
    # 这是唯一不依赖任何用户态进程存活的手段：SIGSEGV 时由内核自己按
    # core_pattern 把 core 交给管道助手，后台镜像活不活都不影响。
    # init 的 rlimit 单位是字节；给 4 MiB 是有意的 -- ELF 头、program header
    # 与 PT_NOTE(NT_PRSTATUS) 都排在内存段之前，所以即使被截断，也足以读出
    # 崩溃时的 pc / lr / sp。ESP 上留 4 MiB 也不心疼。
    svc = b"\nservice recovery /system/bin/recovery\n"
    ps = rc.find(svc)
    if ps < 0:
        raise SystemExit("init.rc 里找不到 'service recovery'，格式变了，先看一遍再改")
    if b"rlimit core" in rc:
        raise SystemExit("init.rc 里已经有 rlimit core 了，别重复打")
    tail = rc[ps + len(svc):]
    if not tail.startswith(b"    "):
        raise SystemExit("'service recovery' 后面不是缩进选项，格式变了")
    rc = rc[:ps + len(svc)] + b"    rlimit core 4194304 4194304\n" + tail
    print("  改 %s: service recovery 加 rlimit core 4194304 4194304" % INIT_RC)

    ents[i] = Ent(INIT_RC, ents[i].mode, rc, ents[i].maj, ents[i].mi, ents[i].mtime)
    print("  改 %s: %d -> %d 字节（加 service gk3tick + on init start）" %
          (INIT_RC, rc_before, len(rc)))

    out = write_cpio(ents)
    data = out if a.no_gzip else gzip.compress(out, compresslevel=9, mtime=0)
    tmp = a.out + ".new"
    with open(tmp, "wb") as f:
        f.write(data)
    os.replace(tmp, a.out)
    print("   ok %s  %d 字节（cpio %d 字节，%d 条）" %
          (os.path.basename(a.out), len(data), len(out), len(ents)))
    return 0


if __name__ == "__main__":
    sys.exit(main())
