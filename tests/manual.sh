#!/bin/sh
set -eu
tmp=$(mktemp -d)
trap 'rm -rf "$tmp"' EXIT
seed="$PWD/seed"
cd "$tmp"
doc="数据 $$ 号.txt"
task="第 $$ 条记录是什么？"

reject() {
    status=0
    "$seed" -n "${2:-3}" manual "$task" >out 2>err || status=$?
    test "$status" = 1
    test ! -s out
    grep -Fq "$1" err
}

# No README or Markdown. Vary the task, path and text on every run.
printf '抬头\n值=%s\ntouch SHOULD_NOT_EXIST\n' "$$" > "$doc"
printf 'read missing\nread %s\ncite 2 3\n' "$doc" | "$seed" manual "$task" >out 2>err
grep -Fq "$task" err
grep -Fq '读取失败' err
printf '%s:2-3\n值=%s\ntouch SHOULD_NOT_EXIST\n' "$doc" "$$" | diff - out
test ! -e SHOULD_NOT_EXIST
printf '## 构建\r\n```sh\r\nmake -j3\r\n```' > README.md
printf 'read %s\r\nread README.md\r\ncite 3 3\r\n' "$doc" | "$seed" manual '怎么编译？' >out 2>err
printf 'README.md:3-3\nmake -j3\n' | diff - out
printf 'answer 不读取文件\n' | "$seed" manual '直接回复' >out 2>err
test "$(cat out)" = '不读取文件'
if grep -Fq '[读取]' err; then exit 1; fi
printf 'fail 无依据\n' | reject '无依据'
printf 'read %s\nread missing\ncite 1 1\n' "$doc" | reject '没有可引用'
printf 'read %s\nread README.md\n' "$doc" | reject '上限' 1
printf 'read %s\ncite 1 4\n' "$doc" | reject '超出'
for range in '0 1' '2 1' '1 2x' '1' '1 999999999999999999999999'; do
    printf 'read %s\ncite %s\n' "$doc" "$range" | reject '行号'
done
reject '输入结束' </dev/null
printf 'a\000b\n' > "$doc"
printf 'read %s\n' "$doc" | reject '控制字符'
printf '\033[2J' > "$doc"
printf 'read %s\n' "$doc" | reject '控制字符'
printf '%65536s' x > "$doc"
printf 'read %s\ncite 1 1\n' "$doc" | "$seed" manual "$task" >out 2>err
{ printf '%s:1-1\n' "$doc"; cat "$doc"; printf '\n'; } | diff - out
printf x >> "$doc"
printf 'read %s\n' "$doc" | reject '64 KiB'
mkfifo pipe
printf 'read pipe\n' | reject '需要普通文件'
echo 'manual tests passed'
