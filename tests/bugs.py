"""BugsInPy youtube-dl revisions, upstream unittest cases only."""
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from hashlib import sha256
import json
import os
from pathlib import Path
import secrets
import sys
from urllib.request import urlopen
from zipfile import ZipFile

from trials import box, parallel, solver, workspace

DATA = Path("build/bugs-public")
SRC = "youtube_dl/utils.py"
TEST = "test/test_utils.py"
CMD = "python3 -B -W ignore -m unittest -v test.test_utils"
# buggy commit, fixed commit (test file only), archive and test digests, target, count
CASES = {
    "1": ("99036a1298089068dcf80c0985bfcc3f8c24f281", "1cc47c667419e0eadc0a6989256ab7b276852adf",
          "7bce14549fb13d554d5a64938d45e4c7ea64cd6890c95cdaed77643ef198f452",
          "9f89df328fda10e6249c7fd89d85f62eec7888508c6c1e5c5fc7aefe44949054", "test_match_str", 79),
    "3": ("f5469da9e6e259c1690c7ef54f1da1c19f65036f", "95f3f7c20a05e7ac490e768b8470b20538ef8581",
          "b310dbe0c3079fd9ff90859008c1d75536d13a5e3c17665eab79ef112c9bc850",
          "71b29a0c87d1863e015f135f42bc4b5af1f9ecdd05e3f1299533fbca307593e5", "test_unescape_html", 76),
    "5": ("b02b960c6bba834d9e7199ac53430c7933079dc8", "7dc2a74e0ac9cfa74cc9de6f586ffd5cc8bac0d9",
          "682301a6e26f5314fd25a3507d2fe0d41e6f8e260c56b259b1f916272a82ea5d",
          "452f68e8601f530377e6c126251720a97ac674bcac2e9ab5cb5115ebdc3c6902", "test_unified_timestamps", 65),
}


def prepare(root, case):
    with ZipFile(DATA/f"{case}.zip") as z:
        for f in z.namelist():
            name = f.partition("/")[2]
            if name.startswith(("youtube_dl/", "test/")) and not f.endswith("/"):
                assert ".." not in Path(name).parts
                p = root/"work"/name
                p.parent.mkdir(exist_ok=True, parents=True)
                p.write_bytes(z.read(f))
    (root/"work"/TEST).write_bytes((DATA/f"{case}.py").read_bytes())


def fetch_case(case):
    DATA.mkdir(exist_ok=True, parents=True)
    buggy, fixed, archive, test, _, _ = CASES[case]
    for ext, digest, url in [
        ("zip", archive, f"https://codeload.github.com/ytdl-org/youtube-dl/zip/{buggy}"),
        ("py", test, f"https://raw.githubusercontent.com/ytdl-org/youtube-dl/{fixed}/{TEST}")]:
        f = DATA/f"{case}.{ext}"
        data = f.read_bytes() if f.exists() else urlopen(url, timeout=45).read()
        if sha256(data).hexdigest() != digest:
            raise ValueError(f"unexpected input {f}")
        if not f.exists():
            f.write_bytes(data)


def baseline(case):
    fetch_case(case)
    target, count = CASES[case][-2:]
    with workspace() as root:
        prepare(root, case)
        result = box(root, "run", CMD)
        log = result.stderr.decode()
        if (result.returncode != 1 or f"Ran {count} tests" not in log or
                f": {target} (" not in log or not log.rstrip().endswith(("failures=1)", "errors=1)"))):
            raise RuntimeError(f"unexpected baseline {case}")
        if sys.argv[1] == "check":
            from brief import replay
            failure = replay(result.stderr, 2048, 1, "failures")
            assert failure == log[log.index("="*70):] and target in failure
            assert replay(result.stderr, 2048, 1, "tail") == "".join(log.splitlines(True)[-12:])
            print(case, len(result.stderr), "->", len(failure.encode()), "bytes in complete failure block")
        print(case, target, count, len(log), flush=True)


def evaluate(case, code):
    with workspace() as clean:
        prepare(clean, case)
        (clean/"work"/SRC).write_bytes(code)
        result = box(clean, "run", CMD)
        return (result.returncode == 0 and result.stderr.rstrip().endswith(b"\nOK") and
                f"Ran {CASES[case][-1]} tests".encode() in result.stderr)


def trial(d, name):
    case, mode = name.split("-")
    log = d/"main.log"
    with workspace() as root:
        prepare(root, case)
        task = (f"任务{secrets.token_hex(4)}。维护这个旧版Python项目。首先原样执行 {CMD} 找出失败原因，"
                f"只修改 {SRC}，做最小通用修复，保留已有行为。禁止改测试或硬编码答案。"
                "修改后原样重跑上述测试，测试命令不要加管道或重定向。自行选择所需输出，必要时按行回查。"
                "用两句话报告原因及验证结果。")
        with solver(root, log, "linear", [TEST], seconds=int(os.getenv("SEED_TRIAL_SECONDS", "360")),
                    brief=0 if mode=="full" else 2048, views=mode=="choose") as ask:
            ask(task)
        r = box(root, "snapshot", SRC)
        if r.returncode or not 0 < len(r.stdout) < 262144:
            raise ValueError("invalid source")
        (d/"candidate.py").write_bytes(r.stdout)
    rows = [json.loads(s) for s in log.read_text().splitlines() if s.startswith('{"event":')]
    return dict(passed=evaluate(case, r.stdout), tests=CASES[case][-1],
                views=dict(Counter(x["id"] for x in rows if x["event"]=="view")),
                lookups=sum(x["event"]=="journal_reference" for x in rows),
                invalid=sum(x["event"]=="invalid_command" for x in rows),
                codes=[x["code"] for x in rows if x["event"]=="command_exit"],
                bytes=sum(x["bytes"] for x in rows if x["event"]=="tool"),
                tool_s=round(sum(x["elapsed_us"] for x in rows if x["event"]=="tool_time")/1e6, 2))


if __name__ == "__main__":
    if sys.argv[1:] not in (["check"], ["live"]):
        raise SystemExit("usage: python3 -B tests/bugs.py check|live")
    with ThreadPoolExecutor(3) as pool:
        list(pool.map(baseline, CASES))
    if sys.argv[1] == "live":
        parallel("bugs", [f"{c}-{m}" for c in CASES for m in ("full","brief","choose")], trial, workers=6)
