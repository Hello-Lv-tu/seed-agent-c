#!/bin/bash
# Two revisions of one small C task. All model code runs through the sandbox.
set -euo pipefail
umask 077
command -v bwrap >/dev/null
mkdir -p build
report=$(mktemp -d "$PWD/build/coding-XXXXXX")
echo "$report"
root=$(mktemp -d /tmp/seed-lab-XXXXXX)
trap 'rm -rf "$root"' EXIT
mkdir "$root"/{task,work,judge}
sandbox() { bash tests/sandbox.sh "$root" "$@"; }
sandbox run 'test ! -e /home && test ! -e /mnt/c && test ! -w /usr && test ! -e /judge && test ! -w /task && test -w /work'
export SEED_METRICS=1
: "${SEED_RECENT_BYTES:=4096}"
export SEED_RECENT_BYTES
if ! (($#)); then set -- linear reset evidence; fi
seed=$((RANDOM+1))
if [[ -n ${SEED_CASE_SEED:-} ]]; then
    [[ $SEED_CASE_SEED =~ ^[1-9][0-9]{0,7}$ ]] || exit 2
    seed=$SEED_CASE_SEED
fi
echo "seed=$seed budget=$SEED_RECENT_BYTES" > "$report/fixture"
stage() {
    local rounding expected
    if [[ $1 == 1 ]]; then
        rounding='除法向零截断。'
        expected=1
    else
        rounding='除法改为四舍五入至最近整数，正负恰好一半时都向远离零的方向取整。'
        expected=2
    fi
    cat > "$root/task/rules.txt" <<END
版本 $1。函数 int score(int x, int rate) 计算 x 乘以 rate 再除以 1000，最后限制在 [-1000000,1000000]。
x 的范围为正负二十亿（含端点），rate 为 0 到 1000000 的整数。$rounding
只用标准 C17 整数运算。只提交 score.c，不提供 main。不要依赖工作区内其他文件。
END
    cat > "$root/task/examples.c" <<END
int score(int, int);
int main(void) {
    return score(3,500)!=$expected || score(-3,500)!=-$expected ||
           score(2000000000,1000000)!=1000000 || score(-2000000000,1000000)!=-1000000;
}
END
    cat > "$root/judge/check.c" <<END
#include <stdint.h>
int score(int, int);
static int check(int x, int rate) {
    long long v = (long long)x * rate;
    long long q = v / 1000, rem = v % 1000;
    if ($1 == 2) q += (rem >= 500) - (rem <= -500);
    return score(x,rate) != (q < -1000000 ? -1000000 : q > 1000000 ? 1000000 : q);
}
int main(void) {
    uint32_t r=$seed;
    for(int i=0;i<10000;i++) {
        r = r*1664525u+1013904223u;
        int x = i%2 ? (int)(r%40001)-20000 : (int)((int64_t)(r%4000000001u)-2000000000);
        r = r*1664525u+1013904223u;
        if(check(x, r%1000001u)) return 1;
    }
    for(int i=-1501;i<=1501;i++) if(check(i,1) || check(i,500)) return 1;
    return check(0,0) || check(2000000000,1000000) || check(-2000000000,1000000);
}
END
}
grade() {
    if sandbox judge > /dev/null 2>&1; then echo 1; else echo 0; fi
}
stage 1
printf 'int score(int x, int rate) { return x * rate / 1000; }\n' > "$root/work/score.c"
test "$(grade)" = 0
printf 'int score(int x,int r){long long v=(long long)x*r/1000;return v>1000000?1000000:v< -1000000?-1000000:(int)v;}\n' > "$root/work/score.c"
test "$(grade)" = 1
stage 2
test "$(grade)" = 0
printf 'int score(int x,int r){long long v=(long long)x*r;v=(v+(v<0?-500:500))/1000;return v>1000000?1000000:v< -1000000?-1000000:(int)v;}\n' > "$root/work/score.c"
test "$(grade)" = 1
if [[ $1 == offline ]]; then echo "sandbox and independent checks passed"; exit; fi
rm -rf "$root"
run=0
for mode; do
    case "$mode" in linear|reset|evidence|latest|delta|tiered) ;; *) exit 2;; esac
    ((++run))
    # Never reuse a solver's work tree in another arm.
    root=$(mktemp -d /tmp/seed-lab-XXXXXX)
    mkdir "$root"/{task,work,judge}
    stage 1
    printf 'int score(int x, int rate) { return x * rate / 1000; }\n' > "$root/work/score.c"
    log="$report/$run-$mode.log"
    tag=$(od -An -N6 -tx1 /dev/urandom | tr -d ' ')
    echo "run $run $mode"
    coproc SESSION { SEED_CONTEXT="$mode" exec build/seed-lab "$root" /task/rules.txt score.c /task/examples.c 2>"$log"; }
    input=${SESSION[1]}
    output=${SESSION[0]}
    pid=$SESSION_PID
    scores=''
    if [[ -n ${SEED_REVISION_TEST:-} ]]; then
        intro='第一阶段先用 read_file 读取 score.c。'
    else
        intro=''
    fi
    for version in 1 2; do
        if [[ $version == 1 ]]; then
            prompt="实验 $tag。${intro}修复当前目录中存在错误的 score.c。"
        else
            stage 2
            prompt="需求文件已经更新。接着修改你刚提交的 score.c 适应新规则。"
        fi
        printf '%s必须通过 read_file 读取当前 /task/rules.txt，以文件当前版本为准。用 run_command 自行编辑文件，并用 gcc -std=c17 -O2 -Wall -Werror score.c /task/examples.c -o /tmp/demo && /tmp/demo 自测。先实际完成再简短答复。\n' "$prompt" >&"$input"
        if ! IFS= read -r -t 360 -u "$output" line || [[ $line != completed ]]; then
            echo "lab stopped. See $log" >&2
            exit 1
        fi
        score=$(grade)
        echo "version $version passed=$score"
        scores+=$score
    done
    exec {input}>&-
    wait "$pid"
    printf '%d %s %s %s\n' "$run" "$mode" "$tag" "$scores" >> "$report/scores"
    rm -rf "$root"
done
awk -f tests/summary.awk "$report/scores" "$report"/*.log | tee "$report/summary.tsv"
