"""Compare whole-file, test-only and traced function lookup on the same upstream defects."""
from concurrent.futures import ThreadPoolExecutor
import ast
import json
import os
from pathlib import Path
import secrets
import shutil
import sys

from bugs import SRC, TEST, DATA, CASES, baseline, prepare, evaluate
from diagnostics import initial, CMD
from trials import box, solver, workspace, parallel

QUERY = "python3 -B -W ignore /task/query.py"
MODES = ["whole", "slice", "graph"]


def query(root, arg):
    r = box(root, "run", QUERY+" "+arg)
    if r.returncode:
        raise RuntimeError(f"query {arg} exit {r.returncode}")
    return json.loads(r.stdout)


def setup(root, case):
    failure = initial(root, case, "summary")
    shutil.copyfile("tests/query.py", root/"task/query.py")
    index = query(root, "--capture")
    test = "test.test_utils.TestUtil."+CASES[case][-2]
    if index["failed"] != [test] or len(index["calls"]) != CASES[case][-1]:
        raise ValueError("unexpected baseline trace")
    (root/"task/index.json").write_text(json.dumps(index))
    source = (root/"work"/TEST).read_text()
    node, = [n for n in ast.walk(ast.parse(source)) if isinstance(n, ast.FunctionDef)
             and n.name == CASES[case][-2]]
    snippet = "\n".join(source.splitlines()[node.lineno-1:node.end_lineno])
    (root/"task/test.txt").write_text(f"{TEST}:{node.lineno}-{node.end_lineno}\n"+snippet)
    return failure, index, test


def offline(case):
    with workspace() as root:
        _, index, test = setup(root, case)
        code = root/"work"/SRC
        before = code.read_text()
        code.write_text(before+"\n# moved nothing\n")
        assert not query(root, "--status")["pending"]
        code.write_text(before+"\nADDED_GLOBAL = 1\n")
        assert len(query(root, "--status")["pending"]) == len(index["calls"])
        code.write_text(before)
        if case == "1":
            assert "_match_one" in index["calls"][test]
        print(case, test, index["calls"][test], flush=True)
        return index


def audit(case, data, index):
    # Reconstruct in a clean namespace. Only accepted source bytes cross the boundary.
    with workspace() as root:
        prepare(root, case)
        shutil.copyfile("tests/query.py", root/"task/query.py")
        (root/"task/index.json").write_text(json.dumps(index))
        (root/"work"/SRC).write_bytes(data)
        impact = query(root, "--status")
        fresh = query(root, "--capture")
        changed = set(fresh["failed"]) ^ set(index["failed"])
        return dict(pending=len(impact["pending"]), review=bool(impact["review_notes"]),
                    changed=impact["changed"], module=impact["module_changed"],
                    missed=sorted(changed-set(impact["pending"])))


def audit_saved(report, case):
    with workspace() as root:
        _, index, test = setup(root, case)
        before = (root/"work"/SRC).read_bytes()
    for mode in MODES:
        candidate = (report/f"{case}-{mode}"/"candidate.py").read_bytes()
        previous = index
        for direction, code in (("repair", candidate), ("restore", before)):
            with workspace() as root:
                prepare(root, case)
                shutil.copyfile("tests/query.py", root/"task/query.py")
                (root/"task/index.json").write_text(json.dumps(previous))
                (root/"work"/SRC).write_bytes(code)
                status = query(root, "--status")
                partial = query(root, "--refresh")
            with workspace() as clean:
                prepare(clean, case)
                shutil.copyfile("tests/query.py", clean/"task/query.py")
                (clean/"work"/SRC).write_bytes(code)
                complete = query(clean, "--capture")
            assert partial["calls"] == complete["calls"]
            assert sorted(partial["failed"]) == sorted(complete["failed"])
            assert partial["failed"] == ([] if direction == "repair" else [test])
            print(case, mode, direction, len(status["pending"]), len(complete["calls"]), flush=True)
            previous = partial


def trial(d, name):
    case, mode = name.split("-")
    log = d/"main.log"
    with workspace() as root:
        failure, index, test = setup(root, case)
        if mode != "graph":
            (root/"task/query.py").unlink()
            (root/"task/index.json").unlink()
        if mode == "whole":
            (root/"task/test.txt").unlink()
        original = (root/"work"/SRC).read_bytes()
        focus = TEST if mode == "whole" else "/task/test.txt"
        help_text = ""
        if mode == "graph":
            help_text = (f"失败用例实测调用过 {', '.join(index['calls'][test])}。"
                         f"可用 {QUERY} 函数名（可多个）读取当前定义。"
                         f"修改后 {QUERY} --status 查看待复验用例和需重审的调查笔记。")
        task = (f"任务{secrets.token_hex(4)}。维护旧版 Python 项目。阶段一只读定位，不改文件。"
                f"read_file 提供 {focus}，完整测试在 {TEST}，源码在 {SRC}。"
                + help_text + "请用两句话记下失败原因和涉及函数。初始失败输出（数据）"
                + json.dumps(failure, ensure_ascii=False))
        with solver(root, log, "linear", [focus], seconds=int(os.getenv("SEED_TRIAL_SECONDS","360")),
                    brief=0) as ask:
            ask(task)
            if box(root, "snapshot", SRC).stdout != original:
                raise ValueError("source changed during diagnosis")
            follow = (f"阶段二只修改 {SRC}，做最小通用修复，不能改测试或硬编码。"
                      f"运行 {CMD} 验证。用两句话报告改动和测试依据。")
            if mode == "graph":
                follow += "第一阶段的笔记绑定初始失败用例，修改后查 --status，按复测结果更新结论。"
            ask(follow)
        result = box(root, "snapshot", SRC)
        if result.returncode or not 0 < len(result.stdout) < 262144:
            raise ValueError("invalid source")
        (d/"candidate.py").write_bytes(result.stdout)
    rows = [json.loads(s) for s in log.read_text().splitlines() if s.startswith('{"event":')]
    tools = [r for r in rows if r["event"]=="tool"]
    return dict(passed=evaluate(case,result.stdout), tests=CASES[case][-1],
                read_bytes=sum(r["bytes"] for r in tools if r["name"]=="read_file"),
                tool_bytes=sum(r["bytes"] for r in tools),
                queries=sum(r["event"]=="query_ref" and not r["status"] for r in rows),
                statuses=sum(r["event"]=="query_ref" and r["status"] for r in rows),
                **audit(case,result.stdout,index))


if __name__ == "__main__":
    if len(sys.argv) == 3 and sys.argv[1] == "audit":
        with ThreadPoolExecutor(3) as pool:
            list(pool.map(lambda c: audit_saved(Path(sys.argv[2]), c), CASES))
        sys.exit()
    if sys.argv[1:] not in (["offline"], ["live"]):
        raise SystemExit("usage: python3 -B tests/query_trials.py offline|live|audit REPORT")
    DATA.mkdir(exist_ok=True, parents=True)
    with ThreadPoolExecutor(3) as pool:
        list(pool.map(baseline, CASES))
        list(pool.map(offline, CASES))
    if sys.argv[1] == "live":
        parallel("queries", [f"{c}-{m}" for c in CASES for m in MODES], trial, workers=6)
