#!/bin/sh
set -eu
d=$(mktemp -d)
trap 'rm -rf "$d"' EXIT
SEED_METRICS=1 SEED_CONTEXT=linear ./build/test-model > /dev/null 2>"$d/model"
grep -Fq '"hit":null,"miss":null' "$d/model"
grep -Fq '"hit":0,"miss":21' "$d/model"
grep -Fq '"name":"run_command"' "$d/model"
if grep -Eq 'not found|test-only|immutable task|问题|example.invalid|完成|pwd' "$d/model"; then
    exit 1
fi
printf '1 linear test 00\n' > "$d/scores"
# Aggregation should preserve both a zero and an unavailable measurement.
head -1 "$d/model" > "$d/1-linear.log"
awk -f tests/summary.awk "$d/scores" "$d/1-linear.log" > "$d/report"
grep -q 'NA' "$d/report"
echo 'metrics tests passed'
