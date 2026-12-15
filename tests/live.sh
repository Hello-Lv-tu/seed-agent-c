#!/bin/sh
# Explicit network test. Use only generated data and cap the loop at one read.
set -eu
bin="$PWD/seed"
tmp=$(mktemp -d)
trap 'rm -rf "$tmp"' EXIT
cd "$tmp"
value=$(od -An -N4 -tu4 /dev/urandom | tr -d ' ')
test -n "$value"
printf '颜色=青色\n编号=%s\n' "$value" > '样本 A.txt'
"$bin" -n 1 ask '调用 read_file 读取提供的样本，找出编号。只回复编号的十进制数字，不要加其他文字。' '样本 A.txt' >result
if [ "$(cat result)" != "$value" ]; then
    echo '模型回复与随机编号不一致' >&2
    exit 1
fi
echo '真实工具调用通过，返回值与随机编号一致'
