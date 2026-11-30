#!/usr/bin/env bash
# 把本仓 patches/orangefox/ 下的补丁应用到一棵 OrangeFox（TeamWin 12.1）源码树。
#
# 用法：
#   bash scripts/orangefox-apply-patches.sh <OrangeFox源码树>
#   bash scripts/orangefox-apply-patches.sh <OrangeFox源码树> --check   # 只检查，不改动
#
# ★ 为什么这些补丁不放 patches/android/：
#   patches/android/<目录>/ 由 scripts/crdroid-tree-fixes.py 按其中的 PROJECTS 表
#   映射成 crDroid 树里的项目路径，并且【遇到未登记目录会直接退出 1】。而这里的
#   目标是 OrangeFox 自己的 bootable/recovery，与 crDroid 树里同名项目不是同一份
#   代码 —— 它没有 partitionmanager.cpp，登记进 PROJECTS 反而会让 crDroid 构建失败。
#   所以另立顶层目录与消费者，两边互不干扰。
#
# 幂等：已经打上的补丁会被跳过（用反向 --check 判定），可以反复跑。
#
# ⚠️ 与 crdroid-tree-fixes.py 一致，这里【不接受 fuzz】：OrangeFox 树是
#   orangefox_sync.sh 同步下来的干净树，打不上就是上游动了，应当大声报错。
set -uo pipefail

REPO=$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)
TREE=${1:-}
MODE=${2:-apply}
PROJECT=bootable/recovery

[ -n "$TREE" ] || { echo "用法: $0 <OrangeFox源码树> [--check]" >&2; exit 2; }
[ -d "$TREE/$PROJECT" ] || {
    echo "✗ $TREE/$PROJECT 不存在 —— 这看着不像同步好的 OrangeFox 源码树" >&2; exit 2; }

TREE=$(cd "$TREE" && pwd)
PROJ="$TREE/$PROJECT"

gitp() { git -C "$PROJ" "$@"; }

gitp rev-parse --git-dir >/dev/null 2>&1 || {
    echo "✗ $PROJ 不是 git 仓库，无法判定补丁是否已打上" >&2; exit 2; }

# ⚠️ `git apply` 把补丁里的路径解释成【仓库根】下的相对路径，不是当前目录。
#   `repo sync` 出来的 OrangeFox 树里 bootable/recovery 是独立仓库，前缀为空，
#   补丁路径直接可用；若那棵树整棵只是一个仓库，bootable/recovery 就退化成子
#   目录，必须补 --directory 前缀，否则每个补丁都会被当成"文件不存在"而 Skipped
#   —— 而 Skipped 的退出码是 0，正反两个方向都"成功"，会被误判成"已打过"。
PREFIX=$(gitp rev-parse --show-prefix)
DIRARG=()
[ -n "$PREFIX" ] && DIRARG=("--directory=$PREFIX")

# 只考虑补丁涉及的文件在源文件里的路径，用来做存在性核对
targets() { sed -n 's|^diff --git a/\(.*\) b/.*|\1|p' "$1"; }

fail=0
n_ok=0
n_skip=0
for p in "$REPO"/patches/orangefox/*.patch; do
    # 没有补丁时 glob 原样返回，跳过
    [ -f "$p" ] || continue
    name=$(basename "$p")

    # 前置核对：补丁要改的文件必须真实存在。
    # git apply --check 对「文件不存在」的补丁两个方向都返回 0，只打印
    # Skipped patch，不先查一遍的话，指错树会静默报成"已打过"。
    missing=""
    while read -r f; do
        [ -n "$f" ] || continue
        [ -f "$PROJ/$f" ] || missing="$missing $f"
    done <<< "$(targets "$p")"
    if [ -n "$missing" ]; then
        echo "  ✗ $name：目标文件不存在 ——$missing"
        echo "      这棵树不是该补丁对应的 $PROJECT" >&2
        fail=$((fail + 1))
        continue
    fi

    if gitp apply "${DIRARG[@]}" --check -R "$p" >/dev/null 2>&1; then
        echo "  = $name：已打过"
        n_skip=$((n_skip + 1))
        continue
    fi

    if [ "$MODE" = "--check" ]; then
        if gitp apply "${DIRARG[@]}" --check "$p" >/dev/null 2>&1; then
            echo "  - $name：待打（--check 模式，未改动）"
        else
            echo "  ✗ $name：打不上 —— 上游 $PROJECT 的代码已变"
            fail=$((fail + 1))
        fi
        continue
    fi

    if out=$(gitp apply "${DIRARG[@]}" "$p" 2>&1); then
        echo "  + $name：已打上"
        n_ok=$((n_ok + 1))
    else
        echo "  ✗ $name：打不上"
        echo "$out" | sed 's/^/      /'
        fail=$((fail + 1))
    fi
done

if [ "$fail" -ne 0 ]; then
    echo "✗ $fail 个补丁失败" >&2
    exit 1
fi
if [ "$MODE" = "--check" ]; then
    echo "✓ patches/orangefox/ 与 $PROJECT 一致"
else
    echo "✓ 完成（新打 $n_ok，已有 $n_skip）"
fi
