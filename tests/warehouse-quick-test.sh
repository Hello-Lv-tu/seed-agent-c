#!/bin/bash
# Uses public measure.py without executing any model output.
set -euo pipefail
export SEED_BENCH_JOBS=5
root=$(bash tests/warehouse-init.sh)
trap 'rm -rf -- "$root"' EXIT
mv "$root/package/workloads/public" "$root/original"
cases="$root/package/workloads/public"
mkdir "$cases"
mv "$root/work/src" "$root/pristine"
mkdir "$root/work/src"
for n in {1..5}; do
    echo "$n" > "$cases/pub_$n.in"
    printf '%s\r\n' "$n" > "$cases/pub_$n.out"
done
echo '#include <iostream>
int main(){int n;std::cin>>n;std::cout<<n<<"\n";}' > "$root/work/src/example.cpp"
verify() { bash tests/sandbox.sh "$root" verify 1 > "$root/log"; }
verify
grep -qx 'ALL CORRECT' "$root/log"
echo 9 > "$cases/pub_4.out"
if verify; then exit 1; fi
grep -q '^pub_4 错误' "$root/log"
echo 'parallel verification passed'
