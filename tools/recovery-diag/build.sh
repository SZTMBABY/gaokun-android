#!/usr/bin/env bash
# 打 recovery 诊断壳（S0）的 initramfs —— gk3-diag.img。
#
# 与仓里另两处 initramfs 的区别：那两处都在容器/构建机里打（有 musl-gcc、有能 mknod 的
# 文件系统），这里刻意做成**在开发机上直接能跑**：不需要交叉编译器（/init 是 busybox ash
# 脚本）、不需要 root（设备节点直接写成 cpio 条目，见 mkcpio.py）、不依赖宿主 cpio 的方言。
#
# 唯一的输入是一个 aarch64 静态 busybox。refs/fox-vendor/prebuilt/arm64/busybox 就是
# 现成的（从 OrangeFox vendor 树里拿的），--busybox 可以换。
#
# 用法：
#   bash tools/recovery-diag/build.sh [--busybox <path>] [--out <path>]
#
# 产物：tools/recovery-diag/build/gk3-diag.img（gitignore）+ .sha256

set -eu

HERE=$(cd "$(dirname "$0")" && pwd)
ROOT=$(cd "$HERE/../.." && pwd)
OUT=$HERE/build/gk3-diag.img
BUSYBOX=$ROOT/refs/fox-vendor/prebuilt/arm64/busybox

usage() {
    sed -n '2,14p' "$0" | sed 's/^# \{0,1\}//'
    exit "${1:-0}"
}

while [ $# -gt 0 ]; do
    case $1 in
        --busybox) BUSYBOX=${2:?--busybox 要一个路径}; shift 2 ;;
        --out)     OUT=${2:?--out 要一个路径}; shift 2 ;;
        -h|--help) usage 0 ;;
        *) echo "未知参数: $1" >&2; usage 1 ;;
    esac
done

die() { echo "错误: $*" >&2; exit 1; }
note() { printf '   %s\n' "$*"; }

# ---------------------------------------------------------------- 输入检查

[ -f "$BUSYBOX" ] || die "找不到 busybox: $BUSYBOX
  从 OrangeFox 树里取一份：git -C refs/fox-vendor rev-parse --short HEAD
  prebuilt/arm64/busybox 是本仓唯一在库的 aarch64 静态 busybox（1710600 字节）。"

# ---------------------------------------------------------------- 找 python

# 先找 python：下面校验 ELF 头要用它（开发机的 `file` 不可靠，见下）。
PY=""
for c in "py -3" "python3" "python"; do
    if $c -c 'import sys; sys.exit(0 if sys.version_info >= (3, 6) else 1)' 2>/dev/null; then
        PY=$c
        break
    fi
done
[ -n "$PY" ] || die "找不到可用的 python3（Windows 上试 'py -3'）"

# 静态性判定：只把失败条件写死。这套写法抄自 installer/tools/build/build-initramfs.sh ——
# 那里第一版枚举「成功条件」，把一个完全正确的 static-pie 二进制判成了失败。
#
# ★ 不看 `file`：开发机上的 file 是 WinuxCmd 移植版，对 busybox 只输出 "ELF executable"，
#   架构和动态链接信息全都拿不到（真跑过一次，把正确的 aarch64 静态 busybox 判成了失败）。
#   直接读 ELF 头：e_machine == 0xB7 是 aarch64，没有 PT_INTERP 段就是静态。
check_elf() {
    $PY - "$1" <<'PYEOF'
import struct, sys
p = sys.argv[1]
d = open(p, "rb").read()
if d[:4] != b"\x7fELF":
    sys.exit("%s: 不是 ELF" % p)
if d[4] != 2:
    sys.exit("%s: 不是 64 位 ELF" % p)
e_machine = struct.unpack_from("<H", d, 18)[0]
e_phoff = struct.unpack_from("<Q", d, 32)[0]
e_phentsize = struct.unpack_from("<H", d, 54)[0]
e_phnum = struct.unpack_from("<H", d, 56)[0]
if e_machine != 0xB7:
    sys.exit("%s: e_machine=0x%X，不是 aarch64 (0xB7)" % (p, e_machine))
for i in range(e_phnum):
    off = e_phoff + i * e_phentsize
    p_type = struct.unpack_from("<I", d, off)[0]
    if p_type == 3:                      # PT_INTERP
        sys.exit("%s: 有 PT_INTERP，是动态链接的；initramfs 里没有它的解释器与 .so" % p)
print("   aarch64 静态 ELF, %d 字节, %d 个 program header" % (len(d), e_phnum))
PYEOF
}
check_elf "$BUSYBOX" || die "busybox 不可用: $BUSYBOX"

# ---------------------------------------------------------------- 组装根目录

STAGE=$HERE/build/root
rm -rf "$STAGE"
mkdir -p "$STAGE"/bin "$STAGE"/sbin "$STAGE"/proc "$STAGE"/sys "$STAGE"/dev \
         "$STAGE"/run "$STAGE"/tmp "$STAGE"/mnt/esp "$STAGE"/lib/modules

