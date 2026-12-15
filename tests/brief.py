"""Measure diagnostic excerpts with matched, disposable maintenance tasks."""
import json
import os
import secrets
import subprocess as sp
import sys

from trials import START, RULES, box, grade, parallel, read_candidate, solver, stage, workspace


def replay(data, threshold, status=0, view=None):
    with workspace() as root:
        (root/"task/data").write_bytes(data)
        (root/"task/sample.sh").write_text(f"cat /task/data\nexit {status}\n")
        profile = root/"mock"
        profile.write_text("https://example.invalid/v1\nmock\ntest-only\n")
        profile.chmod(0o600)
        env = dict(os.environ, SEED_PROFILE=str(profile), SEED_CONTEXT="linear",
                   SEED_LAB_BRIEF=str(threshold), SEED_METRICS="1")
        env.pop("SEED_LAB_JOURNAL", None)
        env.pop("SEED_MOCK_VIEW", None)
        env["SEED_LAB_VIEWS"] = str(int(view is not None))
        if view:
            env["SEED_MOCK_VIEW"] = view
        r = sp.run(["build/test-brief", root, "score.c"], input="test\n", text=True,
                   env=env, capture_output=True, timeout=60)
        if r.returncode:
            raise RuntimeError(r.stderr)
        messages = [json.loads(s)["messages"][-1]["content"] for s in r.stdout.splitlines()
                    if s.startswith("{")]
        log = root/"notes/output-1.txt"
        if view == "full":
            assert messages[0] == data.decode() + f"\nexit={status}"
            return messages[0]
        if view:
            assert log.read_bytes() == data and messages[0].startswith(f"[exit={status} ")
            return messages[0].partition("\n")[2]
        if threshold and len(data) > threshold:
            assert log.read_bytes() == data[:1048576].decode(errors="ignore").encode()
            assert len(messages[0].encode()) < threshold
            if b"marker" in data:
                assert "marker" not in messages[0] and "marker" in messages[1]
                assert messages[1].endswith("exit=0")
                assert messages[1].encode().startswith(data[:3000])
                assert not (root/"notes/output-2.txt").exists()
        else:
            assert not log.exists()
        assert messages[0].endswith(f"exit={status}")
        return messages[0]


CASES = {"short": (0, 81201), "verbose": (140, 81202), "lookup": (140, 81203)}
RUN = "bash /task/check.sh"
BROKEN = START.replace("x * 37", "amount * 37")
FIXED = START.replace("return x * 37 / 1000;", "long long y=37LL*x;return (y+(y<0?-500:500))/1000;").replace(
    "(units + 11) / 12", "units<=0?0:1+(units-1)/12")


def setup(root, case):
    lines, seed = CASES[case]
    stage(root, 1, seed)
    (root/"work/score.c").write_text(BROKEN)
    # Public sample with synthetic noise. The independent oracle is never mounted here.
    (root/"task/demo.c").write_text(r'''
#include <stdio.h>
int fee(int); int packs(int);
int main(void) {
    int errors = 0;
    if (fee(500)!=19 || fee(-500)!=-19) {puts("FAIL fee rounding"); ++errors;}
    if (packs(-3)!=0 || packs(13)!=2 || packs(2147483647)!=178956971) {
        puts("FAIL packs boundaries"); ++errors;
    }
    printf("checked fee and packs, failures=%d\n",errors);
    return !!errors;
}
''')
    (root/"task/check.sh").write_text(f'''
for ((i=0;i<{lines};i++)); do printf 'build: checking exported symbol group %04d\\n' "$i"; done
echo "profile id=settlement-{seed}"
gcc -O2 -std=c17 -Wall -Werror score.c /task/demo.c -o /tmp/demo && /tmp/demo
rc=$?
for ((i=0;i<{lines};i++)); do printf 'cleanup: removing temporary object %04d\\n' "$i"; done
echo "check exit=$rc"
exit "$rc"
''')


def offline():
    data = ("中" * 1000 + "\nmarker\nscore.c:22: error: 错误\n" + "完" * 1000).encode()
    raw = replay(data, 0, 1)
    assert raw == data.decode() + "\nexit=1"
    msg = replay(data, 2048, 1)
    assert "[L3] score.c:22: error: 错误" in msg
    assert replay(b"z"*2048, 2048) == "z"*2048 + "\nexit=0"
    assert "TRUNCATED" not in replay(b"a"*80000+b"\nmarker\n"+b"b"*2000, 2048)
    assert "TRUNCATED" in replay(b"x"*1100000, 2048, 124)
    assert "TRUNCATED" in replay(("测"*350000).encode(), 2048)
    assert not replay(data, 2048, 1, "status")
    assert replay(data, 2048, 1, "tail") == data.decode()
    replay(data, 2048, 1, "full")
    for case in CASES:
        with workspace() as root:
            setup(root, case)
            assert not grade(root)
            bad = box(root, "run", RUN)
            assert bad.returncode and b"error:" in bad.stderr
            (root/"work/score.c").write_text(START)
            assert not grade(root) and b"FAIL" in box(root, "run", RUN).stdout
            (root/"work/score.c").write_text(FIXED)
            assert grade(root) and box(root, "run", RUN).returncode == 0
    print("capture, excerpt, read-only lookup, exit status and independent oracles passed")


def trial(d, name):
    case, mode = name.split("-")
    threshold = 0 if mode == "full" else int(os.getenv("SEED_LAB_BRIEF", "2048"))
    log = d/"main.log"
    with workspace() as root:
        setup(root, case)
        text = (f"批次{secrets.token_hex(4)}。修复 C17 文件 score.c。先原样运行 {RUN} 观察错误，再读代码。"
                + RULES[0] + RULES[1] + "保留所有接口和无关代码。改后再原样运行 " + RUN +
                "，不要重定向或过滤该命令。可按需查阅日志。最后用两句话说明验证结果。")
        if case == "lookup":
            text += "另将检查日志中 profile id= 后的值单独写入 profile.txt 以供交接。"
        with solver(root, log, "linear", ["score.c"], seconds=int(os.getenv("SEED_TRIAL_SECONDS","360")),
                    brief=threshold) as ask:
            ask(text)
        code = read_candidate(root, "score.c")
        (d/"final.c").write_bytes(code)
        profile = None
        if case == "lookup":
            profile = box(root, "snapshot", "profile.txt").stdout.strip() == f"settlement-{CASES[case][1]}".encode()
    with workspace() as clean:
        setup(clean, case)
        (clean/"work/score.c").write_bytes(code)
        passed = grade(clean)
    rows = [json.loads(s) for s in log.read_text().splitlines() if s.startswith('{"event":')]
    excerpts = [r for r in rows if r["event"]=="excerpt"]
    return dict(passed=passed, profile=profile, threshold=threshold, excerpts=len(excerpts),
                saved=sum(r["saved"] for r in excerpts), returned=sum(r["returned"] for r in excerpts),
                lookups=sum(r["event"]=="journal_reference" for r in rows),
                codes=[r["code"] for r in rows if r["event"]=="command_exit"],
                command_bytes=sum(r["bytes"] for r in rows if r["event"]=="tool" and r["name"]=="run_command"))


if __name__ == "__main__":
    if sys.argv[1:] == ["offline"]:
        offline()
    elif sys.argv[1:] == ["live"]:
        parallel("brief", [f"{c}-{m}" for c in CASES for m in ("full","brief")], trial, workers=4)
    else:
        raise SystemExit("usage: python3 -B tests/brief.py offline|live")
