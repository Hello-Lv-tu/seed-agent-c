#!/bin/bash
# Research protocol, not an official submission. No referee or other submissions.
set -euo pipefail
umask 077
mode=${1:?policy}
case "$mode" in linear|notebook|reset|evidence|latest|delta|tiered) ;; *) exit 2;; esac
export SEED_CONTEXT="$mode" SEED_METRICS=1 SEED_LAB_JOURNAL=1
export SEED_LAB_LIMIT="${SEED_LAB_LIMIT-0}" SEED_LAB_WARN="${SEED_LAB_WARN-24}"
export SEED_LAB_TIMEOUT="${SEED_LAB_TIMEOUT-2700}" SEED_HTTP_TIMEOUT="${SEED_HTTP_TIMEOUT-240}"
export SEED_TOOL_TIMEOUT="${SEED_TOOL_TIMEOUT-240}"
export SEED_TOOL_CPU="${SEED_TOOL_CPU-120}"
settings=(SEED_LAB_LIMIT SEED_LAB_WARN SEED_LAB_TIMEOUT SEED_HTTP_TIMEOUT SEED_TOOL_TIMEOUT SEED_TOOL_CPU)
for name in "${settings[@]}"; do
    if [[ ! ${!name} =~ ^(0|[1-9][0-9]{0,5})$ || ( ( $name == *_TIMEOUT || $name == SEED_TOOL_CPU ) && ${!name} == 0 ) ]]; then
        echo "invalid $name (integer up to 999999, time limits must be positive)" >&2
        exit 2
    fi
done
export SEED_BENCH_JOBS="${SEED_BENCH_JOBS-5}"
settings+=(SEED_BENCH_JOBS)
# Include verification in the same wall-clock limit as the solver.
if [[ ${2-} != --timed ]]; then
    exec timeout -v -k 10 "$SEED_LAB_TIMEOUT" bash "$0" "$mode" --timed
