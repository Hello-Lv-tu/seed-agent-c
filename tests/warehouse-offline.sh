#!/bin/bash
# Exercise deadlines and recovery in a private fixture, without a profile or network.
set -euo pipefail
here=$PWD
dir=$(mktemp -d)
trap 'rm -rf -- "$dir"' EXIT
cd "$dir"
ln -s "$here/tests" tests
mkdir -p build/warehouse-public/{src,tools,baseline}
echo sample > build/warehouse-public/src/sample
cat > build/seed-lab <<'MOCK'
#!/bin/bash
set -eu
read -r task
if [[ ${PAIR_TEST:-} ]]; then
    echo "$1" > "$SEED_CONTEXT.started"
    for ((i=0; i<100; i++)); do
        if [[ -s linear.started && -s notebook.started ]]; then
            touch "$SEED_CONTEXT.overlap"
            exit 1
        fi
        sleep .02
    done
    exit 1
fi
echo "$$" > solver.pid
echo note > "$1/notes/error-1.txt"
echo OPEN > "$1/pending"
ln -s /dev/null "$1/work/src/link"
exec sleep 30
MOCK
chmod +x build/seed-lab
export SEED_PROFILE=/dev/null
rc=0
SEED_HTTP_TIMEOUT=0 bash tests/warehouse.sh linear > invalid 2>&1 || rc=$?
[[ $rc == 2 && ! -s solver.pid ]]
rc=0
SEED_LAB_TIMEOUT=2 bash tests/warehouse.sh linear > run 2>&1 || rc=$?
[[ $rc == 124 ]] || { cat run; exit 1; }
report=$(head -1 run)
test -s "$report/interrupted"
test -L "$report/partial/src/link"
grep -qx OPEN "$report/partial/pending"
grep -qx note "$report/partial/notes/error-1.txt"
grep -qx sample "$report/partial/src/sample"
if kill -0 "$(cat solver.pid)" 2>/dev/null; then echo 'solver still running'; exit 1; fi
root=$(bash tests/warehouse-init.sh)
trap 'rm -rf -- "$dir" "$root"' EXIT
rc=0
SEED_TOOL_TIMEOUT=1 bash tests/sandbox.sh "$root" run 'sleep 30' || rc=$?
[[ $rc == 124 ]]
# A synchronized pair must overlap in two distinct workspaces, then propagate failure.
if PAIR_TEST=1 make -s -f "$here/Makefile" -o build/seed-lab warehouse-pair-live > pair.log 2>&1; then exit 1; fi
[[ -e linear.overlap && -e notebook.overlap ]]
[[ $(cat linear.started) != "$(cat notebook.started)" ]]
echo "warehouse timeout, recovery and pair overlap passed"
