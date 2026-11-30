#!/usr/bin/env python3
"""打 Linux initramfs 用的 cpio(newc) + gzip，纯 python，不依赖宿主工具。

为什么要自己写而不是调 `cpio`：
  * 本仓有两处要打 initramfs（`installer/tools/build/build-initramfs.sh`、
    `tools/gk3boot/initramfs/build.sh`），两者都在容器/构建机上跑，用 `cpio` 没问题。
    但 recovery 诊断壳（`tools/recovery-diag/`）要在**开发机的 Windows 上**也能打 ——
    那里的 `cpio` 是 WinuxCmd 的移植版，`-H newc --reproducible -R 0:0` 不一定支持，
    而且 mknod 造不出设备节点。
  * newc 的格式极其简单（110 字节 ASCII 头 + 名字 + 数据，各自按 4 字节对齐），
    自己写反而比"猜宿主 cpio 的方言"更可靠，并且天然可复现：同一份输入、
    同一个 --epoch，输出字节完全一致。

设备节点（/dev/console 等）不是先在磁盘上 mknod 再打包，而是直接写成 cpio 条目 ——
Windows 上根本 mknod 不了，这样宿主无关。

用法：
    python3 mkcpio.py --root <目录> --out <out.img> [--epoch N]
                      [--node /dev/console:20600:5:1 ...]
                      [--gzip-level 9] [--no-gzip]
    python3 mkcpio.py --list <out.img>        # 回读体检：列出条目

--node 的 MODE 是八进制（含文件类型位，20600 = S_IFCHR|0600），后两个是 rdev 的
主/次设备号。条目按名字字节序排序，目录必定排在其子项之前。
"""

import argparse
import gzip
import os
import stat
import struct
import sys
import time

# Windows 控制台默认是 GBK，往 stdout 打 ✓ 之类字符会直接 UnicodeEncodeError 崩掉。
# 这里退化成可打印字节而不是让打包失败。
for _s in (sys.stdout, sys.stderr):
    try:
        _s.reconfigure(errors="replace")
    except Exception:
        pass

MAGIC = b"070701"
TRAILER = "TRAILER!!!"


class Entry:
    __slots__ = ("name", "mode", "data", "rdev_major", "rdev_minor", "mtime")

    def __init__(self, name, mode, data=b"", rdev_major=0, rdev_minor=0, mtime=0):
        self.name = name
        self.mode = mode
        self.data = data
        self.rdev_major = rdev_major
        self.rdev_minor = rdev_minor
        self.mtime = mtime


def collect(root, epoch, nodes, links):
    """遍历 root 收集条目。nodes: {name: (mode, rdev_major, rdev_minor)}，links: {name: target}"""
    out = []
    seen = set()
    root = os.path.abspath(root)
    for dirpath, dirnames, filenames in os.walk(root):
        dirnames.sort()
        filenames.sort()
        for name in dirnames + filenames:
            full = os.path.join(dirpath, name)
            rel = "/" + os.path.relpath(full, root).replace(os.sep, "/")
            seen.add(rel)
            st = os.lstat(full)
            if rel in nodes:
                mode, maj, mi = nodes[rel]
                out.append(Entry(rel, mode, b"", maj, mi, epoch))
            elif rel in links:
                out.append(Entry(rel, 0o120777, links[rel].encode(), 0, 0, epoch))
            elif stat.S_ISLNK(st.st_mode):
                target = os.readlink(full).encode()
                out.append(Entry(rel, 0o120777, target, 0, 0, epoch))
            elif stat.S_ISDIR(st.st_mode):
                out.append(Entry(rel, stat.S_IFDIR | 0o755, b"", 0, 0, epoch))
            elif stat.S_ISREG(st.st_mode):
                with open(full, "rb") as f:
                    data = f.read()
                # 不能信磁盘上的权限位：诊断壳主要在 Windows 上打，那里 chmod 是空操作，
                # 读回来的 st_mode & 07777 恒为 0666/0644，内核会因 /init 没有执行位而
                # 直接报 "Failed to execute /init"。initramfs 里只有 /init 和 busybox
                # 两个普通文件，都给 0755。
                out.append(Entry(rel, stat.S_IFREG | 0o755, data, 0, 0, epoch))
            else:
                raise SystemExit("%s: 不支持的条目类型（只处理普通文件/目录/软链/--node）" % rel)
    # --node / --link 指定的路径通常并不在磁盘上（Windows 上 mknod 不了 /dev/console），
    # 上面那轮 walk 碰不到它们，这里补上；顺带补齐缺失的父目录条目。
    for name, (mode, maj, mi) in sorted(nodes.items()):
        if name not in seen:
            out.append(Entry(name, mode, b"", maj, mi, epoch))
    for name, target in sorted(links.items()):
        if name not in seen:
            out.append(Entry(name, 0o120777, target.encode(), 0, 0, epoch))
    have_dirs = {e.name for e in out if stat.S_IFMT(e.mode) == stat.S_IFDIR}
    for e in list(out):
        parts = e.name.split("/")[1:-1]
        for i in range(1, len(parts) + 1):
            d = "/" + "/".join(parts[:i])
            if d not in have_dirs:
                out.append(Entry(d, stat.S_IFDIR | 0o755, b"", 0, 0, epoch))
                have_dirs.add(d)
    # 排序保证目录先于其内容：ASCII 里 '/' (0x2f) 小于任何文件名首字符
    out.sort(key=lambda e: e.name.encode())
    return out


