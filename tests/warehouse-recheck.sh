#!/bin/bash
# Prepare the new ground truth once and recheck both submissions concurrently.
set -euo pipefail
umask 077
export SEED_BENCH_JOBS=${SEED_BENCH_JOBS-5}
[[ $# == 3 && $1 =~ ^[0-9]+$ ]] || { echo "usage: $0 seed report-A report-B" >&2; exit 2; }
seed=$1
for report in "$2" "$3"; do
    [[ -s $report/summary.tsv && -d $report/src-3 && ! -L $report/src-3 ]]
done
out=$(mktemp -d "$PWD/build/recheck-XXXXXX")
echo "$out"
printf 'seed=%s\nA=%s\nB=%s\n' "$@" > "$out/inputs"
root=$(bash tests/warehouse-init.sh)
trap 'rm -rf -- "$root"' EXIT
box() { bash tests/sandbox.sh "$root" "$@"; }
# Only the unmodified public package is mounted during generation.
box run "set -eu
    g++ -O2 -std=c++20 baseline/*.cpp -o build/ref
    printf '%s\\n' workloads/public/pub_*.in | xargs -P5 -n1 bash -ec '
        name=\$(basename \"\$1\" .in)
        python3 tools/gen.py \"\$name\" $seed > work/\"\$name.in\"
        python3 tools/check_input.py work/\"\$name.in\" --full
        build/ref < work/\"\$name.in\" > work/\"\$name.out\"
    ' _" > "$out/generation.txt"
[[ $(grep -cx OK "$out/generation.txt") == 5 ]]
# Each check gets its own isolated /work/src and /work/build.
check() (
    set -eu
    local name=$1 report=$2
    local fresh=$root/work/scratch
    root=$(bash tests/warehouse-init.sh)
    trap 'rm -rf -- "$root"' EXIT
    mv "$root/work/src" "$root/original"
    cp -a -- "$report/src-3" "$root/work/src"
    mv "$root/package/workloads/public" "$root/published"
    cp -a -- "$fresh" "$root/package/workloads/public"
    box verify 1 > "$out/$name-fresh.txt" 2>&1
    grep -q 'ALL CORRECT' "$out/$name-fresh.txt"
    [[ $(grep -c '^pub_.*正确' "$out/$name-fresh.txt") == 5 ]]
    echo "$name fresh 5/5"
)
check A "$2" &
a=$!
check B "$3" &
b=$!
failed=0
wait "$a" || failed=1
wait "$b" || failed=1
exit "$failed"
