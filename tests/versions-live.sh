#!/bin/bash
# Identical scoring seed and prompts. Compare full, eager and batched histories.
set -euo pipefail
umask 077
export SEED_CASE_SEED=${SEED_CASE_SEED:-15740} SEED_REVISION_TEST=1
out=$(mktemp -d "$PWD/build/versions-XXXXXX")
echo "$out"
run() {
    local name=$1 policy=$2 threshold=$3
    SEED_RECENT_BYTES=$threshold bash tests/coding.sh "$policy" > "$out/$name"
    echo "$name"
    tail -1 "$out/$name"
}
run full linear 4096 & a=$!
run eager latest 1 & b=$!
run delayed latest 4096 & c=$!
status=0
for pid in "$a" "$b" "$c"; do wait "$pid" || status=1; done
exit "$status"
