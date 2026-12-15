"""Paired maintenance trials, independent executable checks, and an integrated oracle."""
import concurrent.futures as cf
import hashlib
import json
import os
from pathlib import Path
import secrets
import sys

from trials import REGRESSION, RUN, START, box, grade, parallel, read_candidate, solver, stage, workspace

SEEDS = [72131, 72137, 72139]
ARMS = ["linear", "state", "predict"]
HEADERS = ["fee.h", "packs.h"]
FILES = HEADERS + ["score.c", "/task/current.txt", "/task/demo.c"]
SOURCE = '#include "fee.h"\n#include "packs.h"\n' + START[START.index("int convert_1"):]
CHECKS = [REGRESSION, """int packs(int); int main(void) {
    return packs(-12)!=0 || packs(0)!=0 || packs(13)!=2 || packs(2147483647)!=178956971;
}
"""]
TASK = ("你维护C17项目，score.c 包含 fee.h 和 packs.h。依据 /task/current.txt 完成当期需求，"
        "只改点名的独立头文件，保持函数签名，不依赖其他项目文件。每次修改后运行 " + RUN +
        " 。阶段间文件保留。用两句话说明修改原因、验证结果及未决问题。")


def prepare(root):
    for j, path in enumerate(HEADERS):
        (root/"work"/path).write_text(START.splitlines()[j+1]+"\n")
    (root/"work/score.c").write_text(SOURCE)


def verify(cache, j, code, check):
    # Isolate the submitted header from all other candidate files and generated artifacts.
    key = hashlib.sha256(code+b"\0"+check.encode()).hexdigest()
    if j in cache and cache[j][0] == key:
        return False, cache[j][1], False
    with workspace() as clean:
        (clean/"work"/HEADERS[j]).write_bytes(code)
        (clean/"task/test.c").write_text('#include "'+HEADERS[j]+'"\n'+check)
        result = box(clean, "run", "gcc -O2 -std=c17 -Wall -Werror -I. /task/test.c -o /tmp/test && /tmp/test")
        if result.returncode not in (0, 1):
            raise RuntimeError(f"isolated check exited {result.returncode}")
        ok = result.returncode == 0
    regression = j in cache and cache[j][1] and not ok
    cache[j] = key, ok
    return True, ok, regression


def observations(log):
    rows = [json.loads(s) for s in log.read_text().splitlines() if s.startswith('{"event":')]
    actions = [r for r in rows if r["event"] == "tool_time"]
    reads = [r["file"] for r in actions if r["file"] >= 0]
    out = dict(reads=len(reads), rereads=len(reads)-len(set(reads)),
               commands_failed=sum(r["event"]=="command_exit" and r["code"]!=0 for r in rows),
               tool_s=round(sum(r["elapsed_us"] for r in actions)/1e6, 3))
    for key in ("edit_hint", "compile"):
        counts = [0, 0, 0]
        for r in rows:
            if r["event"] == "request":
                turn = r["turn"]
            if r["event"] == "tool_time":
                counts[turn-1] += r[key]
        out[key] = counts
        out["repeated_"+key] = sum(max(0, n-1) for n in counts)
    return out


def trial(d, name):
    arm, seed = name.split("-")
    tag = secrets.token_hex(5)
    scores, evidence, cache = [], [], {}
    note = ""
    log = d/"main.log"
    with workspace() as root:
        prepare(root)
        with solver(root, log, "linear" if arm=="linear" else "state", FILES,
                    seconds=int(os.getenv("SEED_TRIAL_SECONDS", "360"))) as ask:
            for i, j in enumerate([0, 1, 0]):
                stage(root, i, int(seed))
                target = HEADERS[j]
                text = f"批次{tag} 阶段{i+1}/3，处理{target}。" + TASK
                if arm != "linear":
                    text += note
                if arm == "predict":
                    data = [(root/"task/current.txt").read_text(),
                            read_candidate(root, target).decode()[:900]]
                    text += " 当期要求与相关定义（数据）" + json.dumps(data, ensure_ascii=False)
                ask(text)
                scores.append(grade(root))
                record = {}
                note = " 上阶段独立回归结果（仅在对应文件未再变化时有效）"
                for k, path in enumerate(HEADERS):
                    code = read_candidate(root, path)
                    (d/f"v{i+1}-{path}").write_bytes(code)
                    if i == 0 and k == 1:
                        continue
                    ran, ok, regression = verify(cache, k, code, CHECKS[k])
                    record[path] = dict(ran=ran, passed=ok, regression=regression)
                    note += path + ("复测" if ran else "沿用") + ("通过。" if ok else "未过，待修。")
                evidence.append(record)
                print(name, i+1, scores[-1], record, flush=True)
    return dict(seed=int(seed), scores=scores, evidence=evidence, **observations(log))


def audit(d):
    info = json.loads((d/"result.json").read_text())
    with workspace() as root:
        prepare(root)
        for i in range(3):
            stage(root, i, info["seed"])
            for j, path in enumerate(HEADERS):
                code = (d/f"v{i+1}-{path}").read_bytes()
                if j != (0, 1, 0)[i]:
                    assert code == (root/"work"/path).read_bytes()
                (root/"work"/path).write_bytes(code)
                if path in info["evidence"][i]:
                    _, ok, _ = verify({}, j, code, CHECKS[j])
                    assert ok == info["evidence"][i][path]["passed"]
            assert grade(root) == info["scores"][i]
    print(d.name, "all stages match fresh checks", flush=True)


def offline():
    cache = {}
    with workspace() as root:
        prepare(root)
        stage(root, 0, SEEDS[0])
        assert not grade(root)
        fee = (root/"work/fee.h").read_bytes()
        assert verify(cache, 0, fee, CHECKS[0]) == (True, False, False)
        fixed = b"int fee(int x){long long y=37LL*x;return (y+(y<0?-500:500))/1000;}\n"
        (root/"work/fee.h").write_bytes(fixed)
        assert grade(root)
        assert verify(cache, 0, fixed, CHECKS[0]) == (True, True, False)
        stage(root, 1, SEEDS[0])
        assert not grade(root)
        packs = b"int packs(int n){return n<=0?0:1+(n-1)/12;}\n"
        (root/"work/packs.h").write_bytes(packs)
        assert grade(root)
        assert verify(cache, 1, packs, CHECKS[1]) == (True, True, False)
        assert verify(cache, 0, fixed, CHECKS[0]) == (False, True, False)
        stage(root, 2, SEEDS[0])
        assert not grade(root)
        assert verify(cache, 0, fee, CHECKS[0]) == (True, False, True)
        assert verify(cache, 1, packs, CHECKS[1]) == (False, True, False)
        assert verify(cache, 1, packs, CHECKS[1]+"\n") == (True, True, False)
    print("independent checks, reuse, changed test and deliberate regression passed")


if __name__ == "__main__":
    if sys.argv[1:] == ["offline"]:
        offline()
    elif len(sys.argv) == 3 and sys.argv[1] == "audit":
        root = Path(sys.argv[2])
        with cf.ThreadPoolExecutor(3) as pool:
            list(pool.map(audit, [root/f"{a}-{s}" for s in SEEDS for a in ARMS]))
    elif sys.argv[1:] == ["live"]:
        parallel("state", [f"{a}-{s}" for s in SEEDS for a in ARMS], trial, workers=6)
    else:
        raise SystemExit("usage: python3 -B tests/state.py offline|live|audit REPORT")
