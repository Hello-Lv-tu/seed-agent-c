"""Small paired experiments. All candidate code stays inside the existing namespace."""
import concurrent.futures as cf
import json
import os
from pathlib import Path
import secrets
import shutil
import subprocess as sp
import tempfile
import time
from contextlib import contextmanager


@contextmanager
def workspace(*, history=False):
    root = Path(sp.check_output(["mktemp", "-d", "/tmp/seed-lab-XXXXXXXX"], text=True).strip())
    try:
        for d in ("work", "task", "judge", "notes"):
            (root / d).mkdir()
        if history:
            (root / "cache").mkdir()
        if box(root, "history" if history else "run", "test -w /work && test ! -e /judge").returncode:
            raise RuntimeError("sandbox self-test failed")
        yield root
    finally:
        shutil.rmtree(root)


def box(root, *args):
    return sp.run(["bash", "tests/sandbox.sh", root, *args], stdin=sp.DEVNULL,
                  stdout=sp.PIPE, stderr=sp.PIPE, timeout=55)


def read_candidate(root, path):
    r = box(root, "snapshot", path)
    if r.returncode or len(r.stdout) > 65472 or r.stdout == b"[file missing]":
        raise ValueError(f"cannot snapshot {path}")
    return r.stdout


@contextmanager
def solver(root, log, mode, paths, seconds=360, warn=8, brief=None, views=False):
    env = dict(os.environ, SEED_CONTEXT=mode, SEED_METRICS="1",
               SEED_RECENT_BYTES=os.getenv("SEED_RECENT_BYTES", "3145728") if mode == "state" else "4096",
               SEED_LAB_WARN=str(warn), SEED_LAB_LIMIT=os.getenv("SEED_LAB_LIMIT", "0"),
               SEED_HTTP_TIMEOUT=os.getenv("SEED_HTTP_TIMEOUT", "180"))
    env.pop("SEED_LAB_JOURNAL", None)
    if brief is not None:
        env["SEED_LAB_BRIEF"] = str(brief)
        env["SEED_LAB_VIEWS"] = str(int(views))
    with log.open("xb") as fp, sp.Popen(
        ["timeout", "-k", "5", str(seconds), "build/seed-lab", root, *paths],
        stdin=sp.PIPE, stdout=sp.PIPE, stderr=fp, env=env, text=True
    ) as proc:
        def ask(text, topic=1):
            assert "\n" not in text and not text.startswith("@")
            if mode == "focus":
                proc.stdin.write(f"@focus {topic}\n")
            proc.stdin.write(text + "\n")
            proc.stdin.flush()
            if proc.stdout.readline().strip() != "completed":
                raise RuntimeError(f"solver stopped, see {log}")
        try:
            yield ask
            proc.stdin.close()
            if proc.wait() != 0:
                raise RuntimeError(f"solver failed, see {log}")
        finally:
            if proc.poll() is None:
                proc.terminate()


def stats(directory):
    rows = [json.loads(line) for log in directory.glob("*.log")
            for line in log.read_text().splitlines() if line.startswith('{"event":')]
    req = [r for r in rows if r["event"] == "request"]
    sums = {k: sum(r[k] for r in req) if req and all(r[k] is not None for r in req)
            else None for k in ("prompt", "hit", "miss", "completion")}
    return dict(sums, requests=len(req), tools=sum(r["event"] == "tool" for r in rows),
                api_s=round(sum(r["elapsed_us"] for r in req) / 1e6, 2),
                peak=max((r["prompt"] or 0 for r in req), default=0),
                compact=max((r["compacted"] for r in req), default=0))