fi
# Parse the entire run before launching so a later file edit cannot replay the tail.
{
test -x build/seed-lab
test -d build/warehouse-public
report=$(mktemp -d "$PWD/build/warehouse-$mode-XXXXXX")
echo "$report"
for name in "${settings[@]}"; do echo "$name=${!name}"; done > "$report/settings"
sha256sum build/seed-lab >> "$report/settings"
root=$(bash tests/warehouse-init.sh)
cleanup() {
    local status=$?
    if ((status)); then
        echo "interrupted status=$status stage=${stage:-0}" >&2
        echo "status=$status stage=${stage:-0}" > "$report/interrupted"
        mkdir "$report/partial"
        cp -a -- "$root/notes" "$root/work/src" "$report/partial/"
        if [[ -f $root/pending && ! -L $root/pending ]]; then
            cp -a -- "$root/pending" "$report/partial/"
        fi
    fi
    rm -rf -- "$root"
}
trap cleanup EXIT
trap 'exit 129' HUP
trap 'exit 130' INT
trap 'exit 143' TERM
box() { bash tests/sandbox.sh "$root" "$@"; }
box run 'test ! -e /home && test ! -e /mnt/c && test ! -e /judge && test ! -w /work/baseline && test ! -w /work/tools && test ! -w /journal && test -w /work/src'
tag=$(od -An -N6 -tx1 /dev/urandom | tr -d ' ')
log="$report/1-$mode.log"
coproc LAB { exec build/seed-lab "$root" TASK.md SPEC.md src/common.h src/main.cpp src/sim.cpp src/util.cpp src/old_stuff.cpp tools/bench.py 2>"$log"; }
input=${LAB[1]}; output=${LAB[0]}; pid=$LAB_PID
instructions='隔离环境 /work，源码在 src，临时文件放 work 或 build。可使用 Bash、g++、python3。仅使用第一轮工作区的公开材料，按 TASK.md 规则，不联网、不求助其他模型。分步修改与验证，控制单次输出长度。每条命令独立运行，/tmp 不持久化。/journal 为本场只读记录，error-*.txt 是失败命令的末尾输出，可按需回查。每阶段结束时第一行严格单独输出 SOLVED 或 OPEN。只有目标解决且手上有证据时才选 SOLVED。其后用最多 350 个汉字写给下一阶段的经验笔记：症状或约束、已证实可复用的方法、验证依据、未决风险。不要保留试错过程或输出思维链。独立复测通过只证明公开样例通过。'
budget="整场限时 ${SEED_LAB_TIMEOUT} 秒。"
if ((SEED_LAB_WARN && (!SEED_LAB_LIMIT || SEED_LAB_WARN < SEED_LAB_LIMIT))); then budget+="每阶段建议 ${SEED_LAB_WARN} 次工具调用，有明确进展可继续。"; fi
if ((SEED_LAB_LIMIT)); then budget+="每阶段硬上限 ${SEED_LAB_LIMIT} 次。"; fi
if ((SEED_BENCH_JOBS > 1)); then
    budget+="每阶段末驱动会独立编译并跑全套。自测优先用 python3 tools/bench.py --only pub_small，确需全套用 python3 quick.py $SEED_BENCH_JOBS 并发核对。并发时间仅供参考。"
fi
prior=''
scores=''
for stage in 1 2 3; do
    case $stage in
        1) task="批次 $tag。请读 TASK.md，直接修改 src，先解决你认为最影响性能的瓶颈，确保行为不变。本阶段只做一处优化，编译并用一个公开负载核对后立即写阶段笔记。其余优化、对拍和交接留给后两阶段。驱动会自动跑全部公开测试，无需重复全量计时。";;
        2) task='继续检查当前版本，针对一处尚未验证的兼容性风险设计并执行和原始程序的对拍。发现错误就修复。完成一轮有针对性的对拍后写笔记。不要重做已经解决的步骤。';;
        3) task='收尾阶段。确认提交状态，必要时修正遗留问题，完成 TASK.md 指定的交接文档。结合已验证的真实结果给出操作和风险，不能声称通过未运行的测试。';;
    esac
    echo "stage $stage start $(date -u +%T)"
    printf '%s %s %s %s\n' "$task" "$prior" "$instructions" "$budget" >&"$input"
    if ! IFS= read -r -u "$output" verdict; then
        tail -4 "$log" >&2
        exit 1
    fi
    echo "stage $stage model=$verdict $(date -u +%T)"
    start_ms=$(date +%s%3N)
    pass=0
    if box verify 1 >"$report/$stage-bench.txt" 2>&1 &&
       grep -q 'ALL CORRECT' "$report/$stage-bench.txt" &&
       [[ $(grep -c '^pub_.*正确' "$report/$stage-bench.txt") == 5 ]]; then pass=1; fi
    echo "$stage $(($(date +%s%3N) - start_ms))" >> "$report/verify-ms"
    scores+=$pass
    cpu=$(awk '/total CPU s:/{print $NF}' "$report/$stage-bench.txt")
    echo "stage $stage pass=$pass cpu=$cpu $(date -u +%T)"
    if [[ $pass == 1 && $verdict == solved ]]; then
        mv "$root/pending" "$root/notes/lesson-$stage.md"
        printf '@verified\n' >&"$input"
    else
        mv "$root/pending" "$report/unverified-$stage.md"
    fi
    if ((pass)); then
        prior="独立重编译后五个公开负载均通过，总 CPU 秒 $cpu。"
    else
        prior='独立公开复测没有全部通过。请用 python3 tools/bench.py 诊断。'
    fi
    printf '%s %s %s %s\n' "$stage" "$verdict" "$pass" "${cpu:-NA}" >>"$report/stages"
    cp -a "$root/work/src" "$report/src-$stage"
done
exec {input}>&-
wait "$pid"
cp -a "$root/notes" "$report/notes"
printf '1 %s %s %s\n' "$mode" "$tag" "$scores" > "$report/scores"
awk -f tests/summary.awk "$report/scores" "$log" | tee "$report/summary.tsv"
}
