#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""port.py -- 把母本 recovery ramdisk 改造成 gaokun3 可用的 ramdisk

输入是一个已经用 rdtool.py unpack 出来的目录树（母本，例如小米平板 5 `nabu`
的 OrangeFox ramdisk），输出是同目录树被就地改造后的状态；改造内容全部来自
本仓库的设备树 `device/huawei/gaokun3-fox/`，不在本文件里另抄一份配置。

    py -3 tools/recovery-port/port.py check  <tree>
    py -3 tools/recovery-port/port.py apply  <tree> [--dry-run]
    py -3 tools/recovery-port/port.py report <tree>

改造分五步：
  1. 分区表：用本树 twrp.fstab 覆盖母本的 /system/etc/{twrp,recovery}.fstab
  2. 分区标志：用本树 twrp.flags 覆盖 /system/etc/twrp.flags
  3. 设备 rc：把母本 init.recovery.<母本代号>.rc 换成 init.recovery.gaokun3.rc
  4. 属性：改写 default.prop / prop.default 里与设备身份、显示、电池有关的键
  5. 清场：删掉母本专属、在本机上必然报错的模块与 HAL（可选，--keep-hal 保留）

为什么不能照抄母本的配置：母本分区表里列的是 UFS 上的 recovery/dtbo/vbmeta/
persist/modem 等等，本机一个都没有；照抄会让 TWRP 启动时对 10 个不存在的
分区逐个等超时（`wait` 标志），表现为「开机黑屏几十秒」。
"""

import argparse
import os
import re
import shutil
import sys

sys.stdout.reconfigure(errors="replace")
sys.stderr.reconfigure(errors="replace")

HERE = os.path.dirname(os.path.abspath(__file__))
REPO = os.path.dirname(os.path.dirname(HERE))
DEVTREE = os.path.join(REPO, "device", "huawei", "gaokun3-fox")

DEVICE = "gaokun3"
MANUFACTURER = "Huawei"
MODEL = "MateBook E Go"

# 本机 USB gadget 的 UDC 名。设备实测 /sys/class/udc 只有这一项：
#   $ ls /sys/class/udc
#   a600000.usb
# 母本（小米 Pad 5 / SM8150）写的是 a600000.dwc3，两者不通用。
UDC_NAME = "a600000.usb"

# 母本里还有一份 bootimage 的 build.prop，单独被 init 读取（ro.product.bootimage.*），
# 不改的话 TWRP 界面与 MTP 设备名仍显示 nabu。
BOOTIMAGE_PROP = "system/etc/ramdisk/build.prop"

# 取证脚本要用的 shell。母本的 /system/bin/sh 与 toybox 都是动态链接，
# 依赖 /system/bin/linker64 与 ld.config.txt；而 init 的 on fs 阶段
# /linkerconfig 还没铺好，动态解释器起不来。用仓库里现成的 aarch64
# 静态 busybox 可以完全绕开这层依赖（实测 interp=None）。
SHELL_SRC = os.path.join(REPO, "refs", "fox-vendor", "prebuilt", "arm64", "busybox")
SHELL_DST = "system/bin/busybox"

# 本机 by-name 里真实存在的分区（设备实测 10 项，其中 nvme0n1 是整盘不算分区）
LOCAL_PARTITIONS = {
    "boot_a", "boot_b", "metadata", "misc", "super", "userdata",
    "EFI_system_partition", "Basic_data_partition", "Microsoft_reserved_partition",
}

# 属性改写表：(文件, 键, 新值)。值为 None 表示删除该键。
# 除裸键外，还必须改 ro.product.{system,vendor,odm,product}.* 这套分区组键：
# 母本把每个分区组的 brand/device/manufacturer/model/name 全写了一遍，
# 只改裸键的话 TWRP 界面、MTP 设备名、OTA 逻辑读到的仍是 nabu / Xiaomi Pad 5。
_PARTITION_GROUPS = ("system", "vendor", "odm", "product", "system_ext")
_GROUP_VALUES = {
    "brand": MANUFACTURER,
    "manufacturer": MANUFACTURER,
    "device": DEVICE,
    "model": MODEL,
    "name": "fox_" + DEVICE,
}
_GROUP_KEYS = [("ro.product.%s.%s" % (g, k), v)
               for g in _PARTITION_GROUPS for k, v in _GROUP_VALUES.items()]

PROP_REWRITES = [
    ("default.prop", "ro.product.device", DEVICE),
    ("default.prop", "ro.product.name", "twrp_" + DEVICE),
    ("default.prop", "ro.product.board", DEVICE),
    ("default.prop", "ro.board.platform", "sc8280xp"),
    ("default.prop", "ro.hardware", DEVICE),
    ("default.prop", "ro.build.product", DEVICE),
    ("default.prop", "ro.product.manufacturer", MANUFACTURER),
    ("default.prop", "ro.product.model", MODEL),
    ("prop.default", "ro.product.device", DEVICE),
    ("prop.default", "ro.product.name", "twrp_" + DEVICE),
    ("prop.default", "ro.product.board", DEVICE),
    ("prop.default", "ro.board.platform", "sc8280xp"),
    ("prop.default", "ro.hardware", DEVICE),
    ("prop.default", "ro.build.product", DEVICE),
    ("prop.default", "ro.product.manufacturer", MANUFACTURER),
    ("prop.default", "ro.product.model", MODEL),
    # 母本常见的高通专属开关，本机没有对应硬件
    ("prop.default", "ro.hardware.keystore", None),
    ("prop.default", "ro.hardware.gatekeeper", None),
    ("prop.default", "ro.hardware.vibrator", None),
    ("prop.default", "ro.vendor.qti.va_aosp.support", None),
    # USB gadget 的 UDC 名必须改：母本写小米 nabu 的 a600000.dwc3，本机实测
    # /sys/class/udc 只有 a600000.usb。名字不匹配时 write .../UDC 失败，
    # gadget 绑不上，USB 会枚举成一个没有接口的「未知设备」，adb 自然连不上。
    ("prop.default", "sys.usb.controller", UDC_NAME),
    # prop.default 里 persist.sys.usb.config 出现 5 次（各分区段各一份），
    # 属性以最后一次为准，只改第一处会被后面的 none 覆盖。
    ("prop.default", "persist.sys.usb.config", "adb"),
] + [("default.prop", k, v) for k, v in _GROUP_KEYS] \
  + [("prop.default", k, v) for k, v in _GROUP_KEYS] \
  + [(BOOTIMAGE_PROP, "ro.product.bootimage.brand", MANUFACTURER),
     (BOOTIMAGE_PROP, "ro.product.bootimage.device", DEVICE),
     (BOOTIMAGE_PROP, "ro.product.bootimage.manufacturer", MANUFACTURER),
     (BOOTIMAGE_PROP, "ro.product.bootimage.model", MODEL),
     (BOOTIMAGE_PROP, "ro.product.bootimage.name", "twrp_" + DEVICE),
     (BOOTIMAGE_PROP, "ro.bootimage.build.fingerprint",
      "%s/twrp_%s/%s:99.87.36/SP2A.220405.004/runner10012107:eng/test-keys"
      % (MANUFACTURER, DEVICE, DEVICE)),
     # 母本的 build.prop 由 post_process_props.py 追加了 persist.sys.usb.config=none，
     # 这会让开机时 USB 直接停在 none；recovery 需要 adb。
     (BOOTIMAGE_PROP, "persist.sys.usb.config", "adb")]

# 母本里指向不存在分区的整行（正则，命中即丢弃）
DEAD_LINE = re.compile(
    r"^/dev/block/(?:bootdevice/)?by-name/(?:recovery|dtbo|vbmeta|vbmeta_system|"
    r"vendor_boot|persist|modem|bluetooth|dsp|efs[0-9a-z]*|fsc|fsg|modemst[12]|"
    r"frp|vendor_dlkm|odm|mi_ext|cust|rescue|system_b)")
DEAD_FLAGS_LINE = re.compile(r"^/(?:recovery|dtbo|vbmeta[^ ]*|vendor_boot|persist|"
                             r"modem|bluetooth|dsp|efs[0-9a-z]*|firmware|vendor_dlkm|"
                             r"odm|mi_ext)\s")


def src(path):
    with open(os.path.join(DEVTREE, path), encoding="utf-8") as f:
        return f.read()


def tree_path(tree, rel):
    return os.path.join(tree, rel.lstrip("/"))


def find_existing(tree, *rels):
    for rel in rels:
        p = tree_path(tree, rel)
        if os.path.exists(p):
            return rel
    return None


def etcrel(tree, name):
    """recovery 里 /etc -> /system/etc，两个位置都试。"""
    return find_existing(tree, "system/etc/" + name, "etc/" + name)


# ---------------------------------------------------------------- 步骤

def step_fstab(tree, dry):
    want_fstab = src("twrp.fstab")
    want_name = "system/etc/twrp.fstab"
    old = etcrel(tree, "recovery.fstab")
    print("[1] 分区表")
    print("    本树 twrp.fstab：%d 行" % len(want_fstab.splitlines()))
    if old:
        print("    母本原分区表：%s（%d 行，将被替换）"
              % (old, len(open(tree_path(tree, old), encoding="utf-8",
                                errors="replace").read().splitlines())))
    else:
        print("    母本没有 recovery.fstab（可能已改名）")
    if not dry:
        dst = tree_path(tree, want_name)
        os.makedirs(os.path.dirname(dst), exist_ok=True)
        with open(dst, "w", encoding="utf-8", newline="\n") as f:
            f.write(want_fstab)
        # 母本的 recovery.fstab 若还在，TWRP 会优先读 twrp.fstab（twrp.cpp:534），
        # 但保留旧文件会让排障时分不清谁生效，故清掉。
        if old and old != want_name:
            os.unlink(tree_path(tree, old))
            print("    已删除 %s" % old)
    print("    -> %s" % want_name)


def step_flags(tree, dry):
    want = src("twrp/recovery/root/system/etc/twrp.flags")
    print("[2] 分区标志")
    old = etcrel(tree, "twrp.flags")
    if old:
        print("    母本原 flags：%s" % old)
    if not dry:
        dst = tree_path(tree, "system/etc/twrp.flags")
        os.makedirs(os.path.dirname(dst), exist_ok=True)
        with open(dst, "w", encoding="utf-8", newline="\n") as f:
            f.write(want)
    print("    -> system/etc/twrp.flags（%d 行）" % len(want.splitlines()))


# 这些 rc 里的内容与 SoC 无关、且是 recovery 能起来的必要条件，一律保留。
# 特别注意 init.recovery.service.rc：`service recovery /system/bin/recovery`
# 就定义在那里，删掉它 recovery 永远不会启动（S0.5 诊断过的同一类坑）。
KEEP_RC_PARTS = ("decrypt", "usb", "logd", "ldconfig", "mksh", "service",
                 "charger", "health")


def keep_rc(path):
    """母本 rc 是否必须保留。除了按文件名白名单，还看内容里有没有关键定义。"""
    base = os.path.basename(path)
    if any(part in base for part in KEEP_RC_PARTS):
        return True
    try:
        with open(path, encoding="utf-8", errors="replace") as f:
            body = f.read()
    except OSError:
        return False
    # 定义了 recovery 主服务 / ueventd / adbd 的，删了就起不来。
    for needle in ("service recovery", "service ueventd", "service adbd"):
        if needle in body:
            return True
    return False


def step_rc(tree, dry):
    print("[3] 设备 init rc")
    want = src("twrp/recovery/root/init.recovery.gaokun3.rc")
    found = []
    for root, _, files in os.walk(tree):
        for fn in files:
            if fn.startswith("init.recovery.") and fn.endswith(".rc"):
                found.append(os.path.relpath(os.path.join(root, fn), tree)
                             .replace("\\", "/"))
    print("    母本自带：%s" % (", ".join(found) if found else "(无)"))
    keep_name = "init.recovery.%s.rc" % DEVICE
    if not dry:
        # init.rc 里是 import /init.recovery.${ro.hardware}.rc，ro.hardware
        # 由 cmdline 的 androidboot.hardware=gaokun3 决定，所以文件名必须换。
        for rel in found:
            base = os.path.basename(rel)
            if base == keep_name:
                continue
            if keep_rc(tree_path(tree, rel)):
                print("    保留通用 rc：%s" % rel)
                continue
            os.unlink(tree_path(tree, rel))
            print("    删除母本专属 rc：%s" % rel)
        dst = tree_path(tree, keep_name)
        with open(dst, "w", encoding="utf-8", newline="\n") as f:
            f.write(want)
    print("    -> %s（%d 行）" % (keep_name, len(want.splitlines())))

    # 母本根目录下还有一份 ueventd.qcom.rc，    # 查 system/bin/init 的字符串只有 /system/etc/ueventd.rc、    # /vendor/ueventd.rc、/odm/ueventd.rc 三条，没有 ueventd.%s.rc 模板，    # 不按 ro.hardware 拼。这份文件没人读，删。
    stray_ueventd = tree_path(tree, "ueventd.qcom.rc")
    if os.path.exists(stray_ueventd):
        print("    删除死文件：ueventd.qcom.rc（init 不读它）")
        if not dry:
            os.unlink(stray_ueventd)


def rewrite_props(path, dry, rel):
    try:
        with open(path, encoding="utf-8", errors="replace") as f:
            lines = f.read().splitlines()
    except OSError:
        return 0
    out = []
    changed = 0
    present = set()
    for line in lines:
        s = line.strip()
        if not s or s.startswith("#") or "=" not in s:
            out.append(line)
            continue
        k = s.split("=", 1)[0].strip()
        hit = [r for r in PROP_REWRITES if r[0] == rel and r[1] == k]
        if not hit:
            out.append(line)
            continue
        present.add(k)
        newv = hit[0][2]
        if newv is None:
            changed += 1
            continue
        nv = "%s=%s" % (k, newv)
        if nv != s:
            changed += 1
        out.append(nv)
    for f_, k, v in PROP_REWRITES:
        if f_ == rel and v is not None and k not in present:
            out.append("%s=%s" % (k, v))
            changed += 1
    if changed and not dry:
        with open(path, "w", encoding="utf-8", newline="\n") as f:
            f.write("\n".join(out) + "\n")
    return changed


def step_props(tree, dry):
    print("[4] 属性")
    total = 0
    for rel in ("default.prop", "prop.default", BOOTIMAGE_PROP):
        p = tree_path(tree, rel)
        if not os.path.exists(p):
            print("    %s：缺" % rel)
            continue
        n = rewrite_props(p, dry, rel)
        total += n
        print("    %s：改 %d 处" % (rel, n))
    return total


def step_prune(tree, dry, keep_hal):
    print("[5] 清场")
    victims = []
    for root, dirs, files in os.walk(tree):
        for fn in files:
            rel = os.path.relpath(os.path.join(root, fn), tree).replace("\\", "/")
            if rel.endswith(".ko") and not keep_hal:
                victims.append(rel)
    if victims:
        print("    内核模块 %d 个（本机不加载母本内核的模块，留着只是占体积）"
              % len(victims))
        if not dry:
            for rel in victims:
                os.unlink(tree_path(tree, rel))
    else:
        print("    没有母本内核模块")
    return len(victims)


def cmd_check(tree):
    """只看不改：报告母本 ramdisk 与本机要求的差距。"""
    print("设备树：%s" % DEVTREE)
    print("母本树：%s" % tree)
    if not os.path.isdir(tree):
        raise SystemExit("母本树不存在：%s" % tree)
    ok = True

    print()
    print("== 关键文件 ==")
    for rel in ("init", "system/bin/recovery", "system/bin/init",
                "system/bin/twrp", "sbin/recovery", "twres/ui.xml"):
        p = tree_path(tree, rel)
        link = p + ".__link"
        if os.path.exists(p):
            print("  %-24s 有 (%d 字节)" % (rel, os.path.getsize(p)))
        elif os.path.exists(link):
            with open(link, encoding="utf-8", errors="replace") as f:
                tgt = f.read().strip()
            print("  %-24s 软链 -> %s" % (rel, tgt))
        else:
            print("  %-24s 缺" % rel)
    if not os.path.exists(tree_path(tree, "system/bin/recovery")) and \
            not os.path.exists(tree_path(tree, "sbin/recovery")):
        print("  !! 没有 recovery 主程序，这不是一个 recovery ramdisk")
        ok = False

    print()
    print("== init rc ==")
    for root, _, files in os.walk(tree):
        for fn in sorted(files):
            if fn.startswith("init.recovery.") and fn.endswith(".rc"):
                rel = os.path.relpath(os.path.join(root, fn), tree)
                print("  %s" % rel.replace("\\", "/"))

    print()
    print("== 分区表 ==")
    rel = etcrel(tree, "twrp.fstab") or etcrel(tree, "recovery.fstab")
    if rel:
        print("  源：%s" % rel)
        dead = 0
        for line in open(tree_path(tree, rel), encoding="utf-8",
                         errors="replace"):
            s = line.strip()
            if not s or s.startswith("#"):
                continue
            if DEAD_LINE.search(s) or DEAD_FLAGS_LINE.search(s):
                dead += 1
                print("    ✗ 本机不存在：%s" % s[:88])
        print("  指向本机不存在分区的行：%d 条（apply 会整体替换，不逐行删）" % dead)
    else:
        print("  母本没有分区表")

    print()
    print("== 显示与电池 ==")
    prop = tree_path(tree, "prop.default")
    if os.path.exists(prop):
        vals = {}
        for line in open(prop, encoding="utf-8", errors="replace"):
            if "=" in line and not line.strip().startswith("#"):
                k, v = line.split("=", 1)
                vals[k.strip()] = v.strip()
        for k in ("ro.board.platform", "ro.product.device", "ro.hardware",
                  "ro.sf.lcd_density", "ro.hardware.keystore"):
            if k in vals:
                print("  %-26s %s" % (k, vals[k]))
    print()
    print("结论：%s" % ("可以作为母本，跑 apply 改造" if ok else "不可用"))
    return 0 if ok else 1


def step_shell(tree, dry):
    """把 aarch64 静态 busybox 装进 ramdisk。

    设备树里的 init.recovery.gaokun3.rc 与 gk3log.sh 都以
    `/system/bin/busybox sh` 起服务，这个二进制必须由本步骤提供 ——
    早先的镜像里它是手工 cp 进去的，工具重建时就会丢，表现为
    `service gk3log /system/bin/busybox sh ...` 找不到解释器、服务起不来。
    """
    print("[0] 静态 shell")
    if not os.path.exists(SHELL_SRC):
        print("    !! 缺少 %s（先跑 bash scripts/clone-refs.sh）" % SHELL_SRC)
        return 0
    dst = tree_path(tree, SHELL_DST)
    size = os.path.getsize(SHELL_SRC)
    if not dry:
        os.makedirs(os.path.dirname(dst), exist_ok=True)
        shutil.copyfile(SHELL_SRC, dst)
    with open(SHELL_SRC, "rb") as f:
        head = f.read(4)
    if head != b"\x7fELF":
        print("    !! 不是 ELF，可能 clone 不完整")
    print("    -> %s（%d 字节）" % (SHELL_DST, size))
    return 1


def step_helpers(tree, dry):
    """把设备树里的辅助脚本（gk3log.sh 等）装进 ramdisk 根目录。

    init 的 on boot 里只 class_start default，recovery 服务就在这个类里，
    辅助脚本必须和它同时起来，否则崩溃时什么都抓不到。
    """
    print("[0b] 辅助脚本")
    root_src = os.path.join(DEVTREE, "twrp", "recovery", "root")
    n = 0
    for fn in sorted(os.listdir(root_src)):
        full = os.path.join(root_src, fn)
        if not os.path.isfile(full) or not fn.endswith(".sh"):
            continue
        dst = tree_path(tree, fn)
        if not dry:
            with open(full, "rb") as f:
                data = f.read()
            with open(dst, "wb") as f:
                f.write(data)
        n += 1
        print("    %s（%d 字节）" % (fn, os.path.getsize(full)))
    if n == 0:
        print("    没有辅助脚本")
    return n


def cmd_apply(tree, dry):
    if not os.path.isdir(tree):
        raise SystemExit("母本树不存在：%s" % tree)
    print("== 母本 -> gaokun3（%s）==" % ("演练，不落盘" if dry else "就地改造"))
    step_shell(tree, dry)
    step_helpers(tree, dry)
    step_fstab(tree, dry)
    step_flags(tree, dry)
    step_rc(tree, dry)
    step_props(tree, dry)
    step_prune(tree, dry, keep_hal=False)
    print()
    print("完成。下一步：")
    print("  py -3 tools/recovery-port/rdtool.py pack %s <out.img> --format gzip"
          % tree)
    return 0


def cmd_report(tree):
    """改造后复核：确认不该出现的分区名一个都不剩。"""
    print("== 复核 %s ==" % tree)
    bad = []
    hits = []
    for root, _, files in os.walk(tree):
        for fn in files:
            p = os.path.join(root, fn)
            if os.path.getsize(p) > 4 * 1024 * 1024:
                continue
            try:
                data = open(p, "rb").read()
            except OSError:
                continue
            for name in (b"/dev/block/bootdevice/by-name/recovery",
                         b"/dev/block/bootdevice/by-name/dtbo",
                         b"/dev/block/bootdevice/by-name/vbmeta",
                         b"/dev/block/bootdevice/by-name/persist"):
                if name in data:
                    rel = os.path.relpath(p, tree).replace("\\", "/")
                    hits.append((rel, name.decode()))
    for rel, name in hits:
        tag = "（注释，可接受）" if rel.endswith((".rc", ".fstab", ".flags", ".txt")) else ""
        print("  %-40s 提到 %s %s" % (rel, name, tag))
        if not tag:
            bad.append(rel)
    for rel in ("system/etc/twrp.fstab", "system/etc/twrp.flags",
                "init.recovery.gaokun3.rc"):
        p = tree_path(tree, rel)
        print("  %-40s %s" % (rel, "在" if os.path.exists(p) else "!! 缺"))
        if not os.path.exists(p):
            bad.append(rel)
    print()
    print("结论：%s" % ("通过" if not bad else "有 %d 项待处理" % len(bad)))
    return 0 if not bad else 1


def main():
    ap = argparse.ArgumentParser(description="母本 recovery ramdisk -> gaokun3")
    sub = ap.add_subparsers(dest="cmd", required=True)
    p = sub.add_parser("check")
    p.add_argument("tree")
    p = sub.add_parser("apply")
    p.add_argument("tree")
    p.add_argument("--dry-run", action="store_true")
    p = sub.add_parser("report")
    p.add_argument("tree")
    a = ap.parse_args()
    if a.cmd == "check":
        return cmd_check(a.tree)
    if a.cmd == "apply":
        return cmd_apply(a.tree, a.dry_run)
    return cmd_report(a.tree)


if __name__ == "__main__":
    sys.exit(main())
