#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""rdtool.py -- recovery ramdisk 解包 / 重打包工具（纯 Python，无构建依赖）

用法：
    py -3 tools/recovery-port/rdtool.py info   <img> [--list]
    py -3 tools/recovery-port/rdtool.py unpack <img> <outdir>
    py -3 tools/recovery-port/rdtool.py pack   <indir> <outimg> [--format gzip|lz4|xz|zstd|none]
    py -3 tools/recovery-port/rdtool.py cpio2img <cpio> <outimg> [--format ...]
    py -3 tools/recovery-port/rdtool.py img2cpio <img> <out.cpio>

设计要点（为什么不能像 Linux 上那样直接 chmod + ln -s）：

  * Windows 上 chmod 是空操作、ln -s 报 EPERM。每个条目的 mode / uid / gid /
    nlink / ino 以及软链目标全部记在 <outdir>/.cpio-manifest.json 里，重打包时
    一律从清单还原，不依赖磁盘状态。
  * cpio newc 的硬链接语义是「同 ino + 同 nlink，只有第一个带数据，其余 size=0」。
    解包时按 ino 分组，重打包时同一组只有首个成员写数据。
  * newc 头部 110 字节，110 % 4 == 2，所以名字之后的填充必须按 pad4(110 + namesize)
    计算；写成 pad4(namesize) 会错 2 字节，且从第 2 个条目起全部错位。
  * gzip 输出固定 mtime=0 且不写文件名，保证同输入同输出、可复现。

