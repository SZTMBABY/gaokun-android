#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""自测：rdtool.py / bootimg.py 的解包 → 重打包往返一致性。

    py -3 tools/recovery-port/test/test_roundtrip.py

不依赖任何构建产物：自己造 cpio（含目录/文件/软链/硬链接/字符设备）与
boot v2 / vendor_boot v4 镜像，跑一遍两个工具，逐字段比对。
"""

import gzip
import io
import os
import struct
import subprocess
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
TOOLS = os.path.dirname(HERE)
sys.path.insert(0, TOOLS)

import rdtool  # noqa: E402

FAIL = []


def check(cond, what):
    if cond:
        print("  ok   %s" % what)
    else:
        print("  FAIL %s" % what)
        FAIL.append(what)


def mk_entries():
    """一份覆盖所有条目类型的 cpio 内存结构。"""
    E = rdtool
    data_big = bytes(range(256)) * 40           # 10240 字节，非 4 的倍数长度也测一遍
    ents = [
        {"name": ".", "mode": 0o040755, "uid": 0, "gid": 0, "nlink": 6,
         "ino": 1, "mtime": 1700000000, "devmajor": 0, "devminor": 0, "data": b""},
        {"name": "system", "mode": 0o040755, "uid": 0, "gid": 0, "nlink": 3,
         "ino": 2, "mtime": 1700000000, "devmajor": 0, "devminor": 0, "data": b""},
        {"name": "system/bin", "mode": 0o040755, "uid": 0, "gid": 2000, "nlink": 2,
         "ino": 3, "mtime": 1700000000, "devmajor": 0, "devminor": 0, "data": b""},
        {"name": "system/bin/recovery", "mode": 0o100755, "uid": 0, "gid": 2000,
         "nlink": 1, "ino": 4, "mtime": 1700000000, "devmajor": 0, "devminor": 0,
         "data": data_big},
        # 软链：数据就是目标路径
        {"name": "etc", "mode": 0o120777, "uid": 0, "gid": 0, "nlink": 1,
         "ino": 5, "mtime": 1700000000, "devmajor": 0, "devminor": 0,
         "data": b"/system/etc"},
        # 硬链接对：同 ino、nlink=2，第二个 size=0
        {"name": "system/bin/sh", "mode": 0o100755, "uid": 0, "gid": 2000,
         "nlink": 2, "ino": 9, "mtime": 1700000000, "devmajor": 0, "devminor": 0,
         "data": b"#!busybox\n"},
        {"name": "system/bin/ash", "mode": 0o100755, "uid": 0, "gid": 2000,
         "nlink": 2, "ino": 9, "mtime": 1700000000, "devmajor": 0, "devminor": 0,
         "data": b""},
        # 字符设备
        {"name": "dev/null", "mode": 0o020666, "uid": 0, "gid": 0, "nlink": 1,
         "ino": 11, "mtime": 1700000000, "devmajor": 1, "devminor": 3, "data": b""},
        # 名字长度故意不是 4 的倍数，测 110+namesize 对齐
        {"name": "system/etc/recovery.fstab", "mode": 0o100644, "uid": 0, "gid": 0,
         "nlink": 1, "ino": 12, "mtime": 1700000001, "devmajor": 0, "devminor": 0,
         "data": b"/boot emmc /dev/block/by-name/boot flags=slotselect\n"},
    ]
    return ents


def cmp_entries(a, b, label):
    ia = {e["name"]: e for e in a}
    ib = {e["name"]: e for e in b}
    check(set(ia) == set(ib), "%s 条目名集合一致（%d 条）" % (label, len(ia)))
    bad = []
    for n in ia:
        if n not in ib:
            continue
        x, y = ia[n], ib[n]
        for k in ("mode", "uid", "gid", "nlink", "ino", "mtime",
                  "devmajor", "devminor"):
            if x[k] != y[k]:
                bad.append("%s.%s: %o != %o" % (n, k, x[k], y[k]))
        if x["data"] != y["data"]:
            bad.append("%s.data: %d != %d" % (n, len(x["data"]), len(y["data"])))
    check(not bad, "%s 全部字段逐项一致%s"
          % (label, "" if not bad else "（差异：" + "; ".join(bad[:4]) + "）"))


def test_cpio():
    print("[cpio] newc 打包 → 解析往返")
    ents = mk_entries()
    raw = rdtool.build_cpio(ents)
    back = rdtool.parse_cpio(raw)
    check(len(back) == len(ents), "条目数 %d == %d" % (len(back), len(ents)))
    cmp_entries(ents, back, "newc")
    # 头部对齐：第二个条目的起始偏移必须是 4 的倍数
    check(len(raw) % 4 == 0, "cpio 总长度是 4 的倍数（%d）" % len(raw))


def test_containers():
    print("[container] 各压缩格式解包")
    ents = mk_entries()
    raw = rdtool.build_cpio(ents)
    for fmt in ("gzip", "xz"):
        blob = rdtool.pack_container(raw, fmt)
        got_fmt, got = rdtool.unpack_container(blob)
        check(got == raw and got_fmt == fmt, "%s 往返（%s，%d 字节）"
              % (fmt, got_fmt, len(blob)))
    try:
        import lz4.frame  # noqa: F401
    except ImportError:
        print("  skip lz4（模块缺失）")
    else:
        blob = rdtool.pack_container(raw, "lz4")
        got_fmt, got = rdtool.unpack_container(blob)
        check(got == raw and got_fmt == "lz4", "lz4 往返（%d 字节）" % len(blob))
    try:
        import zstandard  # noqa: F401
    except ImportError:
        print("  skip zstd（模块缺失）")
    else:
        blob = rdtool.pack_container(raw, "zstd")
        got_fmt, got = rdtool.unpack_container(blob)
        check(got == raw and got_fmt == "zstd", "zstd 往返（%d 字节）" % len(blob))


def test_unpack_pack_dir():
    print("[dir] 解包到目录 → 从目录重打包")
    ents = mk_entries()
    blob = rdtool.pack_container(rdtool.build_cpio(ents), "gzip")
    with tempfile.TemporaryDirectory() as td:
        img = os.path.join(td, "src.img")
        tree = os.path.join(td, "tree")
        out = os.path.join(td, "out.img")
        with open(img, "wb") as f:
            f.write(blob)
        rdtool.do_unpack(img, tree)
        rdtool.do_pack(tree, out, "gzip")
        with open(out, "rb") as f:
            _, raw2 = rdtool.unpack_container(f.read())
        cmp_entries(ents, rdtool.parse_cpio(raw2), "dir")


# ---------------------------------------------------------------- bootimg

def make_boot_v2(page=4096, kernel=b"MZ" + b"\x00" * 1000,
                 ramdisk=b"\x1f\x8b" + b"\x00" * 500, dtb=b"\xd0\x0d\xfe\xed" + b"\x00" * 60,
                 cmdline=b"console=tty0 androidboot.hardware=gaokun3"):
    hdr = bytearray(1660)
    hdr[0:8] = b"ANDROID!"
    struct.pack_into("<I", hdr, 8, len(kernel))
    struct.pack_into("<I", hdr, 12, 0x10008000)
    struct.pack_into("<I", hdr, 16, len(ramdisk))
    struct.pack_into("<I", hdr, 20, 0x11000000)
    struct.pack_into("<I", hdr, 36, page)
    struct.pack_into("<I", hdr, 40, 2)
    hdr[64:64 + len(cmdline)] = cmdline
    struct.pack_into("<I", hdr, 1632, 0)          # recovery_dtbo_size
    struct.pack_into("<I", hdr, 1644, 1660)       # header_size
    struct.pack_into("<I", hdr, 1648, len(dtb))   # dtb_size
    struct.pack_into("<Q", hdr, 1652, 0x11f00000)
    out = bytearray()
    out += hdr
    out += b"\x00" * ((-len(hdr)) % page)
    out += kernel
    out += b"\x00" * ((-len(kernel)) % page)
    out += ramdisk
    out += b"\x00" * ((-len(ramdisk)) % page)
    out += dtb
    out += b"\x00" * ((-len(dtb)) % page)
    return bytes(out), {"kernel": kernel, "ramdisk": ramdisk, "dtb": dtb,
                        "cmdline": cmdline.decode()}


def make_vendor_boot_v4(page=4096, pieces=None):
    """pieces: [(type, name, bytes)]，全部拼进 vendor_ramdisk 段。"""
    if pieces is None:
        pieces = [(0, "platform", b"\x1f\x8b" + b"P" * 300),
                  (1, "recovery", b"\x1f\x8b" + b"R" * 400)]
    blob = b"".join(p[2] for p in pieces)
    table = b""
    off = 0
    for rtype, name, data in pieces:
        e = bytearray(108)
        struct.pack_into("<I", e, 0, len(data))
        struct.pack_into("<I", e, 4, off)
        struct.pack_into("<I", e, 8, rtype)
        e[12:12 + min(32, len(name))] = name.encode()[:32]
        table += bytes(e)
        off += len(data)
    hdr = bytearray(2128)
    hdr[0:8] = b"VNDRBOOT"
    struct.pack_into("<I", hdr, 8, 4)             # header_version
    struct.pack_into("<I", hdr, 12, page)
    struct.pack_into("<I", hdr, 24, len(blob))    # vendor_ramdisk_size
    struct.pack_into("<I", hdr, 2096, 2128)       # header_size
    struct.pack_into("<I", hdr, 2100, 0)          # dtb_size
    struct.pack_into("<I", hdr, 2112, len(table))
    struct.pack_into("<I", hdr, 2116, len(pieces))
    struct.pack_into("<I", hdr, 2120, 108)
    out = bytearray()
    out += hdr
    out += b"\x00" * ((-len(hdr)) % page)
    out += blob
    out += b"\x00" * ((-len(blob)) % page)
    out += table
    out += b"\x00" * ((-len(table)) % page)
    return bytes(out), blob, pieces


def test_bootimg():
    print("[bootimg] boot v2 拆包")
    import bootimg
    with tempfile.TemporaryDirectory() as td:
        blob, want = make_boot_v2()
        img = os.path.join(td, "boot.img")
        with open(img, "wb") as f:
            f.write(blob)
        im = bootimg.Image(img)
        check(im.version == 2 and im.page == 4096, "header v2 / page 4096")
        check(im.cmdline.startswith("console=tty0"), "cmdline 解析：%s"
              % im.cmdline[:32])
        segs = dict((n, (o, s)) for n, o, s in im.segments())
        check(im.slice(*segs["kernel"]) == want["kernel"], "kernel 段一致")
        check(im.slice(*segs["ramdisk"]) == want["ramdisk"], "ramdisk 段一致")
        check(im.slice(*segs["dtb"]) == want["dtb"], "dtb 段一致")
        out = os.path.join(td, "rd.img")
        bootimg.do_ramdisk(img, out)
        with open(out, "rb") as f:
            check(f.read() == want["ramdisk"], "ramdisk 子命令抠出的内容一致")

    print("[bootimg] vendor_boot v4 片段表")
    blob, vblob, pieces = make_vendor_boot_v4()
    with tempfile.TemporaryDirectory() as td:
        img = os.path.join(td, "vendor_boot.img")
        with open(img, "wb") as f:
            f.write(blob)
        im = bootimg.Image(img)
        ents = im.ramdisk_table_entries()
        check(len(ents) == len(pieces), "片段表 %d 条" % len(ents))
        check([e[1] for e in ents] == [p[1] for p in pieces],
              "片段名 %s" % [e[1] for e in ents])
        out = os.path.join(td, "rd.img")
        bootimg.do_ramdisk(img, out)
        with open(out, "rb") as f:
            got = f.read()
        rec = [p[2] for p in pieces if p[0] == 1][0]
        check(got == rec, "优先取 type=recovery 的片段（%d 字节）" % len(got))


def test_cli_help():
    print("[cli] 命令行子命令存在")
    for tool, subs in (("rdtool.py", ["info", "unpack", "pack", "cpio2img",
                                      "img2cpio"]),
                       ("bootimg.py", ["info", "split", "ramdisk"])):
        src = open(os.path.join(TOOLS, tool), encoding="utf-8").read()
        check(all(('"%s"' % s) in src or ("'%s'" % s) in src for s in subs),
              "%s 含子命令 %s" % (tool, subs))


def main():
    test_cpio()
    test_containers()
    test_unpack_pack_dir()
    test_bootimg()
    test_cli_help()
    print()
    if FAIL:
        print("失败 %d 项：" % len(FAIL))
        for f in FAIL:
            print("  - %s" % f)
        return 1
    print("全部通过")
    return 0


if __name__ == "__main__":
    sys.exit(main())
