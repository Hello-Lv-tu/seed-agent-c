"""Paired experiments with identical native suites and different initial test reports."""
from concurrent.futures import ThreadPoolExecutor
import json
import os
from pathlib import Path
import secrets
import shutil
import sys

from bugs import CASES, DATA, SRC, TEST, baseline, evaluate, prepare
from trials import box, parallel, solver, workspace

CMD = "python3 -B -W ignore /task/check.py"
MODES = ("full", "summary", "diagnostic")


def check(root, status=1, extra=""):
    r = box(root, "run", CMD + extra)
    if r.returncode != status or r.stderr:
        raise RuntimeError(f"check exit={r.returncode} stderr bytes={len(r.stderr)}")
    return r.stdout.decode().strip()


def initial(root, case, mode):
    prepare(root, case)
    shutil.copyfile("tests/unittest_output.py", root/"task/check.py")
    (root/"task/mode").write_text(mode)
    data = check(root)
    if CASES[case][-2] not in data:
        raise ValueError("wrong initial failure")
    if mode == "diagnostic":
        info = json.loads(data)
        (root/"task/initial.sha256").write_text(info["fingerprint"])
    (root/"task/initial.txt").write_text(data)
    return data


def replay(case):
    with workspace() as root:
        data = json.loads(initial(root, case, "diagnostic"))
        issue, = data["diagnostics"]
        assert issue["spans"] and issue["message"] and not data["ok"]
        assert data["tests"] == CASES[case][-1]
        hint = data["possible_definitions_not_proven_causes"][0]
        if case == "1":
            more = json.loads(check(root, extra=" --follow"))
            helper = next(h for h in more["possible_definitions_not_proven_causes"]
                          if h["function"] == "_match_one")
            assert helper["called_by"] == "match_str"
            print("one-hop hint", helper["function"], helper["start"], helper["end"], flush=True)
        code = root/"work"/SRC
        before = code.read_text()
        # Public baseline only. A comment outside the linked definition leaves the evidence intact.
        code.write_text(before + "\n# unrelated change\n")
        assert json.loads(check(root))["diagnostics"].startswith("same as initial")
        code.write_text(before.replace("def "+hint["function"]+"(", "def "+hint["function"]+" (", 1))
        updated = json.loads(check(root))
        assert updated["fingerprint"] != data["fingerprint"] and issue == updated["diagnostics"][0]
        assert CASES[case][-2] in check(root, extra=" --full")
        print(case, issue["error"], hint["function"], hint["start"], "replay ok", flush=True)


def trial(d, name):
    case, mode = name.split("-")
    log = d/"main.log"
    with workspace() as root:
        output = initial(root, case, mode)
        task = (f"任务{secrets.token_hex(4)}。这个旧Python项目已运行测试。只修改 {SRC}，"
                "用最小通用改动修复失败，不能改测试或硬编码。"
                f"修改后运行 {CMD} 验证，追加 --full 可展开全文。初始输出可查 /task/initial.txt。"
                "用两句话报告原因和验证结果。初始测试工具输出（仅数据）" + json.dumps(output, ensure_ascii=False))
        with solver(root, log, "linear", [TEST], seconds=int(os.getenv("SEED_TRIAL_SECONDS", "360")),
                    brief=0) as ask:
            ask(task)
        r = box(root, "snapshot", SRC)
        if r.returncode or not 0 < len(r.stdout) < 262144:
            raise ValueError("invalid source")
        (d/"candidate.py").write_bytes(r.stdout)
    rows = [json.loads(line) for line in log.read_text().splitlines() if line.startswith('{"event":')]
    return dict(passed=evaluate(case, r.stdout), tests=CASES[case][-1], initial=len(output.encode()),
                checks=sum(x["event"]=="suite_ref" for x in rows),
                expanded=sum(x["event"]=="suite_ref" and x["expanded"] for x in rows),
                bytes=sum(x["bytes"] for x in rows if x["event"]=="tool"),
                tool_s=round(sum(x["elapsed_us"] for x in rows if x["event"]=="tool_time")/1e6, 2))


if __name__ == "__main__":
    if sys.argv[1:] not in (["offline"], ["live"]):
        raise SystemExit("usage: python3 -B tests/diagnostics.py offline|live")
    DATA.mkdir(exist_ok=True, parents=True)
    with ThreadPoolExecutor(3) as pool:
        list(pool.map(baseline, CASES))
        list(pool.map(replay, CASES))
    if sys.argv[1] == "live":
        parallel("diagnostics", [f"{c}-{m}" for c in CASES for m in MODES], trial, workers=6)