支持的容器格式：裸 cpio / gzip / xz / bzip2 / lz4(frame) / zstd
支持的 cpio 格式：newc(070701) / crc(070702) / odc(070707)；写出恒为 newc。
"""

import argparse
import bz2
import gzip
import json
import lzma
import os
import sys

sys.stdout.reconfigure(errors="replace")
sys.stderr.reconfigure(errors="replace")

MANIFEST = ".cpio-manifest.json"
TRAILER = "TRAILER!!!"
NEWC_MAGIC = b"070701"
CRC_MAGIC = b"070702"
ODC_MAGIC = b"070707"

CONTAINER_MAGICS = (
    (b"\x1f\x8b", "gzip"),
    (b"\xfd7zXZ\x00", "xz"),
    (b"\x04\x22\x4d\x18", "lz4"),
    (b"\x02\x21\x4c\x18", "lz4legacy"),
    (b"\x28\xb5\x2f\xfd", "zstd"),
    (b"\x42\x5a\x68", "bzip2"),
)


# ---------------------------------------------------------------- 容器层

def detect_container(data):
    for magic, name in CONTAINER_MAGICS:
        if data.startswith(magic):
            return name
    if data[:6] in (NEWC_MAGIC, CRC_MAGIC, ODC_MAGIC):
        return "cpio"
    return "unknown"


def _lz4_decompress(data):
    try:
        import lz4.frame
    except ImportError:
        raise SystemExit("需要 lz4 模块：py -3 -m pip install lz4")
    return lz4.frame.decompress(data)


def _lz4legacy_decompress(data):
    """Android 老的 lz4 -l 格式：magic(4) + 反复 [块长度(4,LE) + LZ4 块]。

    块本身不带原始长度，只能按 LZ4 最大压缩比 255 逐级试探原始长度上限。
    """
    try:
        import lz4.block
    except ImportError:
        raise SystemExit("需要 lz4 模块：py -3 -m pip install lz4")
    out = bytearray()
    off = 4
    while off + 4 <= len(data):
        n = int.from_bytes(data[off:off + 4], "little")
        off += 4
        if n == 0 or off + n > len(data):
            break
        block = data[off:off + n]
        off += n
        for cap in (n * 255, n * 64, n * 8, n * 2, n):
            try:
                out += lz4.block.decompress(block, uncompressed_size=cap)
                break
            except Exception:
                continue
        else:
            raise SystemExit("lz4 legacy 块解码失败（块长 %d）" % n)
    return bytes(out)


def _zstd_decompress(data):
    try:
        import zstandard
    except ImportError:
        raise SystemExit("需要 zstandard 模块：py -3 -m pip install zstandard")
    dctx = zstandard.ZstdDecompressor()
    return dctx.stream_reader(data).read()


def unpack_container(data):
    fmt = detect_container(data)
    if fmt == "cpio":
        return fmt, data
    if fmt == "gzip":
        return fmt, gzip.decompress(data)
    if fmt == "xz":
        return fmt, lzma.decompress(data)
    if fmt == "bzip2":
        return fmt, bz2.decompress(data)
    if fmt == "lz4":
        return fmt, _lz4_decompress(data)
    if fmt == "lz4legacy":
        return fmt, _lz4legacy_decompress(data)
    if fmt == "zstd":
        return fmt, _zstd_decompress(data)
    raise SystemExit("认不出的容器格式（头 16 字节：%s）" % data[:16].hex())


def pack_container(raw, fmt):
    if fmt == "none":
        return raw
    if fmt == "gzip":
        return gzip.compress(raw, compresslevel=9, mtime=0)
    if fmt == "xz":
        return lzma.compress(raw, preset=6)
    if fmt == "lz4":
        import lz4.frame
        return lz4.frame.compress(raw, compression_level=9,
                                  content_checksum=False,
                                  block_linked=True,
                                  store_size=True)
    if fmt == "zstd":
        import zstandard
        return zstandard.ZstdCompressor(level=19).compress(raw)
    raise SystemExit("不支持的输出格式：%s" % fmt)


# ---------------------------------------------------------------- cpio 层

def pad4(n):
    return (-n) % 4


def parse_cpio(raw):
    """返回 [{name, mode, uid, gid, nlink, ino, mtime, devmajor, devminor, data}]"""
    out = []
    off = 0
    total = len(raw)
    while off + 6 <= total:
        magic = raw[off:off + 6]
        if magic in (NEWC_MAGIC, CRC_MAGIC):
            if off + 110 > total:
                raise SystemExit("newc 头部越界，offset=%d" % off)
            f = [int(raw[off + 6 + 8 * i: off + 14 + 8 * i], 16) for i in range(13)]
            ino, mode, uid, gid, nlink = f[0], f[1], f[2], f[3], f[4]
            mtime, size = f[5], f[6]
            devmajor, devminor, namesize = f[9], f[10], f[11]
            name_start = off + 110
            name_end = name_start + namesize
            name = raw[name_start:name_end - 1].decode("utf-8", "replace")
            # 110 % 4 == 2：必须按 (110 + namesize) 对齐，不能按 namesize。
            off = name_end + pad4(110 + namesize)
            data = raw[off:off + size]
            off += size + pad4(size)
        elif magic == ODC_MAGIC:
            if off + 76 > total:
                raise SystemExit("odc 头部越界，offset=%d" % off)
            s = raw[off:off + 76]
            ino = int(s[6:12], 8)
            mode = int(s[12:18], 8)
            uid = int(s[18:24], 8)
            gid = int(s[24:30], 8)
            nlink = int(s[30:36], 8)
            mtime = int(s[48:59], 8)
            namesize = int(s[59:65], 8)
            size = int(s[65:76], 8)
            devmajor = devminor = 0
            name_start = off + 76
            name_end = name_start + namesize
            name = raw[name_start:name_end - 1].decode("utf-8", "replace")
            off = name_end
            data = raw[off:off + size]
            off += size
        else:
            raise SystemExit("offset=%d 处不是 cpio 魔数（%s）" % (off, magic))
        if name == TRAILER:
            break
        out.append({
            "name": name, "mode": mode, "uid": uid, "gid": gid,
            "nlink": nlink, "ino": ino, "mtime": mtime,
            "devmajor": devmajor, "devminor": devminor, "data": data,
        })
    return out


def build_cpio(entries):
    """entries 元素同 parse_cpio 的输出（data 可为 bytes）。"""
    buf = bytearray()
    seq = 1
    for e in entries:
        name = e["name"].encode() + b"\x00"
        data = e.get("data") or b""
        fields = [
            (e.get("ino") or seq) & 0xFFFFFFFF,
            e["mode"] & 0xFFFFFFFF,
            e.get("uid", 0) & 0xFFFFFFFF,
            e.get("gid", 0) & 0xFFFFFFFF,
            e.get("nlink", 1) & 0xFFFFFFFF,
            e.get("mtime", 0) & 0xFFFFFFFF,
            len(data) & 0xFFFFFFFF,
            0, 0,
            e.get("devmajor", 0) & 0xFFFFFFFF,
            e.get("devminor", 0) & 0xFFFFFFFF,
            len(name) & 0xFFFFFFFF,
            0,
        ]
        head = NEWC_MAGIC + b"".join(b"%08X" % v for v in fields) + name
        assert len(head) == 110 + len(name), (len(head), name)
        buf += head + b"\x00" * pad4(len(head))
        buf += data + b"\x00" * pad4(len(data))
        seq += 1
    tname = TRAILER.encode() + b"\x00"
    tf = [seq, 0, 0, 0, 1, 0, 0, 0, 0, 0, 0, len(tname), 0]
    head = NEWC_MAGIC + b"".join(b"%08X" % v for v in tf) + tname
    buf += head + b"\x00" * pad4(len(head))
    return bytes(buf)


# ---------------------------------------------------------------- 磁盘层

S_IFMT = 0o170000
S_IFDIR = 0o040000
S_IFREG = 0o100000
S_IFLNK = 0o120000


def safe_rel(name):
    rel = name.lstrip("/")
    rel = rel.replace("\\", "/")
    parts = [p for p in rel.split("/") if p not in ("", ".", "..")]
    return "/".join(parts)


def do_info(img):
    with open(img, "rb") as f:
        blob = f.read()
    fmt, raw = unpack_container(blob)
    ents = parse_cpio(raw)
    print("文件        : %s" % img)
    print("容器        : %s（%d 字节）" % (fmt, len(blob)))
    print("cpio 原始   : %d 字节" % len(raw))
    print("条目        : %d" % len(ents))
    kinds = {"dir": 0, "reg": 0, "lnk": 0, "other": 0}
    total = 0
    for e in ents:
        t = e["mode"] & S_IFMT
        if t == S_IFDIR:
            kinds["dir"] += 1
        elif t == S_IFREG:
            kinds["reg"] += 1
            total += len(e["data"])
        elif t == S_IFLNK:
            kinds["lnk"] += 1
        else:
            kinds["other"] += 1
    print("目录/文件/软链/其它: %d / %d / %d / %d"
          % (kinds["dir"], kinds["reg"], kinds["lnk"], kinds["other"]))
    print("文件数据合计: %d 字节（%.1f MiB）" % (total, total / 1048576))
    watch = ("init", "system/bin/recovery", "system/bin/init", "sbin/recovery",
             "twres/ui.xml", "system/etc/twrp.fstab", "system/etc/recovery.fstab",
             "system/etc/twrp.flags", "prop.default", "default.prop")
    names = {e["name"].lstrip("/"): e for e in ents}
    print("关键条目：")
    for w in watch:
        e = names.get(w)
        if e is None:
            print("  %-28s 缺" % w)
        else:
            print("  %-28s %7d 字节  mode=%o" % (w, len(e["data"]), e["mode"]))
    return fmt, raw, ents


def do_unpack(img, outdir):
    fmt, raw, ents = unpack_container_and_parse(img)
    os.makedirs(outdir, exist_ok=True)
    manifest = []
    for e in ents:
        rel = safe_rel(e["name"])
        kind = e["mode"] & S_IFMT
        rec = {
            "name": e["name"],
            "rel": rel,
            "mode": e["mode"],
            "uid": e["uid"],
            "gid": e["gid"],
            "nlink": e["nlink"],
            "ino": e["ino"],
            "mtime": e["mtime"],
            "devmajor": e["devmajor"],
            "devminor": e["devminor"],
            "kind": "dir" if kind == S_IFDIR else
                    "symlink" if kind == S_IFLNK else
                    "file" if kind == S_IFREG else "special",
        }
        path = os.path.join(outdir, rel) if rel else outdir
        if rec["kind"] == "dir":
            os.makedirs(path, exist_ok=True)
        elif rec["kind"] == "symlink":
            rec["target"] = e["data"].decode("utf-8", "replace")
            _try_symlink(rec["target"], path)
        elif rec["kind"] == "file":
            os.makedirs(os.path.dirname(path) or outdir, exist_ok=True)
            with open(path, "wb") as f:
                f.write(e["data"])
        else:
            rec["rdev"] = "%d:%d" % (e["devmajor"], e["devminor"])
        manifest.append(rec)
    with open(os.path.join(outdir, MANIFEST), "w", encoding="utf-8") as f:
        json.dump({"container": fmt, "entries": manifest}, f,
                  ensure_ascii=False, indent=1)
    print("解包完成：%d 条目 -> %s（容器 %s）" % (len(manifest), outdir, fmt))
    return manifest


def _try_symlink(target, path):
    os.makedirs(os.path.dirname(path) or ".", exist_ok=True)
    try:
        if os.path.lexists(path):
            os.unlink(path)
        os.symlink(target, path)
    except (OSError, NotImplementedError):
        # Windows 无权限建软链：留一个 .__link 文本，重打包以清单为准。
        with open(path + ".__link", "w", encoding="utf-8") as f:
            f.write(target)


def unpack_container_and_parse(img):
    with open(img, "rb") as f:
        blob = f.read()
    fmt, raw = unpack_container(blob)
    return fmt, raw, parse_cpio(raw)


def do_pack(indir, outimg, fmt_out):
    mpath = os.path.join(indir, MANIFEST)
    if not os.path.exists(mpath):
        raise SystemExit("%s 里没有 %s，先 unpack" % (indir, MANIFEST))
    with open(mpath, encoding="utf-8") as f:
        man = json.load(f)
    pairs = []          # (original_name, entry_without_data)
    for rec in man["entries"]:
        e = {k: rec[k] for k in ("mode", "uid", "gid", "nlink", "ino",
                                 "mtime", "devmajor", "devminor")}
        e["name"] = rec["name"]
        pairs.append((rec, e))

    # 同 ino 且 nlink > 1 的组：只有第一个成员带数据。
    # 清单里记着、但磁盘上已被删掉的条目（移植流程会删母本专属文件）
    # 必须一并跳过，否则打出来的镜像会把删掉的文件又装回去。
    seen_ino = set()
    entries = []
    dropped = 0
    for rec, e in pairs:
        kind = rec["kind"]
        path = os.path.join(indir, rec["rel"])
        if kind == "dir":
            if not os.path.isdir(path):
                dropped += 1
                continue
            e["data"] = b""
        elif kind == "symlink":
            if not (os.path.lexists(path) or os.path.exists(path + ".__link")):
                dropped += 1
                continue
            e["data"] = rec["target"].encode()
        elif kind == "file":
            if not os.path.exists(path):
                dropped += 1
                continue
            key = (rec["ino"], rec["nlink"])
            if rec["nlink"] > 1 and key in seen_ino:
                e["data"] = b""
            else:
                seen_ino.add(key)
                with open(path, "rb") as f:
                    e["data"] = f.read()
        else:
            e["data"] = b""
        entries.append(e)
    if dropped:
        print("    清单里有 %d 条已在磁盘上删掉，跳过" % dropped)

    # 反方向：移植流程会**新建**文件（twrp.fstab、init.recovery.<代号>.rc …），
    # 这些不在母本清单里。不补进来的话，打出的镜像看着正常，实际缺分区表、
    # 缺设备 rc，一启动就退回母本行为甚至进不了 recovery。
    # 注意大小写：Windows 文件系统不区分大小写，母本里
    # system/etc/terminfo/A/a210 与 .../a/a210 这类同名不同大小写的条目
    # 解包到磁盘后会合并成一份。若这里按精确字符串比对，它们会被当成
    # 「磁盘有、清单无」的新文件再打一遍，导致镜像里同一份 terminfo
    # 出现两次（条目数虚涨、体积变大）。故用 lower() 比对跳过。
    known = {rec["rel"] for rec in man["entries"]}
    known_lower = {r.lower() for r in known}
    added = 0
    for root, dirs, files in os.walk(indir):
        dirs.sort()
        # 目录也要补：探针在 indir 里建了 /gk3esp、/gk3diag
        # 这类空目录作挂载点，只扫 files 会漏掉它们，
        # init 的 mount 内建命令不会自己 mkdir，挂载就会失败。
        # 只补空目录（没有任何子项）。非空目录在 cpio 里本来就会有
        # 条目，若按磁盘再补一遍反而会把母本里没有的中间层补进来。
        if root != indir and not dirs and not files:
            rel_dir = os.path.relpath(root, indir).replace("\\", "/")
            if not (rel_dir in known or rel_dir.lower() in known_lower):
                st = os.stat(root)
                entries.append({"name": rel_dir, "mode": 0o040755,
                                "uid": st.st_uid, "gid": st.st_gid,
                                "nlink": 2, "ino": 0, "mtime": 0,
                                "devmajor": 0, "devminor": 0, "data": b""})
                known.add(rel_dir)
                added += 1
        for fn in sorted(files):
            if fn == MANIFEST or fn.endswith(".__link"):
                continue
            full = os.path.join(root, fn)
            rel = os.path.relpath(full, indir).replace("\\", "/")
            if rel in known or rel.lower() in known_lower:
                continue
            name = "/" + rel
            st = os.stat(full)
            # Windows 的 stat 恒给 0666，直接沿用会让 ramdisk 里的
            # twrp.fstab / init.recovery.gaokun3.rc 变成全局可写。
            # 新增条目一律按 0644 落地（都是配置文本）。
            with open(full, "rb") as _f:
                _head = _f.read(4)
            mode = 0o100755 if _head == b"\x7fELF" else 0o100644
            e = {"name": name, "mode": mode, "uid": st.st_uid,
                 "gid": st.st_gid, "nlink": 1, "ino": 0, "mtime": 0,
                 "devmajor": 0, "devminor": 0}
            with open(full, "rb") as f:
                e["data"] = f.read()
            entries.append(e)
            known.add(rel)
            added += 1
    if added:
        print("    磁盘上新增了 %d 个清单里没有的条目，一并打包" % added)

    # 父目录必须先于子项：按路径段数稳定排序。
    order = sorted(range(len(entries)),
                   key=lambda i: (entries[i]["name"].count("/"), i))
    entries = [entries[i] for i in order]

    raw = build_cpio(entries)
    blob = pack_container(raw, fmt_out)
    with open(outimg, "wb") as f:
        f.write(blob)
    print("打包完成：%d 条目 -> %s（容器 %s，%d 字节；cpio %d 字节）"
          % (len(entries), outimg, fmt_out, len(blob), len(raw)))
    return len(blob)


def do_cpio2img(cpio_path, outimg, fmt_out):
    with open(cpio_path, "rb") as f:
        raw = f.read()
    blob = pack_container(raw, fmt_out)
    with open(outimg, "wb") as f:
        f.write(blob)
    print("%d 字节 cpio -> %s（%s，%d 字节）"
          % (len(raw), outimg, fmt_out, len(blob)))


def do_img2cpio(img, out_cpio):
    fmt, raw, _ = unpack_container_and_parse(img)
    with open(out_cpio, "wb") as f:
        f.write(raw)
    print("%s（%s）-> %s，cpio %d 字节" % (img, fmt, out_cpio, len(raw)))


def main():
    ap = argparse.ArgumentParser(description="recovery ramdisk 解包/重打包")
    sub = ap.add_subparsers(dest="cmd", required=True)

    p = sub.add_parser("info")
    p.add_argument("img")
    p.add_argument("--list", action="store_true")

    p = sub.add_parser("unpack")
    p.add_argument("img")
    p.add_argument("outdir")

    p = sub.add_parser("pack")
    p.add_argument("indir")
    p.add_argument("outimg")
    p.add_argument("--format", default="gzip",
                   choices=["gzip", "lz4", "xz", "zstd", "none"])

    p = sub.add_parser("cpio2img")
    p.add_argument("cpio")
    p.add_argument("outimg")
    p.add_argument("--format", default="gzip",
                   choices=["gzip", "lz4", "xz", "zstd", "none"])

    p = sub.add_parser("img2cpio")
    p.add_argument("img")
    p.add_argument("out_cpio")

    a = ap.parse_args()
    if a.cmd == "info":
        _, _, ents = do_info(a.img)
        if a.list:
            for e in ents:
                print("%07o %8d %s" % (e["mode"], len(e["data"]), e["name"]))
    elif a.cmd == "unpack":
        do_unpack(a.img, a.outdir)
    elif a.cmd == "pack":
        do_pack(a.indir, a.outimg, a.format)
    elif a.cmd == "cpio2img":
        do_cpio2img(a.cpio, a.outimg, a.format)
    elif a.cmd == "img2cpio":
        do_img2cpio(a.img, a.out_cpio)


if __name__ == "__main__":
    main()
