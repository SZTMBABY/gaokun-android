# S0 诊断壳（recovery 复位循环取证）

回答一个问题：**AOSP recovery 一进去就复位循环、而且什么痕迹都不留，故障面到底在哪里。**

做法是把失败面切开。诊断壳是一个只有 busybox 和手写 `/init` 的极小 ramdisk，与系统**共用同一个内核与 dtb**（条目从当前槽的 android 条目派生，只替换 `initrd`）。它不挂 Android 分区、不做 mount 策略、不跑 AOSP init，只做三件事：

1. 九步流程逐步打印到 fbcon（`console=tty0`，屏幕本身就是证据——即使写盘失败，人也能看到卡在哪一步、最后一行是什么）；
2. 每一步都 `fsync` 到 ESP 上的 `gk3-diag/boot-NNN.log`（复位循环会丢内存，只有落盘的东西能存活）；
3. 可选拉起 `f_acm` 串口 shell（条目里加 `gk3diag.acm=1`），得到一个交互终端。

于是结论只有三种，都直接可判定：

| 现象 | 结论 |
| --- | --- |
| 屏幕一直有输出、最后停在 `holding`，ESP 上有 `boot-NNN.log` | 内核与 cmdline 没问题，问题在 AOSP recovery 自己的早期用户态（init / 挂载 / SELinux）。日志里的 dmesg 会进一步指出是哪一步 |
| 屏幕有输出但停在某一步不再前进 | 那一步就是故障点，`boot-NNN.log` 里最后一行就是卡住的位置 |
| 屏幕直接黑/立刻复位，连第 1 步都没打出来 | 问题在 ramdisk 之前：内核、dtb、cmdline 或 ESP 上的文件本身。此时的证据是「连 `[   0]` 都没有」，而不是日志 |

这比给 AOSP recovery 加 `init_fatal_panic=true panic=10` 可靠得多。那条路是死的：本机 Android init 的服务级失败走的是主动 `reboot()`，不是 `LOG(FATAL)`，所以既不会 panic、也不会在 pstore 留东西（cmdline 里本来就有 `efi_pstore.pstore_disable=1`）。

## 用法

```bash
bash tools/recovery-diag/build.sh                                  # 打包 → build/gk3-diag.img
bash tools/recovery-diag/deploy.sh                                 # 铺到 ESP（不重启）
bash scripts/boot-oneshot.sh <machine-id>-diag-a.conf              # 下一次启动走它
adb reboot                                                         # 重启
bash tools/recovery-diag/collect.sh                                # 回到系统后取日志
bash tools/recovery-diag/deploy.sh --remove                        # 撤掉
```

`deploy.sh` **不改** `loader.conf` 的 `default`，也不重启。切启动项一律走 `scripts/boot-oneshot.sh`（写 `LoaderEntryOneShot` EFI 变量），这样诊断壳只会被启动一次，之后自动回到原条目——不会出现「误选进诊断壳、卡在那儿只能拔电源」。

**重启前请确认现场有人能按电源键。** 诊断壳第 9 步是无限 hold，不自动关机；这是刻意的，因为自动关机可能掩盖「其实是内核 panic 后自己复位」这一现象。

## 它往哪里写

ESP 上的 `gk3-diag/`：

- `boots` —— 计数器，每跑一次加一
- `boot-001.log`、`boot-002.log`…… —— 每次启动一份完整日志

日志内容 = 屏幕上打的每一行（带 `[秒]` 前缀）+ 全量 `dmesg` + `/proc/partitions`、`/proc/filesystems`、`/proc/mounts`、`/proc/modules`、`/proc/devices`、`ls -l /dev`、`/sys/class/graphics`、`/sys/class/udc`、`/sys/bus/platform/devices`、`fb0/*`、`/sys/class/usb_role/*/role`，以及（若挂上 ESP）`loader/entries/` 与 `loader/loader.conf` 的全文。

`build.sh` 的产物是**可复现**的：mtime 固定为 `SOURCE_DATE_EPOCH`，gzip 的 mtime 写 0，同一份 `init` 与同一个 busybox 永远得到同一个 sha256。

## 九步流程

