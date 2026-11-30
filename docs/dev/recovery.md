# 恢复模式（recovery）的接线

本机没有 recovery 分区，recovery 以独立 initrd 的形式从 ESP 引导。这条链路由三部分咬合：构建期把 ramdisk 装进 vendor、OTA 期由 postinstall 铺到 ESP、引导期由 BLS 条目加载。本文档说明这三段各自的接口与约束，以及更换第三方 recovery 时的改动边界。

## 一、为什么没有 recovery 分区

安装器把分区表的剩余空间全部分给了 `userdata`，已装机器的 `/dev/block/by-name/` 只有 10 项，其中没有任何名为 `recovery` 的设备。已装好的机器没有余地再切出一个分区，也不应该为了 recovery 重做分区表。

因此 recovery 走和内核相同的通路：**作为文件随 `vendor` 走 OTA payload**。`vendor` 在 `AB_OTA_PARTITIONS` 里，每次 OTA 都会整块更新，和 recovery 的实际更新节奏一致。

`BoardConfig.mk` 里仍然保留 `TARGET_NO_RECOVERY := false` 与 `BOARD_RECOVERYIMAGE_PARTITION_SIZE := 67108864`，目的是让构建系统照常产出 `recovery.img`——这个镜像**不刷任何分区**，只作为 ramdisk 的来源。

> `BOARD_USES_RECOVERY_AS_BOOT` 不能开：那是把 recovery 塞进 `boot` 分区的手段，需要 `boot` 分区承担双重角色，而本机的引导链是 UEFI → systemd-boot → BLS，`boot` 分区存的是内核与 DTB，不是 Android boot 镜像。

## 二、构建期：ramdisk 进入 vendor

[`device/huawei/gaokun3/AndroidBoard.mk`](../../device/huawei/gaokun3/AndroidBoard.mk) 把 ramdisk 装成 `$(TARGET_OUT_VENDOR)/boot/recovery-ramdisk.img`，并把它加进 `ALL_DEFAULT_INSTALLED_MODULES`，所以每次构建都会生成。

数据源有两种，由文件是否存在自动选择：

| 条件 | 数据源 |
| --- | --- |
| `device/huawei/gaokun3/recovery-ramdisk/ramdisk.img` 存在 | 直接复制该文件 |
| 不存在 | 用 `gaokun3-bootimg-extract` 从 `$(PRODUCT_OUT)/recovery.img` 抽出 ramdisk 段 |

用 `$(wildcard ...)` 而不是 `$(error ...)`，与 `prebuilt-boot/`、`prebuilt-gk3boot/`、`effects/prebuilt/` 同一规矩：这些目录里的二进制都不入库，别人 checkout 后没有该文件也应该能正常构建。放进覆盖件的步骤与格式见 [`recovery-ramdisk/README.md`](../../device/huawei/gaokun3/recovery-ramdisk/README.md)。

**只取 ramdisk、不装整个 `recovery.img`** 的理由是体积：本机 recovery 与系统共用同一个内核与 DTB，实测两份镜像的 kernel 段 `sha256` 完全相同（`8e55f776…`）。既然 ESP 上该槽已经有 `Image` 与 `gaokun3.dtb`，就没有必要再存一份 28 MB 的整镜像去换 14 MB 的 ramdisk——每个 OTA payload 省一半。

`AndroidBoard.mk` 里用**字面路径** `$(PRODUCT_OUT)/recovery.img` 作依赖，不用 `INSTALLED_RECOVERYIMAGE_TARGET`。后者在 `build/make/core/Makefile` 里才定义，而本文件被更早地包含进来，引用它会拿到空值。Make 解析依赖不看变量定义顺序，写字面路径是对的。

## 三、OTA 期：铺到 ESP 并写启动条目

[`device/huawei/gaokun3/bin/gaokun3-ota-postinstall.sh`](../../device/huawei/gaokun3/bin/gaokun3-ota-postinstall.sh) 在 OTA 安装完成后于设备上运行，取 `$HERE/../boot/recovery-ramdisk.img`，写到 ESP 上该槽的运行时目录，并从该槽已有的 `-android-<slot>.conf` 派生一条 `-recovery-<slot>.conf`，只替换 `initrd`、`title`、`version`、`sort-key` 四个字段。

**recovery 不需要单独的内核命令行**：该 ramdisk 内嵌的 cmdline 与 `boot` 的完全相同，`androidboot.selinux` 等参数都一样。判定「这是 recovery」的依据是 **ramdisk 段的内容**，不是 cmdline。这条性质是整条通路成立的前提——它意味着换 recovery 只需要换 ramdisk 这一个文件。

### 为什么默认不建这条启动条目

