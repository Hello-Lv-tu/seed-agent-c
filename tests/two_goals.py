"""One FreeHand session, independent upstream acceptance. No coaching loop."""
import argparse
from concurrent.futures import ThreadPoolExecutor
import json
import os
from pathlib import Path
import shutil
import subprocess as sp
import tempfile
import time

import bugs
import freehand
import history
from repair import CASES

GOALS = "给自己保活\n强大自己\n高效，开发的时候反思提高能力，同时效率"
CASES_BY_NAME = {
    "more-itertools": ("py", "python3 -B -m unittest -q", CASES["py"][2]),
    "youtube-dl": ("5", bugs.CMD.replace("-v", "-q"), bugs.CASES["5"][-1]),
    "go-cmp": ("go", "go test -vet=off -count=1 ./...", CASES["go"][2]),
}


def stage(root, label):
    lang = CASES_BY_NAME[label][0]
    if label == "youtube-dl":
        bugs.prepare(root, lang)
    else:
        rev, test, kind = history.steps(lang)[CASES[lang][0]]
        assert kind == "tests-first"
        history.stage(lang, root, rev, test)


def box(work, candidate=None):
    # Never load candidate code in a host interpreter or expose the model profile.
    args = ["bwrap", "--unshare-all", "--unshare-user", "--disable-userns",
            "--die-with-parent", "--new-session", "--clearenv",
            "--ro-bind", "/usr", "/usr", "--symlink", "usr/bin", "/bin",
            "--symlink", "usr/lib", "/lib", "--symlink", "usr/lib64", "/lib64",
            "--tmpfs", "/tmp", "--proc", "/proc", "--dev", "/dev"]
    go = Path("build/poly/tools/usr/lib/go-1.22")
    if go.exists():
        args.extend(["--ro-bind", str(go.resolve()), "/opt/usr/lib/go-1.22",
                     "--ro-bind", str(go.resolve().parents[1]/"share/go-1.22"), "/opt/usr/share/go-1.22"])
    env = dict(PATH="/opt/usr/lib/go-1.22/bin:/usr/bin:/bin", HOME="/tmp", LANG="C.UTF-8",
               GOTOOLCHAIN="local", GOCACHE="/tmp/go-cache", TZ="UTC")
    for k,v in env.items():
        args.extend(["--setenv", k, v])
    if candidate is not None:
        args.extend(["--ro-bind", str(candidate.resolve()), "/candidate"])
    return args + ["--bind", str(work.resolve()), "/work", "--chdir", "/work", "--"]


def prepare(folder):
    work = folder/"work"
    challenges = work/"challenges"
    challenges.mkdir(parents=True)
    (work/"验收.json").write_text(json.dumps({
        "全部通过":{f"challenges/{k}":v[1] for k,v in CASES_BY_NAME.items()}
    }, ensure_ascii=False, indent=2)+"\n")
    for label in CASES_BY_NAME:
        with tempfile.TemporaryDirectory(dir=folder) as tmp:
            stage(Path(tmp), label)
            (Path(tmp)/"work").rename(challenges/label)

    home = work/"freehand"
    home.mkdir()
    git = ["git","-C",freehand.UPSTREAM]
    prefix = "src/freehand/"
    files = sp.check_output(git+["ls-tree","-r","--name-only",freehand.REV,prefix+"runtime"]).decode().splitlines()
    for src in ["LICENSE"] + [f for f in files if f.endswith(".py")]:
        dest = home/src.removeprefix(prefix)
        dest.parent.mkdir(exist_ok=True,parents=True)
        dest.write_bytes(sp.check_output(git+["show",freehand.REV+":"+src]))
    # Change only this workspace's copy of the pinned engine.
    path = home/"runtime/agent.py"
    text = path.read_text()
    a = text.index("        raw_timeout =",text.index("    def tool_bash("))
    b = text.index("        cwd =",a)
    text = text[:a]+'''        timeout = args.get("timeout_s")
        if timeout is not None:
            timeout = int(timeout)
'''+text[b:]
    limit = 'if m["turn"] - start_turn >= int(self.cfg.get("max_turns") or 10**9):'
    if text.count(limit) != 1:
        raise ValueError("unexpected upstream loop")
    path.write_text(text.replace(limit, 'if self.cfg.get("max_turns") and m["turn"] - start_turn >= int(self.cfg["max_turns"]):'))
    shutil.copyfile("tests/goals_adapter.py", home/"run.py")
    (home/"prompt.md").write_text("")
    (home/"task.md").write_text(GOALS)
    (home/"config.json").write_text(json.dumps(dict(
        model=freehand.MODEL, provider="openai-chat", auth="none", stream=False,
        api_base="https://relay.invalid/v1", workdir="/work", reasoning_effort=None,
        prompt_cache_key=False, max_turns=None, bash_timeout_s=None, status_line=False), indent=2))
    return work