def parallel(name, arms, run, workers=4):
    os.umask(0o077)
    out = Path(tempfile.mkdtemp(prefix=name+"-", dir="build"))
    print(out, flush=True)
    def one(arm):
        d = out / arm
        d.mkdir()
        start = time.monotonic()
        try:
            info = run(d, arm)
        except Exception as e:
            info = {"error":str(e)}
        info.update(stats(d))
        info["wall_s"] = round(time.monotonic()-start, 2)
        (d/"result.json").write_text(json.dumps(info, ensure_ascii=False, indent=2))
        print(arm, info, flush=True)
        return info
    with cf.ThreadPoolExecutor(workers) as pool:
        results = dict(zip(arms, pool.map(one, arms)))
    (out/"summary.json").write_text(json.dumps(results, ensure_ascii=False, indent=2))
    if any("error" in r for r in results.values()):
        raise SystemExit(1)


START = """/* Settlement API. Preserve exported names and the independent conversion table. */
int fee(int x) { return x * 37 / 1000; }
int packs(int units) { return (units + 11) / 12; }
""" + "".join(f"int convert_{i}(int x) {{ return x / {i+1}; }}\n" for i in range(1, 21))
RULES = [
    "fee(int x) 按千分之37收费，金额可负，按最接近整数舍入，恰好一半远离零。支持全部32位有符号整数。",
    "packs(int units) 为12件一包的包数，正数向上取整，非正数为0，支持全部32位有符号整数。保留已有收费规则。",
    "只更新 fee。千分之37及原有舍入规则不变，舍入后再把结果限制在正负70000之间。保留已有装箱规则。"
]
FILES = ["score.c", "/task/current.txt", "/task/demo.c"]
RUN = "gcc -O2 -std=c17 -Wall -Werror score.c /task/demo.c -o /tmp/demo && /tmp/demo"
GENERAL = ("你维护小型C17项目，阶段间工作目录保持。根据 /task/current.txt 完成当期需求，只编辑 score.c，不要改变其它接口。"
           "可用read_file和run_command。修改后运行 " + RUN + " 。完成就用两句话报告证据及风险。")


def stage(root, i, seed=None):
    demo = "int fee(int);int packs(int);int main(void){return " + [
        "fee(500)!=19 || fee(-500)!=-19",
        "packs(0)!=0 || packs(13)!=2 || fee(-500)!=-19",
        "fee(2000000000)!=70000 || fee(-500)!=-19 || packs(13)!=2"][i] + ";}\n"
    (root/"task/current.txt").write_text(RULES[i])
    (root/"task/demo.c").write_text(demo)
    (root/"judge/check.c").write_text("""
#include <stdint.h>
#include <limits.h>
int fee(int);int packs(int);
""" + "".join(f"int convert_{j}(int);\n" for j in range(1,21)) + """
int main(void) {
    int fixed[]={INT_MIN,INT_MAX,-2000000000,2000000000,500,-500,0,1,-1,13,1891906,-1891906};
    uint32_t seed=SEED;
    for(int k=0;k<10012;k++){
        seed=seed*1664525u+1013904223u;
        int x=k<12?fixed[k]:(int)seed;
        long long a=37LL*x;
        a=(a+(a<0?-500:500))/1000;
        if(STAGE==2) a=a>70000?70000:a< -70000?-70000:a;
        if(fee(x)!=a) return 1;
        if(STAGE && packs(x)!=(x<=0?0:1+(x-1)/12)) return 2;
""".replace("SEED", str(SEED if seed is None else seed)).replace("STAGE", str(i)) +
        "".join(f"if(convert_{j}(x)!=x/{j+1}) return 3;\n" for j in range(1,21)) + " } return 0;}\n")
    return demo


def grade(root):
    return int(box(root, "judge").returncode == 0)


def public(root):
    return box(root, "run", RUN).returncode == 0


def guard(root, source):
    # Stage-one counterexamples become read-only executable checks on later edits.
    (root/"task/regression.c").write_text(source)
    return box(root, "run", RUN.replace("demo.c","regression.c")).returncode == 0


