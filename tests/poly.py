"""Replay two independent source changes per upstream suite inside Bubblewrap."""
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
import json
import os
import re
import shutil
import sys
import tempfile
import time

from trials import box, workspace

ROOT = Path("build/poly")
JAVA = "src/main/java/org/apache/commons/codec/"
# A site is (source, exact original, regression). Probes are only in the tracing build.
SITES = {
    "py": [("more_itertools/recipes.py", "return list(islice(iterable, n))", "return list(islice(iterable, max(0, n-1)))"),
           ("more_itertools/more.py", "for item in iterable:\n        return item\n    if default is _marker:", "for item in iterable:\n        return None\n    if default is _marker:")],
    "js": [("modules/first.js","if (n == null || guard) return array[0];","if (n == null || guard) return array[1];"),
           ("modules/size.js","if (obj == null) return 0;", "if (obj == null) return 1;")],
    "ts": [("src/addDays/index.ts","_date.setDate(_date.getDate() + amount);","_date.setDate(_date.getDate() - amount);"),
           ("src/addYears/index.ts","return addMonths(date, amount * 12);","return addMonths(date, amount * 11);")],
    "java":[(JAVA+"binary/Hex.java","out[i] = (byte) (f & 0xFF);","out[i] = (byte) (f & 0x7F);"),
            (JAVA+"language/Soundex.java","return new String(out);","return new String(out).trim() + \"0\";")],
    "go":[("uuid.go","return u[6] >> 4","return u[6] >> 3"),("sql.go","return u.String(), nil",'return "0" + u.String(), nil')],
    "rs":[("src/eval.rs","if ver.pre.is_empty() {","if !ver.pre.is_empty() {"),
          ("src/parse.rs","if value == 0 && len > 0 {","if value == 0 && len > 1 {")],
    "c":[("cJSON.c","item->valuedouble = number;","item->valuedouble = number + 1;"),
         ("cJSON_Utils.c","return get_item_from_pointer(object, pointer, false);","return NULL;")],
    "cpp":[("include/rapidjson/internal/itoa.h","if (value < 10000) {","if (value == 1) value = 2;\n    if (value < 10000) {"),
           ("include/rapidjson/internal/dtoa.h","RAPIDJSON_ASSERT(maxDecimalPlaces >= 1);","if (value == 0.0) value = 1.0;\n    RAPIDJSON_ASSERT(maxDecimalPlaces >= 1);")]
}
GROUPS = {
    "py":"more.ChunkedTests more.FirstTests more.LastTests more.WindowedTests more.SplitAtTests more.DivideTest recipes.TakeTests recipes.NthTests recipes.PairwiseTests recipes.GrouperTests recipes.UniqueEverseenTests recipes.FlattenTests",
    "js":"arrays chaining collections utility",
    "ts":"addDays subDays addWeeks subWeeks addMonths subMonths addYears subYears startOfMonth endOfMonth isMonday isTuesday",
    "java":"binary.Hex binary.BinaryCodec binary.StringUtils binary.Base32 binary.Base64 language.Soundex language.RefinedSoundex language.Metaphone",
    "go":"FromBytes FromString UnmarshalText MarshalBinary MarshalText FromHexChar SQL NullUUID UUID Must TimeFromTimestamp TimestampFromV1 TimestampFromV6",
    "rs":"identifier version version_req",
    "c":"parse_number parse_array parse_object parse_string parse_value print_array print_number print_string print_value compare_tests minify_tests old_utils_tests misc_utils_tests",
    "cpp":"itoa dtoa biginteger stringbuffer strfunc writer prettywriter encodings"
}
PROBE = {
    "py": 'print("TRACE@", file=__import__("sys").stderr)\n    ',
    "js": 'console.error("TRACE@"); ',
    "ts": 'console.error("TRACE@"); ',
    "java": 'System.err.println("TRACE@"); ',
    "go": 'println("TRACE@")\n\t',
    "rs": 'eprintln!("TRACE@"); ',
    "c": 'fprintf(stderr,"TRACE@\\n"); ',
    "cpp": 'static bool traced = false; if (!traced) { traced = true; fprintf(stderr,"TRACE@\\n"); } '
}
ENV = """export PATH=/opt/node/bin:/opt/usr/lib/go-1.22/bin:/opt/usr/lib/jvm/java-17-openjdk-amd64/bin:/opt/usr/bin:$PATH
export LD_LIBRARY_PATH=/opt/usr/lib/x86_64-linux-gnu
export GOMAXPROCS=2 GO111MODULE=off GOCACHE=/work/.gocache CGO_ENABLED=0
export TZ=UTC
export JAVA_TOOL_OPTIONS="-Xmx128m -Xms16m -XX:ActiveProcessorCount=2 -XX:+UseSerialGC -XX:ReservedCodeCacheSize=32m -XX:CompressedClassSpaceSize=32m"
export CLASSPATH="/work/out:/opt/usr/share/java/*"
"""
BUILD = {
    "c":"""test -f unity.o || gcc -c tests/unity/src/unity.c -o unity.o
for t in GROUPS_LIST; do extra=''; case $t in *utils*) extra=cJSON_Utils.c;; esac
 gcc tests/$t.c unity.o $extra -lm -o out/$t
done""",
    "cpp":"""g=/opt/usr/src/googletest/googletest
test -f gtest.o || g++ -std=c++17 -I$g/include -I$g -c $g/src/gtest-all.cc -o gtest.o
for t in GROUPS_LIST; do
 g++ -std=c++17 -w -I$g/include -Iinclude -c test/unittest/${t}test.cpp -o out/$t.o
done
g++ -std=c++17 -I$g/include -Iinclude test/unittest/unittest.cpp out/*.o gtest.o -pthread -o out/tests""",
    "rs":"""rustc -C strip=debuginfo -C linker=gcc --edition 2018 --cfg 'feature="std"' --crate-name semver --crate-type lib src/lib.rs -o out/libsemver.rlib
for t in GROUPS_LIST; do rustc -C strip=debuginfo -C linker=gcc --edition 2018 --test tests/test_$t.rs --extern semver=out/libsemver.rlib -o out/$t; done""",
    "go":"go test -vet=off -c -o out/tests .",
    "java":"""d=src/test/java/org/apache/commons/codec
javac -encoding UTF-8 -d out -sourcepath src/main/java:src/test/java $(for t in GROUPS_LIST; do echo "$d/${t//.//}Test.java"; done)""",
    "ts":"test -L node_modules || ln -s /opt/node_modules node_modules",
    "js":"""echo '{"main":"underscore-umd.js"}' > package.json""",
    "py":":"
}
COMMAND = {
    "py":"python3 -B -m unittest -v tests.test_@",
    "c":"out/@",
    "cpp":"out/tests --gtest_filter='@.*'",
    "go":"out/tests -test.v -test.run '^Test@$'",
    "rs":"out/@ --nocapture --test-threads=1",
    "java":"java org.junit.runner.JUnitCore org.apache.commons.codec.@Test",
    "ts":"node --disable-wasm-trap-handler --max-old-space-size=160 /opt/node_modules/vitest/vitest.mjs run src/@/test.ts --pool=forks --poolOptions.forks.singleFork --no-file-parallelism --no-cache",
    "js":"""node --disable-wasm-trap-handler --max-old-space-size=160 -e "
global.QUnit=require('./test/vendor/qunit.js');
QUnit.on('testEnd', r=>{if(r.status=='failed') console.error(r.name, r.errors[0].message)});QUnit.on('runEnd', r=>{console.log('count='+r.testCounts.total+' failed='+r.testCounts.failed);process.exitCode=r.testCounts.failed?1:0});
import('./modules/index-default.js').then(m=>{
 require.cache[require.resolve('./underscore-umd.js')]={exports:m.default};
 require('./test/@.js'); QUnit.start();
})" """
}
COUNTS = {"py":r"Ran (\d+) test", "js":r"count=(\d+)", "c":r"(\d+) Tests ",
          "cpp":r"Running (\d+) test", "java":r"OK \((\d+) test", "rs":r"running (\d+) test",
          "ts":r"Tests\s+(\d+) passed"}