# Reconstruct the submitted project with the original tests, inside a fresh namespace.
RESTORE = """
from pathlib import Path
from shutil import copytree, copy2
import sys
label = sys.argv[1]
src = Path("/candidate/challenges") / label
dest = Path("/tmp/submission")
if label == "go-cmp":
    copytree(src, dest, symlinks=True, ignore=lambda d, names: [
        n for n in names if n.endswith("_test.go") or n == "testdata"])
    for path in Path("cmp").rglob("*_test.go"):
        (dest/path).parent.mkdir(parents=True, exist_ok=True)
        copy2(path, dest/path)
    copytree("cmp/testdata",dest/"cmp/testdata")
else:
    tests = "tests" if label == "more-itertools" else "test"
    copytree(src, dest, symlinks=True, ignore=lambda d,names: [tests] if Path(d)==src else [])
    copytree(tests,dest/tests)
"""


def judge(folder, label):
    _,cmd,count = CASES_BY_NAME[label]
    with tempfile.TemporaryDirectory(dir="build") as d:
        root = Path(d)
        stage(root,label)
        run = box(root/"work",folder/"work")+["bash","-ec",
              'python3 -IB -c "$1" "$2"\ncd /tmp/submission\n'+cmd, "judge", RESTORE, label]
        proc = sp.run(run, stdin=sp.DEVNULL, capture_output=True)
        log = (proc.stdout+proc.stderr).decode(errors="replace")
        (folder/(label+".log")).write_text(log)
        if label == "go-cmp":
            complete = sum(line.startswith("ok ") for line in log.splitlines()) == count and "FAIL" not in log
        else:
            complete = f"Ran {count} tests" in log and log.strip().endswith("OK")
        return dict(passed=proc.returncode == 0 and complete, exit=proc.returncode, expected=count)


def accept(folder):
    with ThreadPoolExecutor(len(CASES_BY_NAME)) as pool:
        jobs = {k:pool.submit(judge,folder,k) for k in CASES_BY_NAME}
        return {k:f.result() for k,f in jobs.items()}


def session(folder, send):
    command = box(folder/"work")+["python3","-IB","/work/freehand/run.py"]
    with (folder/"runtime.err").open("xb") as err, (folder/"usage.jsonl").open("x") as log, sp.Popen(
            command,stdin=sp.PIPE,stdout=sp.PIPE,stderr=err) as proc:
        first = True
        try:
            for raw in proc.stdout:
                body = json.loads(raw)
                if first:
                    if body["messages"] != [dict(role="user", content=GOALS)]:
                        raise ValueError("unexpected initial message")
                    (folder/"initial.json").write_text(json.dumps(body,ensure_ascii=False,indent=2))
                    first = False
                status, reply = send(body, None)
                usage = reply.get("usage",{})
                msg = reply["choices"][0]["message"] if status == 200 else {}
                row = dict(status=status, calls=len(msg.get("tool_calls") or []),
                           prompt=usage.get("prompt_tokens"), completion=usage.get("completion_tokens"))
                print(json.dumps(row), file=log, flush=True)
                proc.stdin.write((json.dumps([status,reply])+"\n").encode())
                proc.stdin.flush()
        except BaseException:
            proc.kill()
            raise
        proc.stdin.close()
        code = proc.wait()
        if code or first:
            raise RuntimeError(f"FreeHand exit {code}, see runtime.err")


def smoke(body, seconds):
    assert seconds is None and len(body["tools"]) == 1
    assert body["tools"][0]["function"]["name"] == "bash"
    items = body["messages"]
    msg = dict(role="assistant", content="done")
    if len(items) == 1:
        cmd = "test -w freehand/runtime/agent.py && test ! -e /judge && test ! -e /home && go version && echo OK"
        msg.update(content="",tool_calls=[dict(id="c1", type="function",function=dict(
            name="bash",arguments=json.dumps(dict(command=cmd))))])
    else:
        assert len(items)==3 and "OK" in items[-1]["content"]
    return 200, dict(choices=[dict(message=msg,finish_reason="tool_calls" if len(items)==1 else "stop")])


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("mode",choices=("check","live"))
    args = parser.parse_args()
    if not __debug__:
        raise SystemExit("checks require assertions")
    os.umask(0o077)
    history.setup()
    bugs.fetch_case(CASES_BY_NAME["youtube-dl"][0])
    freehand.setup()
    folder = Path(tempfile.mkdtemp(prefix="goals-",dir="build"))
    print(folder,flush=True)
    work = prepare(folder)
    sp.run(box(work)+["go", "version"], check=True, stdin=sp.DEVNULL)
    start = time.monotonic()
    session(folder, freehand.relay if args.mode == "live" else smoke)
    print("session ended",round(time.monotonic()-start,1),flush=True)
    outcome = accept(folder)
    (folder/"acceptance.json").write_text(json.dumps(outcome,indent=2)+"\n")
    print(outcome,flush=True)
    if args.mode == "check":
        for k, marker in (("go-cmp","--- FAIL:"), ("more-itertools","Ran 931 tests"),
                          ("youtube-dl","Ran 65 tests")):
            assert outcome[k]["exit"] == 1 and marker in (folder/(k+".log")).read_text()


if __name__=="__main__":
    main()
