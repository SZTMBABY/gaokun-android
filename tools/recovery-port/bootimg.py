#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""bootimg.py -- Android boot/vendor_boot 镜像拆包（header v0–v4，纯 Python）

用法：
    py -3 tools/recovery-port/bootimg.py info   <img>
    py -3 tools/recovery-port/bootimg.py split  <img> <outdir>
    py -3 tools/recovery-port/bootimg.py ramdisk <img> <out.ramdisk>

为什么需要它：recovery 母本通常是 100 MB 级的 `.img`（header + 内核 + ramdisk +
dtb 打成一体），而我们这台机器是 UEFI + systemd-boot，**只吃普通文件**，不要
Android boot 镜像头和 AVB。所以要从母本里把 ramdisk 单独抠出来。

它与 installer/tools/build/gk3-bootimg.py 的区别：那个只认 v2 且专为 gaokun3
的四个文件产出（Image / ramdisk.img / gaokun3.dtb / cmdline.txt，逐字节对齐
bootimg_extract.cpp）；本工具只做「看清里面有什么 + 抠出 ramdisk」，覆盖 v0–v4，
不改写、不重打包镜像头。

布局（各段按 page_size 向上对齐）：
    v0/v1/v2   header | kernel | ramdisk | second | recovery_dtbo | dtb
    v3/v4      header | kernel | ramdisk(generic)          <- boot.img
               header | vendor_ramdisk | dtb | ramdisk_table  <- vendor_boot.img

