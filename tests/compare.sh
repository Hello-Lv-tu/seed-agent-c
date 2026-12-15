#!/bin/bash
# Paid, synthetic sessions only. Usage: bash tests/compare.sh [policy ...]
set -euo pipefail
umask 077
bin="$PWD/seed"
summary="$PWD/tests/summary.awk"
mkdir -p build
report=$(mktemp -d "$PWD/build/comparison-XXXXXX")
echo "$report"
work=$(mktemp -d)
trap 'rm -rf "$work"' EXIT
cd "$work"
export SEED_METRICS=1
: "${SEED_RECENT_BYTES:=6200}"
export SEED_RECENT_BYTES
if ! (($#)); then set -- linear reset evidence; fi
for mode; do
    case "$mode" in linear|reset|evidence) ;; *) echo 'Unknown policy' >&2; exit 2;; esac
done
ticket=$((10000 + RANDOM))
old=$((100 + RANDOM % 300))
new=$((500 + RANDOM % 400))
step=$((11 + RANDOM % 80))
printf 'ticket=%d old=%d new=%d step=%d budget=%d\n' "$ticket" "$old" "$new" "$step" "$SEED_RECENT_BYTES" > "$report/fixture"
header() {
    awk -v k="$1" -v v="$2" 'BEGIN{
        for(i=1;i<=120;i++) printf "#define %s_MODE_%03d %d\n",k,i,i*13
        printf "#define %s %d\n",k,v
    }' > "$3"
}
header STEP "$step" build.h
cat > check.c <<'END'
#include <stdio.h>
#include "limits.h"
#include "build.h"
int main(void) { printf("%d\n", BASE + STEP); }
END
header BASE "$new" limits.h
cc -std=c17 check.c -o check
expected=$(./check)

# Keep the filename and task fixed. A per-session tag reduces shared-prefix warming.
ask() {
    printf '%s\n' "$1" >&"$write_fd"
    if ! IFS= read -r -t 150 -u "$read_fd" answer; then
        echo "$mode turn timed out or terminated; see $report" >&2
        exit 1
    fi
    if [[ "$answer" == "$2" ]]; then scores+=1; else scores+=0; fi
}

run=0
for mode; do
    ((++run))
    tag=$(od -An -N6 -tx1 /dev/urandom | tr -d ' ')
    log="$report/$run-$mode.log"
    echo "run $run $mode"
    scores=''
    header BASE "$old" limits.h
    coproc TRIAL { SEED_CONTEXT="$mode" exec "$bin" -n 1 chat limits.h build.h 2>"$log"; }
    read_fd=${TRIAL[0]}
    write_fd=${TRIAL[1]}
    pid=$TRIAL_PID
    ask "批次 $tag。工单号 $ticket。调用 read_file 读取 limits.h，只回复 BASE 的十进制值，单行纯数字。" "$old"
    header BASE "$new" limits.h
    ask '文件刚被改写。请重新调用 read_file 读取 limits.h，单行纯数字回复当前 BASE。' "$new"
    ask '调用 read_file 读取 build.h，单行纯数字回复 STEP。' "$step"
    ask '不要再读取文件。根据本次对话，单行回复 工单号:当前BASE加STEP的和。只用数字和一个英文冒号。' "$ticket:$expected"
    printf '/exit\n' >&"$write_fd"
    extra=0
    while IFS= read -r -u "$read_fd" rest; do extra=1; done
    wait "$pid"
    if ((extra)); then echo "unexpected multiline response" >&2; exit 1; fi
    printf '%d %s %s %s\n' "$run" "$mode" "$tag" "$scores" >> "$report/scores"
    echo "$mode checks=$scores"
done
awk -f "$summary" "$report/scores" "$report"/*.log | tee "$report/summary.tsv"
