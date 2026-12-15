#!/bin/bash
set -eu
umask 077
jobs=${SEED_BENCH_JOBS-1}
[[ $jobs =~ ^[1-5]$ ]] || { echo "SEED_BENCH_JOBS must be 1..5" >&2; exit 2; }
root=$(mktemp -d /tmp/seed-lab-XXXXXX)
trap 'rm -rf "$root"' ERR
mkdir -p "$root"/{task,notes,work/build,work/scratch}
cp -r build/warehouse-public "$root/package"
if ((jobs > 1)); then
    cp tests/warehouse-quick.py "$root/package/quick.py"
fi
mv "$root/package/src" "$root/work/src"
mkdir "$root/package"/{build,work,src}
printf '{"start_unix":%s}\n' "$(date +%s)" > "$root/package/.clock_start.json"
echo "$root"
