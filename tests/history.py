"""Replay pinned first-parent histories. Only upstream tests enter the work tree."""
from concurrent.futures import ThreadPoolExecutor
import io
import json
import os
from pathlib import Path
import shutil
import subprocess as sp
import sys
import tarfile
import tempfile
import time

from trials import workspace

ROOT = Path("build/history")
PROJECTS = {
    "py": ("more-itertools/more-itertools", "a54fa18cd4c8be04382216eb026ec686fda69e3d", 27),
    "go": ("google/go-cmp", "9b12f366a942ebc7254abc7f32ca05068b455fb7", 17),
}
ENV = """export PATH=/opt/usr/lib/go-1.22/bin:$PATH
export GOCACHE=/cache/go GO111MODULE=on GOTOOLCHAIN=local GOPROXY=off GOMAXPROCS=2 CGO_ENABLED=0
export MALLOC_ARENA_MAX=2 PYTHONHASHSEED=0 TZ=UTC
"""


def git(lang, *args):
    repo = PROJECTS[lang][0]
    local = ROOT/repo.split("/")[-1]
    return sp.check_output(["git", "-C", local, *args])


def setup():
    ROOT.mkdir(parents=True, exist_ok=True)
    for lang, (repo, tip, count) in PROJECTS.items():
        local = ROOT/repo.split("/")[-1]
        if not local.exists():
            sp.run(["git", "init", "-q", local], check=True)
        if sp.run(["git", "-C", local, "cat-file", "-e", tip], stderr=sp.DEVNULL).returncode:
            sp.run(["git", "-C", local, "fetch", "--depth", str(count),
                    f"https://github.com/{repo}.git", tip], check=True, timeout=120)
        steps(lang)


def steps(lang):
    _, tip, count = PROJECTS[lang]
    commits = git(lang, "rev-list", "--first-parent", f"--max-count={count}", tip).decode().splitlines()[::-1]
    if len(commits) != count:
        raise ValueError("incomplete history")
    plan = []
    for i, rev in enumerate(commits):
        if rev.startswith(("69dbc33", "c0ede7f", "e5e0765", "a97318b")):
            plan.append((commits[i-1], rev, "tests-first"))
        plan.append((rev, None, "commit"))
    plan.extend([(tip, None, "restart"), (commits[0], None, "rollback"), (tip, None, "restore")])
    return plan


def stage(lang, root, rev, tests):
    for ref in [rev] + ([tests] if tests else []):
        archive = git(lang, "archive", ref)
        with tarfile.open(fileobj=io.BytesIO(archive)) as tar:
            for entry in tar:
                if ref != rev and not (entry.name.startswith("tests/") or entry.name.endswith("_test.go")
                                      or "/testdata/" in entry.name):
                    continue
                if entry.isfile():
                    tar.extract(entry, root/"work", filter="data")
                elif not entry.isdir():
                    raise ValueError(entry.name)


def run(lang, out, track, step):
    i, (rev, tests, kind) = step
    folder = out/(lang+"-"+track)
    folder.mkdir(exist_ok=True)
    with workspace(history=True) as root:
        stage(lang, root, rev, tests)
        cache = root/"cache"
        if lang == "go" and track != "cold":
            cache.rmdir()
            cache.symlink_to((folder/"cache").resolve(), target_is_directory=True)
            (folder/"cache").mkdir(exist_ok=True)
        shutil.copyfile("tools/verify.py", root/"task/verify.py")
        state = folder/"state.json"
        start = time.monotonic()
        if track.startswith("seed") and state.exists():
            shutil.copyfile(state, root/"task/previous.json")
        cpus = sorted(os.sched_getaffinity(0))
        affinity = f"taskset -c {cpus[i % len(cpus)]} " if lang == "py" else ""
        cmd = ENV+affinity+f"python3 -B /task/verify.py {lang} {track}"
        proc = sp.run(["bash", "tests/sandbox.sh", root, "history", cmd],
                      stdin=sp.DEVNULL, capture_output=True, timeout=100)
        if proc.returncode:
            raise RuntimeError(f"{lang} {track} {i} exit {proc.returncode} {proc.stderr[-900:]}")
        result = json.loads(proc.stdout)
        if track.startswith("seed") or track == "audit":
            tmp = state.with_suffix(".tmp")
            tmp.write_text(json.dumps(result.pop("state")))
            tmp.replace(state)
        result.update(rev=rev, tests=tests, kind=kind, seconds=round(time.monotonic()-start, 4))
        (folder/f"{i:02}.json").write_text(json.dumps(result))
        print(lang, track, i, kind, result["ran"], len(result["failed"]), result["seconds"], flush=True)