FAILURES = {
    "py": r"^FAILED \((?:failures|errors)=[1-9]",
    "js": r"^count=\d+ failed=[1-9]",
    "ts": r"^\s*Tests\s+[1-9]\d* failed",
    "java": r"^Tests run: \d+,\s+Failures: [1-9]",
    "go": r"^--- FAIL: Test",
    "rs": r"^test result: FAILED\.",
    "cpp": r"^\[  FAILED  \] [1-9]\d* test",
    "c": r"^\d+ Tests ([1-9]\d*) Failures \d+ Ignored",
}

CPP = dict(itoa="itoa", dtoa="dtoa", biginteger="BigInteger", stringbuffer="StringBuffer",
           strfunc="StrFunc",writer="Writer",prettywriter="PrettyWriter",encodings="EncodingsTest")


def execute(root, cmd):
    r = box(root, "poly", ENV+cmd)
    return r.returncode, (r.stdout+r.stderr).decode(errors="replace")


def install(root, lang):
    shutil.copytree(ROOT/"sources"/lang,root/"work",dirs_exist_ok=True)
    (root/"work/out").mkdir(exist_ok=True)


def change(root, lang, mask):
    for i,(file,old,new) in enumerate(SITES[lang]):
        text = (ROOT/"sources"/lang/file).read_text()
        if old not in text:
            raise ValueError(file)
        rep = PROBE[lang].replace("@",str(i))+old if mask=="trace" else new if mask & (1<<i) else old
        (root/"work"/file).write_text(text.replace(old,rep,1))


