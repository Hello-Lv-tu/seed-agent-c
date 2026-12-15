"""End-to-end Seed repair on upstream regressions, with fresh full acceptance."""
import json
import os
from pathlib import Path
import secrets
import shutil
import subprocess as sp
import sys
import time

from history import ENV, stage, steps
from trials import parallel, solver, workspace

CASES = {"py": (1, "more_itertools/more.py", 931), "go": (7, "cmp/report_slices.go", 5)}
CHECK = "bash /task/check"


def configure(root, lang, mode):
    i, path, _ = CASES[lang]
    rev, test, kind = steps(lang)[i]
    if kind != "tests-first":
        raise ValueError("unexpected revision")
    stage(lang, root, rev, test)
    task = root/"task"
    for script in ("check.py", "verify.py"):
        shutil.copyfile("tools/"+script, task/script)
    (task/"repair.json").write_text(json.dumps([lang, mode]))
    core = min(os.sched_getaffinity(0))
    prefix = f"taskset -c {core} " if lang == "py" else ""
    (task/"check").write_text(ENV+prefix+"python3 -B /task/check.py\n")
    return root/"work"/path


def judge(lang, data):
    with workspace(history=True) as clean:
        source = configure(clean, lang, "full")
        source.write_bytes(data)
        # The 100-thread upstream test can exhaust the per-process CPU limit under contention.
        cmd = ENV + (f"taskset -c {max(os.sched_getaffinity(0))} python3 -B -m unittest -q"
                     if lang == "py" else "go test -vet=off -count=1 ./...")
        proc = sp.run(["bash", "tests/sandbox.sh", clean, "history", cmd], capture_output=True, timeout=100)
        n = CASES[lang][2]
        log = (proc.stdout+proc.stderr).decode(errors="replace")
        if proc.returncode not in (0,1):
            raise RuntimeError(f"judge exit {proc.returncode}")
        complete = (f"Ran {n} tests" in log if lang=="py" else
                    sum(line.startswith("ok ") for line in log.splitlines()) == n)
        return proc.returncode == 0 and complete, log


def request(path):
    return (f"工单{secrets.token_hex(4)}。接手这个项目的一个回归问题。先运行 {CHECK} 查看失败，"
            f"自行定位并做最小通用修复，只能修改 {path}，保留其他行为。"
            f"不要修改测试、验证程序或缓存，不要硬编码测试数据。修改后再次运行 {CHECK} 核对，"
            "必要时继续修复。最后简述原因、实际测试结果与剩余风险。")


def trial(folder, name):
    lang, mode = name.split("-")
    _, path, _ = CASES[lang]
    start = time.monotonic()
    with workspace(history=True) as root:
        source = configure(root, lang, mode)
        original = source.read_bytes()
        task = request(path)
        (root/"task/job.txt").write_text(task)
        with solver(root, folder/"main.log", "linear", ["/task/job.txt"],
                    seconds=int(os.getenv("SEED_TRIAL_SECONDS", "420")), warn=16, brief=0) as ask:
            ask(task)
        elapsed = round(time.monotonic()-start,2)
        snap = sp.run(["bash","tests/sandbox.sh",root,"snapshot",path], capture_output=True, timeout=25)
        if snap.returncode or not 0 < len(snap.stdout) < 524288:
            raise RuntimeError("missing candidate")
        (folder/"candidate").write_bytes(snap.stdout)
        checks = root/"cache/checks.jsonl"
        runs = []
        if checks.is_file() and not checks.is_symlink():
            runs = [json.loads(line) for line in checks.read_text().splitlines()]
    passed, log = judge(lang, snap.stdout)
    (folder/"acceptance.txt").write_text(log)
    return dict(passed=passed, changed=snap.stdout != original, agent_s=elapsed, checks=runs)


if __name__ == "__main__":
    if sys.argv[1:] != ["live"]:
        sys.exit("usage: python3 -B tests/repair.py live")
    parallel("repair", [f"{lang}-{mode}" for lang in CASES for mode in ("full","seed")], trial)