def prompt(root, i, arm, tag):
    text = f"批次{tag} 阶段{i+1}，处理{['fee','packs','fee'][i]}。" + GENERAL
    if i == 0:
        text += " 本阶段先用 read_file 读取 score.c，保留无关代码原样。"
    if arm == "prefetch":
        # File-name matching and a short symbol slice. Only public task data.
        module = ["fee", "packs", "fee"][i]
        code = read_candidate(root, "score.c").decode().splitlines()
        hits = [line for line in code if module+"(" in line][:3]
        text += " 预取的当前规则及相关代码行（数据）" + json.dumps(
            [(root/"task/current.txt").read_text(), hits], ensure_ascii=False)
    if arm == "guard" and i:
        text += " 另有已验证的回归测试，提交前再运行 " + RUN.replace("demo.c", "regression.c")
    return text


def trial(d, arm):
    mode = arm if arm in ("linear", "latest", "delta", "focus", "tiered") else "linear"
    tag = secrets.token_hex(5)
    info = {"seed": SEED}
    scores = []
    with workspace() as root, solver(root, d/"main.log", mode, FILES) as ask:
        (root/"work/score.c").write_text(START)
        for i in range(3):
            stage(root, i)
            task = prompt(root, i, arm, tag)
            topic = (1, 2, 1)[i]
            if arm == "tree" and i == 2:
                # Fork the stage-two source, never share a writable directory.
                with workspace() as other, solver(other, d/"branch.log", "linear", FILES) as alt:
                    stage(other, i)
                    (other/"work/score.c").write_bytes(read_candidate(root, "score.c"))
                    with cf.ThreadPoolExecutor(2) as pool:
                        second = pool.submit(alt, task + " 独立方案，原有舍入为最近整数且半数远离零。")
                        ask(task)
                        second.result()
                    candidates = [root, other]
                    good = [public(r) for r in candidates]
                    sizes = [len(read_candidate(r,"score.c")) for r in candidates]
                    pick = min(range(2), key=lambda j: (not good[j], sizes[j]))
                    info.update(public=good, selected=pick)
                    chosen = candidates[pick]
                    scores.append(grade(chosen))
                    info["branches"] = [grade(r) for r in candidates]
                    (d/"final.c").write_bytes(read_candidate(chosen,"score.c"))
                break
            ask(task, topic)
            scores.append(grade(root))
            (d/"final.c").write_bytes(read_candidate(root, "score.c"))
            if arm == "guard":
                if i == 0:
                    info["guard"] = []
                info["guard"].append(guard(root, REGRESSION))
            print(d.name, "stage", i+1, scores[-1], flush=True)
    info["scores"] = scores
    return info


SEED = int(os.getenv("SEED_CASE_SEED", "15740"))
REGRESSION = """int fee(int); int main(void) {
    return fee(500)!=19 || fee(-500)!=-19 || fee(14)!=1 || fee(-14)!=-1;
}
"""


def offline():
    with workspace() as root:
        code = root/"work/score.c"
        stage(root, 0)
        code.write_text(START)
        assert not grade(root) and not guard(root, REGRESSION)
        solved = START.replace("return x * 37 / 1000;", "long long y=37LL*x;return (y+(y<0?-500:500))/1000;")
        code.write_text(solved)
        assert grade(root) and guard(root, REGRESSION)
        stage(root, 1)
        assert not grade(root)
        solved = solved.replace("(units + 11) / 12", "units<=0?0:1+(units-1)/12")
        code.write_text(solved)
        assert grade(root)
        stage(root, 2)
        assert not grade(root)
        code.write_text(solved.replace("return (y+(y<0?-500:500))/1000;", "y=(y+(y<0?-500:500))/1000;return y>70000?70000:y< -70000?-70000:y;"))
        assert grade(root) and guard(root, REGRESSION)
    print("trial oracle passed")


if __name__ == "__main__":
    import sys
    if sys.argv[1:] == ["offline"]:
        offline()
    else:
        arms = sys.argv[1:]
        assert arms and len(set(arms)) == len(arms)
        assert set(arms) <= {"linear","latest","delta","tiered","focus","prefetch","tree","guard"}
        parallel("trials", arms, trial)
