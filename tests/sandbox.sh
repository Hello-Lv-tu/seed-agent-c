#!/bin/bash
# One command in a fresh namespace. Only work/ survives and is writable by the solver.
set -euo pipefail
root=$1
[[ $root =~ ^/tmp/seed-lab-[a-zA-Z0-9]+$ && -O $root && ! -L $root ]] || exit 2
mounts=(--bind "$root/work" /work)
memory=1073741824
mode=$2
if [[ $mode == run && -f $root/task/repair.json ]]; then mode=history; fi
case $mode in
    snapshot) action=(/bin/bash -ec 'if [[ -L $1 ]]; then exit 1
              elif [[ ! -e $1 ]]; then printf "[file missing]"
              elif [[ -f $1 ]]; then exec /usr/bin/cat -- "$1"
              else exit 1; fi' _ "$3");;
    read)   action=(/usr/bin/cat -- "$3");;
    run)    action=(/bin/bash --noprofile --norc -c "$3");;
    history|freehand) memory=3221225472
          mounts+=(--bind "$root/cache" /cache)
          if [[ -d $PWD/build/poly/tools/usr/lib/go-1.22 ]]; then
              mounts+=(--ro-bind "$PWD/build/poly/tools" /opt)
          fi
          if [[ $2 == freehand ]]; then
              action=(/usr/bin/python3 -IB /task/adapter.py)
          elif [[ $2 == run ]]; then
              action=(/bin/bash --noprofile --norc -c "$3")
          else
              action=(/bin/bash --noprofile --norc -ec "$3")
          fi;;
    poly) memory=3221225472
          mounts+=(--ro-bind "$PWD/build/poly/tools" /opt
                   --ro-bind "$PWD/build/poly/tools/hosts" /etc/hosts
                   --ro-bind "$PWD/build/poly/tools/etc/java-17-openjdk" /etc/java-17-openjdk)
          action=(/bin/bash --noprofile --norc -ec "$3");;
    verify) [[ -d $root/package ]] || exit 2;;
    judge)  mounts=(--ro-bind "$root/work" /work --ro-bind "$root/judge" /judge)
            action=(/bin/bash -ec 'test -f score.c && test ! -L score.c
                gcc -O2 -std=c17 -Wall -Werror score.c /judge/check.c -o /tmp/check
                /tmp/check');;
    *) exit 2;;
esac
timeout_flags=()
seconds=20
cpu=12
processes=128
if [[ $mode == snapshot && -f $root/task/repair.json ]]; then processes=640; fi
if [[ $mode == history || $mode == freehand ]]; then
    seconds=90
    cpu=60
    processes=640
fi
if [[ -d $root/package ]]; then source tests/warehouse-box.sh; fi
if [[ $2 == run && ${SEED_LAB_BRIEF:-0} != 0 && ! -d $root/package ]]; then
    [[ -d $root/notes && ! -L $root/notes ]] || exit 2
    mounts+=(--ro-bind "$root/notes" /journal)
fi
if [[ $mode == freehand ]]; then
    # The runtime uses the pipe for model I/O. Its bash children get /dev/null.
    [[ $3 =~ ^[1-9][0-9]{0,4}$ ]] || exit 2
    seconds=$3
else
    exec </dev/null
fi
exec timeout "${timeout_flags[@]}" -k 2 "$seconds" prlimit --as="$memory" --cpu="$cpu" --fsize=16777216 --nproc="$processes" --core=0 -- \
    bwrap --unshare-all --unshare-user --disable-userns --die-with-parent --new-session \
    --clearenv --setenv PATH /usr/bin:/bin --setenv LANG C.UTF-8 --setenv HOME /tmp \
    --ro-bind /usr /usr --symlink usr/bin /bin --symlink usr/lib /lib --symlink usr/lib64 /lib64 \
    --tmpfs /tmp --dev /dev --proc /proc --ro-bind "$root/task" /task "${mounts[@]}" \
    --chdir /work -- "${action[@]}"