def header(ino, e):
    name = e.name.encode() + b"\x00"
    fields = [
        ino & 0xFFFFFFFF,
        e.mode & 0xFFFFFFFF,
        0,                      # uid
        0,                      # gid
        1,                      # nlink
        e.mtime & 0xFFFFFFFF,
        len(e.data),
        0,                      # devmajor
        0,                      # devminor
        e.rdev_major,
        e.rdev_minor,
        len(name),
        0,                      # check
    ]
    head = MAGIC + b"".join(b"%08X" % f for f in fields)
    assert len(head) == 110
    return head + name


def pad4(n):
    return (-n) % 4


def build(entries):
    buf = bytearray()
    for i, e in enumerate(entries, start=1):
        h = header(i, e)
        buf += h
        buf += b"\x00" * pad4(len(h))
        buf += e.data
        buf += b"\x00" * pad4(len(e.data))
    t = Entry(TRAILER, 0, b"", 0, 0, 0)
    h = header(len(entries) + 1, t)
    buf += h
    buf += b"\x00" * pad4(len(h))
    return bytes(buf)


def parse_nodes(specs):
    nodes = {}
    for s in specs or []:
        parts = s.split(":")
        if len(parts) != 4:
            raise SystemExit("--node 格式应为 PATH:MODE:RDEVMAJ:RDEVMIN，收到 %r" % s)
        name, mode, maj, mi = parts
        if not name.startswith("/"):
            name = "/" + name
        nodes[name] = (int(mode, 8), int(maj), int(mi))
    return nodes


def parse_links(specs):
    links = {}
    for s in specs or []:
        if "=" not in s:
            raise SystemExit("--link 格式应为 PATH=TARGET，收到 %r" % s)
        name, target = s.split("=", 1)
        if not name.startswith("/"):
            name = "/" + name
        links[name] = target
    return links


def cmd_list(path):
    with open(path, "rb") as f:
        raw = f.read()
    if raw[:2] == b"\x1f\x8b":
        raw = gzip.decompress(raw)
    off = 0
    n = 0
    while off + 110 <= len(raw):
        if raw[off:off + 6] != MAGIC:
            raise SystemExit("偏移 %d 处不是 070701 魔数" % off)
        f13 = [int(raw[off + 6 + 8 * i: off + 14 + 8 * i], 16) for i in range(13)]
        mode, mtime, size, maj, mi, namesize = f13[1], f13[5], f13[6], f13[9], f13[10], f13[11]
        name_end = off + 110 + namesize
        name = raw[off + 110: name_end - 1].decode()
        # 名字之后的对齐是按「110 + namesize」算的 —— 110 不是 4 的倍数（%4 == 2），
        # 直接 pad4(namesize) 会少补 2 字节，从第二个条目起全部错位。
        off = name_end + pad4(110 + namesize)
        if name == TRAILER:
            break
        data = raw[off: off + size]
        off += size + pad4(size)
        kind = stat.S_IFMT(mode)
        if kind == stat.S_IFDIR:
            shown = "/"
        elif kind == stat.S_IFLNK:
            shown = "-> " + data.decode()
        elif kind == stat.S_IFCHR or kind == stat.S_IFBLK:
            shown = "dev %d,%d" % (maj, mi)
        else:
            shown = "%d bytes" % size
        print("%-40s %06o %s" % (name, mode, shown))
        n += 1
    print("-- %d 条 + TRAILER --" % n)


def main():
    ap = argparse.ArgumentParser(add_help=True)
    ap.add_argument("--root")
    ap.add_argument("--out")
    ap.add_argument("--epoch", type=int, default=0)
    ap.add_argument("--node", action="append", default=[])
    ap.add_argument("--link", action="append", default=[])
    ap.add_argument("--gzip-level", type=int, default=9)
    ap.add_argument("--no-gzip", action="store_true")
    ap.add_argument("--list")
    a = ap.parse_args()

    if a.list:
        cmd_list(a.list)
        return 0

    if not a.root or not a.out:
        ap.error("要 --root 和 --out")

    entries = collect(a.root, a.epoch, parse_nodes(a.node), parse_links(a.link))
    if not any(e.name == "/init" for e in entries):
        raise SystemExit("%s 里没有 /init" % a.root)
    raw = build(entries)

    if a.no_gzip:
        data = raw
    else:
        # mtime=0：gzip 头里不带时间戳，同一份输入永远同一个 sha256
        data = gzip.compress(raw, compresslevel=a.gzip_level, mtime=0)
    tmp = a.out + ".new"
    with open(tmp, "wb") as f:
        f.write(data)
    os.replace(tmp, a.out)
    print("   ok %s  %d 字节（cpio %d 字节，%d 条）" %
          (os.path.basename(a.out), len(data), len(raw), len(entries)))
    return 0


if __name__ == "__main__":
    sys.exit(main())