def build(root,lang):
    recipe = BUILD[lang].replace("GROUPS_LIST", GROUPS[lang])
    for part in recipe.split("\nfor t in ") if lang=="cpp" else [recipe]:
        if lang=="cpp" and not part.startswith("g="):
            part = "g=/opt/usr/src/googletest/googletest\nfor t in "+part
        code,log = execute(root,part)
        if code:
            raise RuntimeError(f"{lang} build {code} {log[:900]}")


def run(root,lang,t):
    cmd = COMMAND[lang].replace("@", CPP[t] if lang=="cpp" else t)
    if lang in ("js", "ts"):
        # Keep Node/Vitest worker pools small on hosts with many logical CPUs.
        cores = ",".join(map(str, sorted(os.sched_getaffinity(0))[:2]))
        cmd = f"taskset -c {cores} env MALLOC_ARENA_MAX=2 RAYON_NUM_THREADS=2 {cmd}"
    code,log = execute(root,cmd)
    clean = re.sub(r"\x1b\[[0-9;]*m","",log)
    if lang=="go":
        count = len(re.findall(r"^=== RUN ",clean,re.M))
    else:
        match = re.search(COUNTS[lang],clean)
        count = int(match[1]) if match else 0
    if code:
        failure = re.search(FAILURES[lang], clean, re.M)
        if not failure or code != (int(failure[1]) if lang=="c" else 101 if lang=="rs" else 1):
            raise RuntimeError(f"{lang}/{t} exit={code} {clean[:400]} {clean[-600:]}")
    return code, count, log


def measure(root, lang, groups, trace=False):
    start = time.monotonic()
    counts, hits, failed, size = {}, {}, [], 0
    for t in groups:
        code, n, log = run(root, lang, t)
        size += len(log.encode())
        if code:
            if trace:
                raise RuntimeError(f"probe failed in {lang}/{t} {log[-500:]}")
            failed.append(t)
        elif not n:
            raise RuntimeError(f"unrecognized {lang}/{t}: {log[-320:]}")
        counts[t] = n
        hits[t] = [i for i in range(2) if f"TRACE{i}" in log]
    return dict(counts=counts, hits=hits, failed=failed, size=size, sec=round(time.monotonic()-start,3))


def replay(out, lang):
    groups = GROUPS[lang].split()
    with workspace() as root:
        install(root, lang)
        change(root, lang, "trace")
        start = time.monotonic()
        build(root, lang)
        probe_build_s = round(time.monotonic()-start,3)
        trace = measure(root, lang, groups, True)
        deps = trace["hits"]
        print(lang, "traced", sum(trace["counts"].values()), deps, flush=True)
        if not all(any(i in v for v in deps.values()) for i in range(2)):
            raise ValueError("uncovered probe")
        rows = []
        previous = 0
        cache = set()
        for seq, mask in enumerate([0,1,3,2,0,3,0]):
            changed = mask ^ previous
            affected = [t for t in groups if not seq or any(changed & (1<<i) for i in deps[t])]
            change(root, lang, mask)
            start = time.monotonic()
            build(root, lang)
            build_s = round(time.monotonic()-start,3)
            if seq % 2:
                part = measure(root, lang, affected)
                full = measure(root, lang, groups)
            else:
                full = measure(root, lang, groups)
                part = measure(root, lang, affected)
            cache.difference_update(affected)
            cache.update(part["failed"])
            if not mask and (full["failed"] or full["counts"] != trace["counts"]):
                raise ValueError(f"baseline mismatch {lang}: {full['failed']}")
            if mask and not full["failed"]:
                raise ValueError(f"undetected mutation {lang}/{mask}")
            rows.append(dict(mask=mask, changed=changed, selected=affected,
                             full=full["failed"], selected_failed=part["failed"], reused_result=sorted(cache),
                             missed=sorted(set(full["failed"])-cache),
                             stale=sorted(cache-set(full["failed"])),
                             build_s=build_s, full_s=full["sec"], selected_s=part["sec"],
                             full_bytes=full["size"], selected_bytes=part["size"]))
            previous = mask
            print(lang, seq, mask, len(affected), full["failed"], rows[-1]["missed"], flush=True)
        report = dict(groups=trace["counts"], dependencies=deps, trace_s=trace["sec"], probe_build_s=probe_build_s, rows=rows)
        (out/(lang+".json")).write_text(json.dumps(report,indent=2))


if __name__ == "__main__":
    languages = sys.argv[1:] or list(SITES)
    if not set(languages) <= set(SITES) or len(set(languages)) != len(languages):
        sys.exit("choose unique suites from: " + " ".join(SITES))
    folder = Path(tempfile.mkdtemp(prefix="poly-run-",dir="build"))
    print(folder,flush=True)
    with ThreadPoolExecutor(int(os.getenv("POLY_JOBS", "4"))) as pool:
        jobs = {k:pool.submit(replay,folder,k) for k in languages}
        for k, job in jobs.items():
            if job.exception():
                print(k,repr(job.exception()),flush=True)
    if any(j.exception() for j in jobs.values()):
        sys.exit(1)