def regression(lang, out, step):
    i, (old, fixed, _) = step
    # These tests have already passed. Roll back only the implementation.
    for j, item in enumerate([(fixed, None, "fixed"), (old, fixed, "regression"),
                              (fixed, None, "repaired")]):
        run(lang, out, f"seed-{i}", (j, item))


def replay(lang, track, out):
    plan = list(enumerate(steps(lang)))
    if track == "cold":
        for step in plan:
            if step[1][2] == "tests-first" or step[0] == len(plan)-1:
                run(lang, out, track, step)
    elif track == "audit":
        run(lang, out, track, plan[-1])
    elif lang == "py" and track == "full":
        with ThreadPoolExecutor(int(os.getenv("SEED_CHECK_JOBS","3"))) as pool:
            list(pool.map(lambda item: run(lang, out, track, item), plan))
    else:
        for step in plan:
            run(lang, out, track, step)


def collect(out):
    records = {}
    for folder in sorted(out.iterdir()):
        if folder.is_dir():
            records[folder.name] = {
                f.stem: json.loads(f.read_text()) for f in sorted(folder.glob("[0-9]*.json"))}
    import hashlib
    records["final_graph"] = {}
    for track in ("seed", "audit"):
        state = json.loads((out/f"py-{track}/state.json").read_text())
        canonical = json.dumps(state, sort_keys=True).encode()
        records["final_graph"][track] = hashlib.sha256(canonical).hexdigest()
    return records


def check(records):
    if not __debug__:
        sys.exit("audit requires assertions enabled")
    for lang, (_, tip, n) in PROJECTS.items():
        seed, full = (records[f"{lang}-{t}"] for t in ("seed","full"))
        assert seed.keys() == full.keys()
        assert len(seed) == n + (6 if lang == "py" else 4)
        for i in range(len(seed)):
            key = f"{i:02}"
            row, reference = seed[key], full[key]
            assert 0 <= row["ran"] <= reference["ran"] == reference["total"]
            for k in ("kind","rev","tests","total","inventory","failed","skipped"):
                assert row[k] == reference[k], (lang, key, k)
            assert bool(row["failed"]) == (row["kind"] == "tests-first")
            if row["kind"] == "restart":
                assert row["rev"] == tip and not row["ran"]
            if row["tests"]:
                fixed = full[f"{i+1:02}"]
                assert fixed["rev"] == row["tests"]
                case = records[f"{lang}-seed-{i}"]
                for j, ref in enumerate((fixed, reference, fixed)):
                    sample = case[f"{j:02}"]
                    for k in ("rev","tests","total","inventory","failed","skipped"):
                        assert sample[k] == ref[k], (lang, i, j, k)
        for track, series in (("seed",seed),("full",full)):
            print(lang, track, {k:round(sum(r[k] for r in series.values()),4)
                                for k in ("ran","seconds","output_bytes")})
    assert len(records["go-cold"]) == 2
    for key, row in records["go-cold"].items():
        for k in ("rev","tests","inventory","failed","ran"):
            assert row[k] == records["go-full"][key][k]
    assert records["final_graph"]["seed"] == records["final_graph"]["audit"]
    print("History checks passed")


if __name__ == "__main__":
    if sys.argv[1:] == ["setup"]:
        setup()
    elif sys.argv[1:] == ["check"]:
        check(json.loads(Path("results/history.json").read_text()))
    else:
        if len(sys.argv) == 3 and sys.argv[1] == "report":
            out = Path(sys.argv[2])
        elif len(sys.argv) == 1:
            out = Path(tempfile.mkdtemp(prefix="history-", dir="build"))
            print(out, flush=True)
            with ThreadPoolExecutor(4) as pool:
                jobs = [pool.submit(replay, lang, track, out) for lang in PROJECTS for track in ("full","seed")]
                jobs.extend([pool.submit(replay,"py","audit",out), pool.submit(replay,"go","cold",out)])
                jobs.extend(pool.submit(regression, lang, out, item) for lang in PROJECTS
                            for item in enumerate(steps(lang)) if item[1][2] == "tests-first")
                for job in jobs:
                    job.result()
        else:
            sys.exit("usage: history.py [setup|check|report DIRECTORY]")
        results = collect(out)
        (out/"report.json").write_text(json.dumps(results,indent=2)+"\n")
        check(results)
