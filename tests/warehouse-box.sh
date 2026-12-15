#!/bin/bash
# This file is sourced by sandbox.sh only for a staged public contestant package.
mounts=(--ro-bind "$root/package" /work)
case $2 in
    verify)
        mounts+=(--ro-bind "$root/work/src" /work/src --tmpfs /work/build)
        if [[ -f $root/package/quick.py && $3 == 1 ]]; then
            action=(/usr/bin/python3 quick.py "${SEED_BENCH_JOBS:-5}")
        else
            action=(/usr/bin/python3 tools/bench.py --repeat "$3")
        fi
        ;;
    run|read|snapshot)
        mounts+=(--bind "$root/work/src" /work/src --bind "$root/work/build" /work/build
                 --bind "$root/work/scratch" /work/work --ro-bind "$root/notes" /journal)
        ;;
    *) exit 2;;
esac
seconds=${SEED_TOOL_TIMEOUT-240}
[[ $seconds =~ ^[1-9][0-9]{0,5}$ ]] || exit 2
timeout_flags=(--foreground)
cpu=${SEED_TOOL_CPU-120}
[[ $cpu =~ ^[1-9][0-9]{0,5}$ ]] || exit 2