cp "$HERE/initramfs/init" "$STAGE/init"
chmod 755 "$STAGE/init"
cp "$BUSYBOX" "$STAGE/bin/busybox"
chmod 755 "$STAGE/bin/busybox"

# applet 软链。★ 这份清单是按 refs/fox-vendor/prebuilt/arm64/busybox 里真实存在的字符串
# 裁出来的：它**没有** mdev、也没有 poweroff（tools/gk3boot/initramfs/build.sh 里那两个是
# 容器里 Debian busybox 的能力，照抄会得到两个坏软链）。
# 加新 applet 前先用 grep -aqF 确认它在二进制里。
#
# 软链不落盘，直接作为 cpio 条目写进去 —— Windows 上 ln -s 要开发者模式或管理员权限，
# 普通用户跑 build.sh 会 EPERM（实测过）。
APPLETS="sh ash mount umount mkdir rmdir cat echo sleep dmesg grep egrep ls tail head \
stat sync printf tr cut sed dd hexdump cmp readlink basename dirname find \
blkid mknod chmod ln rm kill mkfifo stty wc date uptime free ps \
switch_root reboot halt fsync blkdiscard sort uniq awk expr xargs env \
id whoami tty clear reset cp mv test ["

LINKARGS=()
for a in $APPLETS; do
    # ★ 不带前导斜杠：MSYS/Git-Bash 会把 "/bin/sh" 这类参数自动改写成 Windows 路径
    #   （C:\...\bin\sh），打进 cpio 的名字就全错了。mkcpio.py 自己会补前导 "/"。
    LINKARGS+=("--link=bin/$a=busybox")
done
LINKARGS+=("--link=sbin/sh=../bin/busybox" "--link=sbin/switch_root=../bin/busybox")

# /init 的 shebang 是 #!/bin/busybox sh，先做一次语法检查。
"$STAGE/bin/busybox" sh -n "$STAGE/init" 2>/dev/null ||
    sh -n "$STAGE/init" ||
    die "/init 语法错误"

# ---------------------------------------------------------------- 打包

mkdir -p "$(dirname "$OUT")"
# 设备节点与软链不落盘，直接作为 cpio 条目写进去（Windows 上 mknod 不了）。
$PY "$HERE/mkcpio.py" \
    --root "$STAGE" \
    --out "$OUT" \
    --epoch "${SOURCE_DATE_EPOCH:-0}" \
    --node=dev/console:20600:5:1 \
    --node=dev/null:20666:1:3 \
    "${LINKARGS[@]}"

# ---------------------------------------------------------------- 体检

TMP=$(mktemp -d 2>/dev/null || echo "$HERE/build/check")
trap 'rm -rf "$TMP"' EXIT
$PY "$HERE/mkcpio.py" --list "$OUT" >"$TMP/list.txt" || die "回读失败"

grep -q '^/init ' "$TMP/list.txt" || die "产物里没有 /init"
grep -q '^/bin/busybox ' "$TMP/list.txt" || die "产物里没有 /bin/busybox"
grep -q '^/bin/sh ' "$TMP/list.txt" || die "产物里没有 /bin/sh"
grep -q '^/dev/console .*dev 5,1' "$TMP/list.txt" || die "/dev/console 不是 c 5 1"
grep -q '^/dev/null .*dev 1,3' "$TMP/list.txt" || die "/dev/null 不是 c 1 3"

# 权限位必须显式核对：Windows 上 chmod 无效，磁盘模式读回来恒为 0666/0644，
# 若只看文件在不在，产物会带着没有执行位的 /init 出门，内核报
# "Failed to execute /init" 后直接 panic。
grep -qE '^/init +1007[0-9]{2} ' "$TMP/list.txt" || die "/init 不是可执行模式（内核无法 execve）"
grep -qE '^/bin/busybox +1007[0-9]{2} ' "$TMP/list.txt" || die "/bin/busybox 不是可执行模式"


SIZE=$(wc -c <"$OUT" | tr -d ' ')
[ "$SIZE" -lt $((8 * 1024 * 1024)) ] || die "产物 $SIZE 字节，超过 8 MiB（ESP 预算）"

$PY - "$OUT" <<'PYEOF'
import gzip, hashlib, sys
p = sys.argv[1]
raw = gzip.decompress(open(p, "rb").read())
assert raw[:6] == b"070701", "不是 cpio newc"
print("   cpio %d 字节, %d 条" % (len(raw), raw.count(b"070701")))
PYEOF

( cd "$(dirname "$OUT")" && sha256sum "$(basename "$OUT")" >"$(basename "$OUT").sha256" )

note "产物: $OUT"
note "      $SIZE 字节"
note "sha256: $(cut -d' ' -f1 "$OUT.sha256")"
echo
echo "装到机器上：bash tools/recovery-diag/deploy.sh"
