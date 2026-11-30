# 第三方 recovery 的 ramdisk（`recovery-ramdisk/`）

本目录通过`.gitignore`忽略所有二进制，仅将本说明纳入版本控制。与[`../prebuilt-boot/`](../prebuilt-boot/README.md)同一规矩。

放置一个`ramdisk.img`后，[`../AndroidBoard.mk`](../AndroidBoard.mk)会把它装成`vendor/boot/recovery-ramdisk.img`，随vendor走OTA payload，由[`../bin/gaokun3-ota-postinstall.sh`](../bin/gaokun3-ota-postinstall.sh)铺到ESP并派生该槽的recovery启动项。

**没有这个文件时构建照常**：`AndroidBoard.mk`退回从AOSP自己产出的`$(PRODUCT_OUT)/recovery.img`里抽出ramdisk。也就是说这是可选覆盖，不是构建前提。

## 一、文件要求

```text
ramdisk.img    recovery 的 ramdisk（可被 gzip 压缩的 cpio 归档，或未压缩的 cpio）
```

装进去的必须是**完整可启动的recovery ramdisk**，不是AOSP的。`recovery.img`的kernel与dtb段不用给：本机recovery与系统共用同一个内核与DTB（实测两份镜像里的kernel段`sha256`完全相同），recovery启动项直接复用该槽的`Image`与`gaokun3.dtb`。

## 二、为什么是「换 ramdisk」而不是「换整个 recovery.img」

本机没有recovery分区，安装器把剩余空间全给了`userdata`，已装的机器没有余地再切分区。所以recovery不能像常规设备那样刷到独立分区，只能作为文件随vendor走payload。

上游已有的这条管线只消费`recovery.img`的ramdisk段，其余部分（kernel、dtb、cmdline）一概不用——`bin/gaokun3-ota-postinstall.sh`里判定「这份ramdisk决定它是recovery」的依据正是这一点。因此换第三方recovery只需换这一个文件，构建接线、postinstall、安装器、SELinux策略全部不用动。

## 三、构建来源

OrangeFox 12.1的ramdisk由[`../../gaokun3-fox/`](../../gaokun3-fox/README.md)这份设备树在OrangeFox源码树上编出来，步骤见那份说明。产出物取自`out/target/product/gaokun3/recovery.img`的ramdisk段，或OrangeFox构建直接产出的`ramdisk-recovery.cpio`。

放进来之前先确认三件事：

```sh
# 1. 是 gzip 或裸 cpio，不是空文件
xxd -l 4 ramdisk.img

# 2. 里面确实有 OrangeFox 而不是 AOSP recovery
#    （解包后应能看到 /system/bin/recovery 与 twrp 相关文件）

# 3. 大小在 ESP 预算内
#    单个 ramdisk 与 .dtb、Image 一起放进 300 MiB 的 ESP，
#    且要与固件自己的 Persisted_Capsules.bin（73 MiB）共处
ls -l ramdisk.img
```

## 四、验证方式

装到设备上后，recovery启动项默认**不**创建（`persist.vendor.gaokun3.recovery_entry`不是`1`时跳过），见[`../bin/gaokun3-ota-postinstall.sh`](../bin/gaokun3-ota-postinstall.sh)里的说明。要试就得显式打开：

```sh
setprop persist.vendor.gaokun3.recovery_entry 1
# 然后触发一次 OTA 或部署，再重启进菜单选 Recovery
```

⚠️ 排查失败时先看`/data`与ESP上的`postinstall`日志，再确认`vendor/boot/recovery-ramdisk.img`确实进了payload（`unzip -l payload.bin`或`update_engine`日志里的分区列表）。
