"""Two matched public repair sessions. Keep the known regression out of the new cases."""
import concurrent.futures as cf
import json
import os
from pathlib import Path
import secrets
import sys

from elevator import SRC, PUBLIC, PATHS, TASK, evaluate, prepare, single
from state import observations
from trials import parallel, read_candidate, solver, workspace

SEEDS = [984101, 984102, 984103]
STEPS = [
    "只修报修期间仍上客的问题，尽量小改。自测一次 maint 42 600。",
    "在当前版本补上满载不停靠接人的逻辑，保留报修修复。自测一次 heavy 42 600。",
    "复查前两项，只在确有错误时修改。自测 mixed 983711 1500，报告未解决问题。"
]


def counterexample(code):
    with workspace() as test:
        prepare(test, code, check=True)
        r = single(test, ("mixed", 983711))
    return {k:r[k] for k in ("passengers", "delivered", "maintenance_boards", "crash", "faults", "stalled")}


def develop(d, arm):
    tag = secrets.token_hex(5)
    code = (PUBLIC/SRC).read_bytes()
    last, checks, note = None, [], ""
    log = d/"main.log"
    with workspace() as root:
        prepare(root, code)
        with solver(root, log, arm, PATHS, seconds=int(os.getenv("SEED_ELEVATOR_SECONDS", "1500")),
                    warn=12) as ask:
            for i, step in enumerate(STEPS, 1):
                ask(f"批次{tag} 阶段{i}/3。" + TASK + step + " 复用已读资料，避免大范围重写。" + note)
                code = read_candidate(root, SRC)
                (d/f"v{i}.py").write_bytes(code)
                changed = code != last
                check = counterexample(code) if changed else checks[-1]["result"]
                last = code
                checks.append(dict(ran=changed, result=check))
                if arm == "state":
                    note = (" 上一版公开回归 mixed 983711 1500，修改后需复验。报修期间新上客人次 "
                            + str(check["maintenance_boards"]) + "。完整结果数据 " + json.dumps(check))
                (d/"checks.json").write_text(json.dumps(checks, indent=2))
                print(arm, i, checks[-1], flush=True)
    return dict(stages=3, checks=checks, **observations(log))


def check(parent):
    paths = [(PUBLIC/SRC, parent/"public")]
    for arm in ("linear", "state"):
        for i in range(1, 4):
            paths.append((parent/arm/f"v{i}.py", parent/arm/f"v{i}"))
    with cf.ThreadPoolExecutor(2) as pool:
        jobs = []
        for source, out in paths:
            out.mkdir()
            jobs.append(pool.submit(evaluate, source, out, SEEDS))
        for job in jobs:
            job.result()


if __name__ == "__main__":
    if sys.argv[1:] == ["live"]:
        parallel("state-elevator", ["linear", "state"], develop, workers=2)
    elif len(sys.argv) == 3 and sys.argv[1] == "check":
        check(Path(sys.argv[2]))
    else:
        raise SystemExit("usage: python3 -B tests/state_elevator.py live|check REPORT")