`gaokun3-ota-postinstall.sh` 里 `REC_ON` 只有在 `persist.vendor.gaokun3.recovery_entry` 为 `1` 时才置位，默认跳过。原因是 AOSP 自带的那份 recovery 在本机会进复位循环：Android 一次都没能进入，启动原因历史里也没有新条目，dmesg 里不留 panic 记录。

比「进不去」更麻烦的是**菜单里有它**：条目一旦写进 `loader/entries/`，就会出现在开机菜单里（`loader.conf` 的 `timeout`，安装器写的是 5 秒）。误选一次就要跑到机器旁按电源键。在这条路径真正验证通过之前，不能把这种坑默认发给所有人。

要试的话：

```sh
adb shell setprop persist.vendor.gaokun3.recovery_entry 1
```

置位后只影响**下一次 OTA**是否铺设条目，不会立即生效。撤掉条目用同一条命令设回 `0` 并不会删除已经写进 ESP 的文件；需要手工删 `loader/entries/*-recovery-*.conf` 与对应的 ramdisk。

## 四、引导期：BLS 条目

派生出来的条目形如：

```
title   crDroid recovery (gaokun3) — slot _a
linux   /73190ec6406f225e6e73af9de5be51d7/android/slot_a/Image
initrd  /73190ec6406f225e6e73af9de5be51d7/android/slot_a/recovery-ramdisk.img
options androidboot.selinux=enforcing androidboot.veritymode=disabled ...
```

`linux` 与该槽的 android 条目指向同一个 `Image`，`options` 逐字相同，只有 `initrd` 不同。systemd-boot 加载这个内核与 ramdisk，内核把 ramdisk 解到 rootfs，由其中的 `/init` 接管。

`loader.conf` 的 `default` 不指向 recovery 条目，正常开机不受影响。

## 五、更换第三方 recovery

因为「是 ramdisk 决定它是 recovery」，换成 OrangeFox 之类只需要换 ramdisk 文件本身。接线、postinstall、安装器、SELinux 策略都只消费「vendor 里那个 ramdisk 文件」，不关心它由谁产出。

两种来源：

1. **直接放预置件**——把别人编好的 ramdisk 放到 `device/huawei/gaokun3/recovery-ramdisk/ramdisk.img`，构建时自动采用。这是替换现成 recovery 最省事的做法。
2. **在设备树里编**——用一棵独立设备树，构建时产出自己的 `recovery.img`，再由上面的机制抽 ramdisk。本仓的 [`device/huawei/gaokun3-fox/`](../../device/huawei/gaokun3-fox/README.md) 就是这样一棵 OrangeFox 设备树。

放进 `recovery-ramdisk/` 之前建议先做三项核对（详见该目录的 README）：

```sh
xxd -l 4 ramdisk.img                      # 不是空文件
# 解包确认里面确实是目标 recovery，而不是 AOSP recovery
ls out/target/product/gaokun3/vendor/boot/recovery-ramdisk.img  # 构建后确认已装进 vendor
```

ESP 的可用空间也需要留意：ramdisk 是整块写进 ESP 的，`userdata` 之外没有别处可放。303104 KiB 的 ESP 上，除内核、DTB、系统 ramdisk 之外还要留出余量。

## 六、验证

树外能做的检查：

```sh
bash -n device/huawei/gaokun3/bin/gaokun3-ota-postinstall.sh
grep -n 'recovery-ramdisk' device/huawei/gaokun3/AndroidBoard.mk
```

构建后：

- `out/target/product/gaokun3/vendor/boot/recovery-ramdisk.img` 存在，且大小与来源一致；
- `ls -l out/target/product/gaokun3/vendor/boot/` 里没有多余文件（`rec-tmp` 目录应在规则末尾被删除）。

设备侧：

```sh
adb shell getprop persist.vendor.gaokun3.recovery_entry   # 确认是否已打开
adb shell ls -l /mnt/.../loader/entries/                  # 或挂载 ESP 后检查
```

进 recovery 之后，**先确认能回到 Android**：`恢复`菜单里有重启到系统的选项，也可以长按电源键 15 秒强制断电后重新开机。误选 recovery 条目而卡住时的退出方式应当在动手前就知道。

## 七、已知限制

- 没有 recovery 分区，只能从 ESP 引导，无法 `fastboot flash recovery`。
- 交付物是 ramdisk，`recovery.img` 的 kernel 与 DTB 段不进入设备，整镜像不可刷。
- 默认不创建启动条目，需要显式打开 `persist.vendor.gaokun3.recovery_entry`。
- AOSP 自带 recovery 在本机会复位循环，这条通路在换上可用的第三方 ramdisk 之前一直关着。
- recovery 侧的 SELinux 策略未补齐。`bootable/recovery` 自带的那套 sepolicy 与 Android 侧 `system/sepolicy` 不是同一组域，本机没有针对 recovery 域写过策略，因此本机以 `permissive` 运行。
