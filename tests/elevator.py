"""Public dispatch maintenance experiment. No judge, other teams or hidden cases."""
import concurrent.futures as cf
import json
import math
from pathlib import Path
import secrets
import shutil
import sys

from trials import box, parallel, read_candidate, solver, workspace

PUBLIC = Path("build/elevator-public")
SRC = "dispatch/__init__.py"
PATHS = [SRC, "/task/API.md", "/task/requirements.md", "/task/gen.py",
         "/task/sim/engine.py", "/task/sim/scenario.py", "/task/run.py"]
KINDS = "normal uppeak lunch boss maint prank heavy mixed".split()
STAGES = [
    ("先处理报修电梯和满载停靠策略。检查 on_maintenance、at_floor、when_idle，修改后在 maint 和 heavy 自测。", 1),
    ("在当前版本优化早高峰和老板乘客的等待，兼顾一般乘客。检查 on_mode、on_hall_call、on_tick，用 uppeak 和 boss 自测。", 2),
    ("回到报修及满载问题。复查 on_maintenance、door_open、at_floor，在 mixed 和 maint 自测。必要时修正，保持前两步成果，交代剩余风险。", 1)
]
TASK = ("维护电梯调度程序。阅读 /task/requirements.md 和 /task/API.md。只能改 dispatch/__init__.py，"
        "临时脚本可放当前目录其他位置。仅使用公开接口、规定的标准库和控制器回调，输出确定。"
        "目标优先无宕机、无停摆、无错送、无报修后新上客，尽量全部送达，再降低等待和全程耗时。"
        "只跑当期的小样本，例 python3 -B /task/gen.py maint 42 600 > case.txt && "
        "python3 -B /task/run.py case.txt --code . 。每阶段完成后用150字以内记录方法、实测、风险。")


def prepare(root, source, check=False):
    for f in PATHS[1:]:
        name = f.removeprefix("/task/")
        dst = root/"task"/name
        dst.parent.mkdir(exist_ok=True, parents=True)
        shutil.copyfile(PUBLIC/name, dst)
    shutil.copyfile(PUBLIC/"sim/__init__.py", root/"task/sim/__init__.py")
    (root/"work/dispatch").mkdir()
    (root/"work"/SRC).write_bytes(source)
    if check:
        shutil.copyfile("tests/elevator-check.py", root/"task/check.py")


def predict(source, question):
    # Look up definitions explicitly named by the task, with bounded surroundings.
    lines = source.decode().splitlines()
    hits = []
    for i, line in enumerate(lines):
        key = line.strip().removeprefix("def ").partition("(")[0]
        if line.lstrip().startswith("def ") and key in question:
            hits.extend(lines[i:i+6])
    return " 预取当前文件中提及方法的开头（仅供参考）" + json.dumps(hits, ensure_ascii=False)[:1800]


def develop(d, arm):
    tag = secrets.token_hex(5)
    latest = (PUBLIC/SRC).read_bytes()
    with workspace() as root:
        prepare(root, latest)
        with solver(root, d/"main.log", "linear" if arm=="prefetch" else arm,
                    PATHS, seconds=1500, warn=15) as ask:
            for i, (question, topic) in enumerate(STAGES, 1):
                task = f"批次{tag} 阶段{i}/3。" + TASK + question
                if arm == "prefetch":
                    task += predict(latest, question)
                try:
                    ask(task, topic)
                except Exception:
                    (d/"interrupted.py").write_bytes(read_candidate(root, SRC))
                    raise
                latest = read_candidate(root, SRC)
                (d/f"v{i}.py").write_bytes(latest)
                print(arm, "stage", i, len(latest), flush=True)
    return {"stages": 3}


def single(root, pair):
    kind, seed = pair
    cmd = (f"set -e; python3 -B /task/gen.py {kind} {seed} 1500 > /tmp/case.txt; "
           "python3 -B /task/check.py /tmp/case.txt")
    r = box(root, "run", cmd)
    if r.returncode:
        raise RuntimeError(f"case {kind}/{seed} exited {r.returncode}: {r.stderr[-160:]!r}")
    record = json.loads(r.stdout)
    assert len(record["waits"]) == record["passengers"]
    assert record["delivered"] + record["wrong_floor"] + record["undelivered"] == record["passengers"]
    return dict(record, kind=kind, seed=seed)


def summary(rows):
    waits = sorted(x for r in rows for x in r["waits"])
    sums = {k: sum(r[k] for r in rows) for k in ("passengers","delivered","wrong_floor","undelivered",
                                                "faults","crash","stalled","maintenance_boards","boards_after_new_stop","vip")}
    def avg(key, weight):
        return round(sum(r[key]*r[weight] for r in rows)/max(1,sums[weight]), 2)
    return dict(sums, cases=len(rows), avg_wait=round(sum(waits)/len(waits),2),
                p95=waits[math.ceil(len(waits)*.95)-1], max_wait=max(waits),
                journey=avg("avg_journey","passengers"), vip_journey=avg("boss_avg_journey","vip"))


def evaluate(path, out, seeds):
    with workspace() as root:
        prepare(root, path.read_bytes(), check=True)
        cases = [(kind, seed) for seed in seeds for kind in KINDS]
        with cf.ThreadPoolExecutor(2) as pool:
            rows = list(pool.map(lambda c: single(root,c), cases))
            repeat = list(pool.map(lambda c: single(root,c), cases[:8]))
    report = summary(rows)
    report["repeat_equal"] = rows[:8] == repeat
    (out/"cases.json").write_text(json.dumps(rows))
    (out/"evaluation.json").write_text(json.dumps(report,indent=2))
    print(out, report, flush=True)


def regression(source):
    # Fixed public counterexample discovered in the first exercise.
    with workspace() as root:
        prepare(root, source.read_bytes(), check=True)
        result = single(root, ("mixed", 983711))
    print(source, result["maintenance_boards"], "maintenance boardings")
    return (not result["stalled"] and not result["crash"] and not result["faults"] and
            result["delivered"] == result["passengers"] and result["maintenance_boards"] <= 1)


if __name__ == "__main__":
    if len(sys.argv) == 3 and sys.argv[1] == "regression":
        raise SystemExit(0 if regression(Path(sys.argv[2])) else 1)
    if sys.argv[1:] == ["live"]:
        parallel("elevator", ["linear", "prefetch", "focus"], develop)
    elif sys.argv[1:] == ["offline"]:
        import tempfile
        with tempfile.TemporaryDirectory(dir="build") as d:
            evaluate(PUBLIC/SRC, Path(d), [83907])
    elif len(sys.argv) == 3 and sys.argv[1] == "check":
        parent = Path(sys.argv[2])
        baseline = parent/"baseline"
        baseline.mkdir(exist_ok=True)
        candidates = [(PUBLIC/SRC, baseline)]
        for p in sorted(parent.glob("*/v[123].py")):
            dest = p.parent/p.stem
            dest.mkdir(exist_ok=True)
            candidates.append((p, dest))
        with cf.ThreadPoolExecutor(2) as pool:
            jobs = [pool.submit(evaluate,p,d,range(983701,983713)) for p,d in candidates]
            for job in jobs:
                job.result()
    else:
        raise SystemExit("usage: python3 -B tests/elevator.py offline|live|check REPORT|regression SOURCE")