v3/v4 的 recovery ramdisk 在 vendor_boot 的 vendor_ramdisk 段（或多段片段表），
本工具会把片段表一起解开。
"""

import os
import struct
import sys

sys.stdout.reconfigure(errors="replace")
sys.stderr.reconfigure(errors="replace")

HDR_MAGIC = b"ANDROID!"
VNDR_MAGIC = b"VNDRBOOT"

# boot.img 与 vendor_boot.img 的头部长度各算一套 —— 两者 v3/v4 的排布完全不同，
# 早先把它们混在一个 SIZES 表里，导致 header v3 的 boot.img 被按 vendor_boot
# 的 2112 字节头去解，page_size 读成 0（实测踩过：nahu 的 OrangeFox 镜像）。
#
# boot v0/v1/v2: magic..extra_cmdline，header_version 在 40，page_size 在 36
# boot v3/v4:    magic..cmdline，header_size 在 20，header_version 在 40；
#                page_size 恒 4096（这两个版本没有 page_size 字段）
BOOT_SIZES = {0: 1632, 1: 1648, 2: 1660, 3: 1580, 4: 1584}
VENDOR_SIZES = {3: 2112, 4: 2128}


def die(msg):
    sys.stderr.write("!! bootimg: %s\n" % msg)
    sys.exit(1)


def cstr(b):
    return b.split(b"\0", 1)[0].decode("ascii", "replace")


def align_up(x, page):
    return (x + page - 1) // page * page


class Image:
    def __init__(self, path):
        self.path = path
        with open(path, "rb") as f:
            self.blob = f.read()
        self.size = len(self.blob)
        if self.blob[:8] == HDR_MAGIC:
            self.kind = "boot"
        elif self.blob[:8] == VNDR_MAGIC:
            self.kind = "vendor_boot"
        else:
            die("%s 既不是 boot（ANDROID!）也不是 vendor_boot（VNDRBOOT），"
                "头 16 字节 = %s" % (path, self.blob[:16].hex()))
        self._parse()

    def u32(self, off):
        return struct.unpack_from("<I", self.blob, off)[0]

    def u64(self, off):
        return struct.unpack_from("<Q", self.blob, off)[0]

    def _parse(self):
        if self.kind == "boot":
            self.version = self.u32(40)
            if self.version > 4:
                die("header v%d 太新，本工具只到 v4" % self.version)
            if self.version <= 2:
                self.page = self.u32(36)
                if self.page == 0 or self.page > (1 << 20) or \
                        self.page & (self.page - 1):
                    die("page_size 不合理：%d" % self.page)
                self.kernel_size = self.u32(8)
                self.ramdisk_size = self.u32(16)
                self.second_size = self.u32(24)
                self.cmdline = cstr(self.blob[64:576])
                self.extra_cmdline = cstr(self.blob[608:1632])
                if self.version == 0:
                    self.recovery_dtbo_size = 0
                    self.dtb_size = 0
                elif self.version == 1:
                    self.recovery_dtbo_size = self.u32(1632)
                    self.dtb_size = 0
                else:
                    self.recovery_dtbo_size = self.u32(1632)
                    self.dtb_size = self.u32(1648)
                self.header_size = BOOT_SIZES[self.version]
            else:
                # v3/v4 的 boot 头重新排布过，字段比 v0-v2 少很多：
                #   magic[8] 0 / kernel_size 8 / ramdisk_size 12 / os_version 16
                #   header_size 20 / reserved[4] 24..40 / header_version 40
                #   cmdline[1536] 44  -> v3 头长 1580
                #   v4 追加 signature_size 1580 -> 头长 1584
                # 这两个版本**没有 page_size 字段**，规范固定按 4096 对齐。
                self.page = 4096
                self.kernel_size = self.u32(8)
                self.ramdisk_size = self.u32(12)
                self.second_size = 0
                self.recovery_dtbo_size = 0
                self.dtb_size = 0
                self.cmdline = cstr(self.blob[44:44 + 1536])
                self.extra_cmdline = ""
                declared = self.u32(20)
                if declared not in BOOT_SIZES.values() or declared == 0:
                    die("v%d 的 header_size 字段可疑：%d" % (self.version, declared))
                self.header_size = declared
        else:
            # vendor_boot v3/v4 的字段位置（与 boot 的 v1/v2 完全不同）：
            #   magic[8] 0 / header_version 8 / page_size 12 / kernel_addr 16
            #   ramdisk_addr 20 / vendor_ramdisk_size 24 / cmdline[2048] 28
            #   tags_addr 2076 / name[16] 2080 / header_size 2096 / dtb_size 2100
            #   dtb_addr 2104(u64) -> v3 头长 2112
            #   v4 追加 table_size 2112 / entry_num 2116 / entry_size 2120
            #   bootconfig_size 2124 -> v4 头长 2128
            self.version = self.u32(8)
            self.page = self.u32(12)
            if self.version not in (3, 4):
                die("vendor_boot header v%d 不支持（只认 v3/v4）" % self.version)
            self.vendor_ramdisk_size = self.u32(24)
            self.cmdline = cstr(self.blob[28:28 + 2048])
            self.dtb_size = self.u32(2100)
            if self.version == 4:
                self.vendor_ramdisk_table_size = self.u32(2112)
                self.vendor_ramdisk_table_entry_num = self.u32(2116)
                self.vendor_ramdisk_table_entry_size = self.u32(2120)
                self.vendor_bootconfig_size = self.u32(2124)
            else:
                self.vendor_ramdisk_table_size = 0
                self.vendor_ramdisk_table_entry_num = 0
                self.vendor_ramdisk_table_entry_size = 0
                self.vendor_bootconfig_size = 0
            self.header_size = VENDOR_SIZES[self.version]

    # ---------------------------------------------------------------- 段

    def segments(self):
        """[(name, offset, size)] —— offset 是文件内绝对偏移。"""
        out = []
        page = self.page
        if self.kind == "boot":
            off = align_up(self.header_size, page)
            for size, name in ((self.kernel_size, "kernel"),
                               (self.ramdisk_size, "ramdisk")):
                out.append((name, off, size))
                off += align_up(size, page)
            out.append(("second", off, self.second_size))
            off += align_up(self.second_size, page)
            out.append(("recovery_dtbo", off, self.recovery_dtbo_size))
            off += align_up(self.recovery_dtbo_size, page)
            out.append(("dtb", off, self.dtb_size))
        else:
            off = align_up(self.header_size, page)
            out.append(("vendor_ramdisk", off, self.vendor_ramdisk_size))
            off += align_up(self.vendor_ramdisk_size, page)
            out.append(("dtb", off, self.dtb_size))
            off += align_up(self.dtb_size, page)
            out.append(("vendor_ramdisk_table", off, self.vendor_ramdisk_table_size))
            off += align_up(self.vendor_ramdisk_table_size, page)
            out.append(("bootconfig", off, self.vendor_bootconfig_size))
        return [s for s in out if s[2] > 0]

    def slice(self, off, size):
        if off + size > self.size:
            die("段越界：偏移 %d + 长度 %d > 文件 %d（镜像被截断）"
                % (off, size, self.size))
        return self.blob[off:off + size]

    def ramdisk_table_entries(self):
        """vendor_boot v4 的片段表：[(type, name, offset, size)]"""
        if self.kind != "vendor_boot" or self.version < 4:
            return []
        seg = dict((n, (o, s)) for n, o, s in self.segments())
        if "vendor_ramdisk_table" not in seg:
            return []
        toff, tsize = seg["vendor_ramdisk_table"]
        raw = self.slice(toff, tsize)
        esz = self.vendor_ramdisk_table_entry_size or 108
        out = []
        for i in range(self.vendor_ramdisk_table_entry_num):
            base = i * esz
            if base + 64 > len(raw):
                break
            size = struct.unpack_from("<I", raw, base)[0]
            voff = struct.unpack_from("<I", raw, base + 4)[0]
            rtype = struct.unpack_from("<I", raw, base + 8)[0]
            name = cstr(raw[base + 12:base + 12 + 32])
            out.append((rtype, name, voff, size))
        return out


def fmt_names(rt):
    return {0: "platform", 1: "recovery", 2: "dlkm"}.get(rt, "type%d" % rt)


def do_info(path):
    img = Image(path)
    print("文件      : %s" % path)
    print("大小      : %d 字节（%.1f MiB）" % (img.size, img.size / 1048576))
    print("类型      : %s" % ("boot" if img.kind == "boot" else "vendor_boot"))
    print("header    : v%d，header_size=%d，page_size=%d"
          % (img.version, img.header_size, img.page))
    if img.kind == "boot":
        print("cmdline   : %s" % (img.cmdline or "(空)"))
        if img.extra_cmdline:
            print("extra     : %s" % img.extra_cmdline)
    else:
        print("cmdline   : %s" % (img.cmdline or "(空)"))
    print("分段：")
    for name, off, size in img.segments():
        print("  %-20s 偏移 %10d  长度 %10d" % (name, off, size))
    ents = img.ramdisk_table_entries()
    if ents:
        print("vendor_ramdisk 片段表（%d 条）：" % len(ents))
        for rtype, name, voff, size in ents:
            print("  %-10s %-24s 段内偏移 %8d  长度 %9d"
                  % (fmt_names(rtype), name or "(无名)", voff, size))
    return img


def _sniff(data):
    head = data[:8]
    if head[:2] == b"\x1f\x8b":
        return "gzip"
    if head[:4] == b"\x04\x22\x4d\x18":
        return "lz4"
    if head[:4] == b"\x02\x21\x4c\x18":
        return "lz4legacy"
    if head[:6] == b"\xfd7zXZ\x00":
        return "xz"
    if head[:4] == b"\x28\xb5\x2f\xfd":
        return "zstd"
    if head[:6] in (b"070701", b"070702", b"070707"):
        return "cpio"
    return "unknown"


def do_split(path, outdir):
    img = Image(path)
    os.makedirs(outdir, exist_ok=True)
    segs = dict((n, (o, s)) for n, o, s in img.segments())
    wrote = []
    for name, off, size in img.segments():
        data = img.slice(off, size)
        ext = _sniff(data)
        out_name = "%s.%s" % (name, ext) if ext not in ("unknown", "cpio") else name
        with open(os.path.join(outdir, out_name), "wb") as f:
            f.write(data)
        wrote.append((out_name, size, ext))

    # vendor_boot v4 的片段表：把 vendor_ramdisk 按表切成片段文件
    ents = img.ramdisk_table_entries()
    if ents and "vendor_ramdisk" in segs:
        vdata = img.slice(*segs["vendor_ramdisk"])
        for i, (rtype, rname, voff, size) in enumerate(ents):
            piece = vdata[voff:voff + size]
            ext = _sniff(piece)
            fn = "vendor_ramdisk_%02d_%s_%s" % (i, fmt_names(rtype),
                                                (rname or "noname").replace("/", "_"))
            if ext not in ("unknown", "cpio"):
                fn += "." + ext
            with open(os.path.join(outdir, fn), "wb") as f:
                f.write(piece)
            wrote.append((fn, size, ext))

    print("拆包完成，%d 个文件 -> %s" % (len(wrote), outdir))
    for fn, size, ext in wrote:
        print("  %-42s %10d 字节  容器=%s" % (fn, size, ext))


def do_ramdisk(path, out):
    """按优先级挑出最可能是 recovery ramdisk 的那一段，原样写出。"""
    img = Image(path)
    segs = dict((n, (o, s)) for n, o, s in img.segments())
    pick = None
    ents = img.ramdisk_table_entries()
    if ents:
        for rtype, rname, voff, size in ents:
            if rtype == 1:                     # VENDOR_RAMDISK_TYPE_RECOVERY
                base = img.slice(*segs["vendor_ramdisk"])
                pick = ("vendor_ramdisk[recovery]", base[voff:voff + size])
                break
    if pick is None and "ramdisk" in segs:
        pick = ("ramdisk", img.slice(*segs["ramdisk"]))
    if pick is None and "vendor_ramdisk" in segs:
        pick = ("vendor_ramdisk", img.slice(*segs["vendor_ramdisk"]))
    if pick is None:
        die("这个镜像里没有 ramdisk 段")
    name, data = pick
    with open(out, "wb") as f:
        f.write(data)
    print("取出 %s：%d 字节（容器 %s）-> %s"
          % (name, len(data), _sniff(data), out))


def main():
    if len(sys.argv) < 3:
        die("用法：bootimg.py {info|split|ramdisk} <img> [参数]")
    cmd = sys.argv[1]
    if cmd == "info":
        do_info(sys.argv[2])
    elif cmd == "split":
        if len(sys.argv) != 4:
            die("用法：bootimg.py split <img> <outdir>")
        do_split(sys.argv[2], sys.argv[3])
    elif cmd == "ramdisk":
        if len(sys.argv) != 4:
            die("用法：bootimg.py ramdisk <img> <out.ramdisk>")
        do_ramdisk(sys.argv[2], sys.argv[3])
    else:
        die("未知子命令：%s" % cmd)


if __name__ == "__main__":
    main()
