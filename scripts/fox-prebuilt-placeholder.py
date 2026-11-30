#!/usr/bin/env python3
# 现造 prebuilt-boot 的最小占位件，供 OrangeFox 云构建过掉 kernel.mk 的前置检查。
#
#   python3 scripts/fox-prebuilt-placeholder.py device/huawei/gaokun3-fox/prebuilt-boot
#
# ★ 为什么有它：`device/huawei/gaokun3-fox/prebuilt-boot/` 的二进制不入库（与本仓
#   Android 树同规矩：整目录忽略、只放行 README.md）。但 OrangeFox 的
#   `build/tasks/kernel.mk` 在看不到内核源码树时（BoardConfig.mk 把
#   TARGET_KERNEL_SOURCE 置空）必须有 TARGET_PREBUILT_KERNEL 的真实文件，否则配置阶段
#   直接报 `"NO KERNEL"` 中止；BOARD_PREBUILT_DTBIMAGE_DIR 一旦非空，kernel.mk 就跳过
#   「自己编 dtb」的整段规则，也要该目录存在。
#
#   这两份占位件只为让构建系统过检查。产出的 recovery.img 里内核段与 DTB 段都是无意义
#   数据，**整镜像不可刷**，只能从中取出 ramdisk—这正是本机实际使用的部分（ESP 上的 BLS
#   条目直接加载 ramdisk）。
#
# ★ 幂等：已存在的文件不覆盖，所以本机自备真实产物时直接跑构建即可，不会被冲掉。

import struct
import sys
from pathlib import Path

# 最小 ARM64 PE 外壳：`MZ` + e_lfanew@0x3c + `PE\0\0` + Machine=0xAA64。
# mkbootimg 只按字节打包、不解析 PE，所以 4 KiB 足够。
PE_STUB_SIZE = 4096


def write_pe_stub(path):
    img = bytearray(PE_STUB_SIZE)
    img[0:2] = b"MZ"
    struct.pack_into("<I", img, 0x3C, 64)
    img[64:68] = b"PE\0\0"
    struct.pack_into("<H", img, 68, 0xAA64)
    path.write_bytes(bytes(img))


# 最小合法 FDT 头：魔数 d00dfeed + totalsize，其余字段为 0。
# 脚本 release.sh 会对 dtb 段数 `d00dfeed` 魔数，多一个都要报错，所以这里也给真魔数。
def write_dtb_stub(path):
    path.write_bytes(struct.pack(">10I", 0xD00DFEED, 40, 0, 0, 0, 0, 0, 0, 0, 0))


def main(argv):
    if len(argv) != 2:
        sys.stderr.write("usage: fox-prebuilt-placeholder.py <prebuilt-boot-dir>\n")
        return 2
    root = Path(argv[1])
    dtb_dir = root / "dtb"
    dtb_dir.mkdir(parents=True, exist_ok=True)

    kernel = root / "vmlinuz.efi"
    if kernel.is_file():
        print(f"keep existing {kernel}")
    else:
        write_pe_stub(kernel)
        print(f"created placeholder {kernel}")

    # BOARD_PREBUILT_DTBIMAGE_DIR 下必须恰好一个 .dtb：多余的文件会被按名排序首尾拼接。
    existing = sorted(dtb_dir.glob("*.dtb"))
    if len(existing) > 1:
        sys.stderr.write(
            f"error: {dtb_dir} 下有 {len(existing)} 个 .dtb，必须恰好一个：\n  "
            + "\n  ".join(p.name for p in existing)
            + "\n"
        )
        return 1
    if existing:
        print(f"keep existing {existing[0]}")
    else:
        target = dtb_dir / "gaokun3.dtb"
        write_dtb_stub(target)
        print(f"created placeholder {target}")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
