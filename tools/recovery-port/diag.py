#!/usr/bin/env python3
"""给解包后的 recovery ramdisk 打「诊断补丁」，用来查真机崩溃点。

为什么单独一层：`port.py` 负责把母本改成 gaokun3 该有的样子，是交付物的
一部分；本文件做的是**一次性的取证改动**，不该进设备树，也不该让
`port.py` 的产物带上看不见的副作用。所以它只改 build 目录里的副本。

真机现象（实测）：内核加载 -> OrangeFox logo -> 崩溃 -> 3-4 秒后内核重新
加载 -> 循环；循环期间不自行回 Android，必须人工强制关机。

已排除（都有设备侧证据）：
  · 图形初始化 —— logo 已画出，用户确认「无显示错误」；
  · init 没跑起来 —— host 侧见到 18D1:D001（AOSP adb gadget），说明 init
    走完了 on init 的 configfs 与 on fs 的 functionfs；
  · 镜像内容 —— 与母本逐条目比对只差 6 条；
  · 磁盘落点 —— v4 试了三种路径、v5 改成静态 busybox 后仍零落盘。

⇒ 结论：零落盘不是「挂载路径写错」这么简单，很可能是
  A. `/system/bin/sh`（动态链接，依赖 linker64 + ld.config）在 on fs 阶段
     起不来，导致 gk3log 一次次启动失败（v5 已换静态 busybox，仍未验证）；
  B. 整机被 init 自己复位（本机只有两条路能在 3-4 秒内做到：panic_on_oops
     叠加内核 oops；`service ueventd ... critical`）。

本脚本因此改成**双通道报点**，都不依赖 shell、磁盘或服务启动成功：
  通道一  init 自己的 `write /dev/kmsg`。cmdline 带 console=tty0，写进
          kmsg 的内容会直接上屏；`<0>` 是 KERN_EMERG，无论 console_loglevel
          多少都会打印。init 二进制里有
          mknod("/dev/kmsg", S_IFCHR|0600, makedev(1,11))，节点不存在时
          init 自己会补，所以也不依赖 ueventd。
  通道二  property 触发器 `on property:init.svc.<name>=running`，直接看
          gk3log / recovery / ueventd 三个关键服务有没有起来、有没有死。

另外仍保留磁盘落点探测（能落上更好，日志更全）。

用法：
    py -3 tools/recovery-port/diag.py apply <解包后的 tree>
    py -3 tools/recovery-port/diag.py show  <解包后的 tree>
"""

import os
import sys

# GBK 控制台下打印带 ⇒ 等符号会 UnicodeEncodeError
sys.stdout.reconfigure(errors="replace")
sys.stderr.reconfigure(errors="replace")

INIT_RC = "system/etc/init/hw/init.rc"
OUR_RC = "init.recovery.gaokun3.rc"

ESP_DIR = "gk3esp"
DIAG_DIR = "gk3diag"

# 候选设备。S0 诊断壳当初挂 ESP 用的是 /dev/nvme0n1p1（它自己挂了 devtmpfs），
# 而 Android init 的二进制里 devtmpfs 出现 0 次 —— 它不挂 devtmpfs，/dev 全靠
# ueventd 逐节点 mknod。所以第一候选是 direct node，by-name 只作备用。
ESP_DEV = "/dev/nvme0n1p1"
ESP_DEV_ALT = "/dev/block/by-name/EFI_system_partition"
DATA_DEV = "/dev/nvme0n1p14"

# ESP 分区（nvme0n1p1）的主次设备号。设备实测 /sys/class/block/nvme0n1p1/dev
# 就是 "259:1"，直接写死可以在 /dev 下一片空白时仍 mknod 出节点。
ESP_MAJOR = "259"
ESP_MINOR = "1"

# 证据阶梯。init 的 `write` / `mount` / `umount` / `mknod` 都是内建命令，
# 不经 shell，所以即使 /system/bin/sh 起不来，这条路照样走得通。
LADDER = """# ================= GK3DIAG（仅取证镜像，不进设备树） =================
# 通道一：/dev/kmsg 报点。cmdline 带 console=tty0，写进 kmsg 的内容会直接
# 出现在屏幕上；<0> 是 KERN_EMERG，无论 console_loglevel 被调成多少都会
# 打印。init 二进制里有 mknod("/dev/kmsg", S_IFCHR|0600, makedev(1,11))，
# 节点不存在时 init 自己会补，所以这条通道不依赖 ueventd、不依赖 shell、
# 不依赖任何挂载。整机 3-4 秒就重启的前提下，它是唯一稳定可见的证据。
# 通道二：property 触发器，直接看关键服务有没有起来、有没有死。
on early-init
    write /dev/kmsg "<0>GK3DIAG-early-init"

on init
    write /dev/kmsg "<0>GK3DIAG-init"

on fs
    write /dev/kmsg "<0>GK3DIAG-fs"

on late-init
    write /dev/kmsg "<0>GK3DIAG-late-init"

on early-boot
    write /dev/kmsg "<0>GK3DIAG-early-boot"

on boot
    write /dev/kmsg "<0>GK3DIAG-boot"

on property:init.svc.gk3log=running
    write /dev/kmsg "<0>GK3DIAG-gk3log-RUNNING"

on property:init.svc.gk3log=stopped
    write /dev/kmsg "<0>GK3DIAG-gk3log-STOPPED"

on property:init.svc.recovery=running
    write /dev/kmsg "<0>GK3DIAG-recovery-RUNNING"

on property:init.svc.recovery=stopped
    write /dev/kmsg "<0>GK3DIAG-recovery-STOPPED"

on property:init.svc.ueventd=running
    write /dev/kmsg "<0>GK3DIAG-ueventd-RUNNING"

on property:init.svc.ueventd=stopped
    write /dev/kmsg "<0>GK3DIAG-ueventd-STOPPED"
# ================= /GK3DIAG =================
"""