| 步 | 做什么 | 为什么在这一步 |
| --- | --- | --- |
| 1 | 挂 `/proc` `/sys` `/dev`(devtmpfs) `/run`(tmpfs) | 后面全靠这些；devtmpfs 挂不上要退到 tmpfs + 手 `mknod`，这一步失败说明内核连最基本的东西都没起来 |
| 2 | 打印内核版本、完整 cmdline、`gk3diag.*` 选项 | 确认「同一个内核、同一套 cmdline」这个前提真的成立，也留下当时的确切参数 |
| 3 | 枚举块设备、逐节点 `blkid` | 分区没枚举出来是「内核能起但用不了」的常见形态 |
| 4 | 定位 ESP | 判据与 `gaokun3-ota-postinstall.sh` 的 `find_esp()` 一致：挂上后必须能看到 `loader/entries/*.conf` |
| 5 | 把日志切到 ESP 上 | 从这里开始，输出才在复位后仍然存在。**这一步之前失败 = 盘上不留任何东西**，这也是为什么屏幕输出是主要证据 |
| 6 | `dmesg` 全量入日志 | 内核自己说的比任何推断都可靠；无 ESP 时额外把 `dmesg` 尾部 30 行打上屏幕 |
| 7 | 各类 `/proc` `/sys` 清单 | 给后续移植（OrangeFox 需要确认的 fbdev、UDC、分区表）留下现场快照 |
| 8 | 可选 `f_acm` 串口 | 只在 `gk3diag.acm=1` 时跑。内核有 `CONFIG_USB_F_ACM=y`，`/dev/ttyGS0` 出现即挂一个 `sh -i` |
| 9 | 无限 hold + wakelock | 屏幕定住方便拍照；不关机，避免掩盖自动复位的现象 |

## 打包为什么是 python 写的

`mkcpio.py` 是这个目录里唯一的"工具"，因为诊断壳必须能在 **Windows 开发机**上打出来。本仓另外两处 initramfs（`tools/gk3boot/initramfs/`、`installer/tools/build/`）都在容器或 Linux 构建机上打，那里 `cpio` 是标准的；Windows 上的 `cpio` 是移植版，`-H newc --reproducible -R 0:0` 不一定支持，而且 `mknod` 造不出设备节点、`ln -s` 会 `EPERM`。

newc 格式本身很简单（110 字节 ASCII 头 + 名字 + 数据，各按 4 字节对齐），自己写比猜方言可靠，而且天然可复现。设备节点与软链作为 cpio 条目直接写进归档，**不落盘**。

两个容易踩的坑，都已经在里面处理了：

- **对齐必须按 `pad4(110 + namesize)` 算**，不是 `pad4(namesize)`——110 对 4 取模是 2，少补两字节会让第二个条目起全部错位；
- **权限位不能信磁盘**。Windows 上 `chmod` 是空操作，读回来的 `st_mode & 07777` 恒为 0666/0644。若照搬磁盘模式，产物里的 `/init` 没有执行位，内核会报 `Failed to execute /init` 然后 panic——看起来像「诊断壳也复位循环」，实际上是自己没给它执行权限。`mkcpio.py` 对普通文件一律写 `0755`，`build.sh` 在体检阶段会核对 `1007xx`。

还有一处不是坑但会让参数失效：MSYS/Git-Bash 会把 `--link /bin/sh=busybox` 里的 `/bin/sh` **当成路径自动改写成 Windows 路径**，打进 cpio 的条目名就全错了。所以 `build.sh` 里所有 `--node`/`--link` 的路径都**不带前导斜杠**，由 `mkcpio.py` 自己补。

## 依赖

- `busybox`：用 `refs/fox-vendor/prebuilt/arm64/busybox`（aarch64 静态，1710600 字节）。可以用 `--busybox` 指定别的，但必须是 **aarch64 静态**——`build.sh` 直接读 ELF 头判（`e_machine == 0xB7`，且没有 `PT_INTERP`），不信 `file` 的输出：Windows 上的 `file` 是 WinuxCmd 移植版，对这份 busybox 只回一句 `ELF executable`，架构和动态链接信息全无。
- `python`：`py -3` / `python3` / `python` 任一。**Windows 上只有 `py -3` 存在**，`python3` 是 `WindowsApps` 下的 stub（exit 9009），所以 `build.sh` 的探测顺序是 `py -3` 在前。
- 不需要交叉编译器、不需要容器、不需要 WSL：`/init` 是 busybox ash 脚本。

## 与本机既有机制的关系

- **不改** `loader.conf`、**不动** `misc`、**不碰**任何 Android 分区。唯一的写入是 ESP 上的 `gk3-diag/` 目录、一个 `*-diag-<slot>.conf` 条目和该槽目录下的 `gk3-diag.img`。
- 条目 `sort-key` 用 `zzdiag<slot>`，排在主条目（`zandroid<slot>`）与 recovery 条目（`zzrecovery<slot>`）之后，不会因为排序抢到默认位。
- 撤掉用 `deploy.sh --remove`：只删自己那三样，别人的条目与文件一概不碰。用 `--status` 可以先看它现在到底铺了什么。