PATCHES = [
    # 关掉 panic_on_oops：本机没有 ramoops、cmdline 又带
    # efi_pstore.pstore_disable=1，一旦 panic 就是零痕迹。
    # 关掉之后 oops 只杀当前任务，dmesg 留得住。
    ("    write /proc/sys/kernel/panic_on_oops 1\n",
     "    # GK3DIAG: 原来是 1。改成 0 才能让 oops 只杀任务、留住 dmesg。\n"
     "    write /proc/sys/kernel/panic_on_oops 0\n"),
    # 去掉 ueventd 的 critical：critical 服务一死，init 立刻 reboot()，
    # 这是唯一能在 3-4 秒内整机复位、且不留任何痕迹的 init 行为。
    ("service ueventd /system/bin/ueventd\n    critical\n",
     "service ueventd /system/bin/ueventd\n"
     "    # GK3DIAG: 去掉了 critical（原来有），免得它以重启整机的方式\n"
     "    # 掩盖真正的故障点。\n"),
]


def read(path):
    with open(path, encoding="utf-8", errors="surrogateescape") as f:
        return f.read()


def write(path, text):
    with open(path, "w", encoding="utf-8", errors="surrogateescape", newline="\n") as f:
        f.write(text)


def cmd_show(tree):
    init = os.path.join(tree, INIT_RC)
    our = os.path.join(tree, OUR_RC)
    if not os.path.exists(init):
        print("!! 缺少 %s" % init)
        return 1
    body = read(init)
    print("init.rc                : %d 行" % len(body.splitlines()))
    print("  panic_on_oops 1      : %s" % ("仍在" if "panic_on_oops 1\n" in body else "已改"))
    print("  panic_on_oops 0      : %s" % ("在" if "panic_on_oops 0\n" in body else "不在"))
    crit = "service ueventd /system/bin/ueventd\n    critical"
    print("  ueventd critical     : %s" % ("仍在" if crit in body else "已去掉"))
    if os.path.exists(our):
        obody = read(our)
        n_calls = obody.count("GK3DIAG-")
        print("设备 rc                : %d 行，GK3DIAG 报点 %d 处"
              % (len(obody.splitlines()), n_calls))
    else:
        print("设备 rc                : 缺失")
    for d in (ESP_DIR, DIAG_DIR):
        p = os.path.join(tree, d)
        print("挂载点 /%-14s: %s" % (d, "存在" if os.path.isdir(p) else "缺失"))
    return 0


def cmd_apply(tree):
    init = os.path.join(tree, INIT_RC)
    our = os.path.join(tree, OUR_RC)
    for path in (init, our):
        if not os.path.exists(path):
            print("!! 缺少 %s" % path)
            return 1

    body = read(init)
    for old, new in PATCHES:
        if old not in body:
            print("!! 没找到待替换片段，init.rc 可能已改过：\n%s" % old.strip())
            return 1
        body = body.replace(old, new, 1)
    write(init, body)
    print("[1] init.rc：panic_on_oops 1 -> 0，去掉 ueventd 的 critical")

    # init 的 `mount` 内建命令不会自己建挂载点，目录必须预先存在。
    made = []
    for d in (ESP_DIR, DIAG_DIR):
        p = os.path.join(tree, d)
        if not os.path.isdir(p):
            os.makedirs(p)
            made.append("/" + d)
    print("[2] 挂载点目录：%s" % ("新建 " + " ".join(made) if made else "已存在，无需新建"))

    obody = read(our)
    if "GK3DIAG" in obody:
        print("[3] 设备 rc 已有 GK3DIAG，跳过")
    else:
        write(our, LADDER + "\n" + obody)
        print("[3] 设备 rc 顶部插入 GK3DIAG 双通道报点")

    print()
    print("重启后看屏幕（不用等回 Android，也不用取日志）：")
    print("  出现 GK3DIAG-early-init         -> init 第一段 trigger 开始执行")
    print("  出现 GK3DIAG-fs                 -> 走到 on fs（USB/pstore 就在这段）")
    print("  出现 GK3DIAG-boot               -> 走到 on boot")
    print("  出现 GK3DIAG-gk3log-RUNNING     -> 取证脚本真的起来了")
    print("  出现 GK3DIAG-recovery-RUNNING   -> TWRP 主程序起来了")
    print("  出现 ...-STOPPED 而没再 RUNNING -> 该服务死了，正是崩溃点")
    print("  一个都没有                      -> init 在 early-init 之前就死了（内核层）")
    print()
    print("另外仍保留磁盘落点（能落上更好）：")
    print("  ESP 根：gk3-e1（直连节点） / gk3-e2（by-name）")
    print("  userdata：/data/gk3-u1")
    return 0


def main(argv):
    if len(argv) < 3 or argv[1] not in ("apply", "show"):
        print(__doc__)
        return 2
    tree = argv[2]
    if not os.path.isdir(tree):
        print("!! 不是目录：%s" % tree)
        return 2
    return cmd_show(tree) if argv[1] == "show" else cmd_apply(tree)


if __name__ == "__main__":
    sys.exit(main(sys.argv))
