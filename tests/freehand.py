"""Run pinned, upstream FreeHand in Seed's disconnected repair lab."""
from concurrent.futures import ThreadPoolExecutor
import http.client
import json
import os
from pathlib import Path
import shutil
import stat
import subprocess as sp
import tempfile
import time
from urllib.parse import urlsplit

from repair import CASES, configure, judge, request
from trials import workspace

UPSTREAM = Path("build/freehand/upstream")
REV = "a5e3ebefb17393649549ff855551e4fd74bccadc"
MODEL = "deepseek-v4.1-flash"


def setup():
    if not UPSTREAM.exists():
        UPSTREAM.mkdir(parents=True)
        sp.run(["git","init","-q",UPSTREAM], check=True)
    if sp.run(["git","-C",UPSTREAM,"cat-file","-e",REV], stderr=sp.DEVNULL).returncode:
        sp.run(["git","-C",UPSTREAM,"fetch","--depth=1","https://github.com/microsoft/FreeHand.git",REV],
               timeout=120, check=True)


def install(root, job, paper, target=None):
    task = root/"task"
    (task/"job.txt").write_text(job)
    shutil.copyfile("tests/freehand_adapter.py", task/"adapter.py")
    (task/"runtime").mkdir()
    git = ["git","-C",UPSTREAM]
    prefix = "src/freehand/"
    files = sp.check_output(git+["ls-tree","-r","--name-only",REV,prefix+"runtime"]).decode().splitlines()
    for name in [prefix+"prompt.md"] + [n for n in files if n.endswith(".py")]:
        (task/name.removeprefix(prefix)).write_bytes(sp.check_output(git+["show",REV+":"+name]))
    config = dict(provider="openai-chat", auth="none", model=MODEL, api_base="https://relay.invalid/v1",
                  workdir="/work", stream=False, prompt_cache_key=False, bash_timeout_s=90,
                  reasoning_effort=None, max_turns=None, paper_schema=paper)
    if target:
        shutil.copyfile("tests/retention.py", task/"runtime/retention.py")
        config["retention_target"] = target
    (task/"config.json").write_text(json.dumps(config))


def relay(body, seconds):
    # The sandbox supplies only a chat payload. Destination and credentials stay outside.
    if (body.get("model") != MODEL or body.get("stream") is not False
            or set(body) != {"messages","model","stream","tools"}
            or [t["function"]["name"] for t in body["tools"]] != ["bash"]):
        raise ValueError("unexpected FreeHand request")
    path = Path(os.environ.get("SEED_PROFILE", Path.home()/".config/seed/profile"))
    with os.fdopen(os.open(path, os.O_RDONLY | os.O_NOFOLLOW)) as fp:
        st = os.fstat(fp.fileno())
        if not stat.S_ISREG(st.st_mode) or st.st_uid != os.geteuid() or st.st_mode & 0o077 or st.st_size > 16384:
            raise ValueError("invalid profile permissions")
        base, model, key = fp.read().splitlines()
    url = urlsplit(base)
    if model != MODEL or url.scheme != "https" or not url.hostname or url.query or url.fragment:
        raise ValueError("expected the same HTTPS model as Seed")
    conn = http.client.HTTPSConnection(url.hostname, url.port, timeout=seconds)
    try:
        conn.request("POST",url.path.rstrip("/")+"/chat/completions",json.dumps(body).encode(),
                     {"Content-Type":"application/json", "Authorization":"Bearer "+key})
        response = conn.getresponse()
        data = response.read()
        if response.status != 200:
            # Never hand transport error bodies or headers to the model.
            return response.status, {"error":{"message":"Chat request rejected","code":"invalid_request_error"}}
        return 200, json.loads(data)
    finally:
        conn.close()


def session(root, folder, send, seconds):
    start = time.monotonic()
    report = dict(status="interrupted", requests=0, tools=0, edits=0, reverts=0,
                  mentions=0, prompt=0, hit=0, completion=0, peak=0, api_s=0, tool_s=0, tool_bytes=0)
    with (folder/"events.jsonl").open("x") as log, (folder/"runtime.err").open("xb") as err, sp.Popen(
            ["bash","tests/sandbox.sh",root,"freehand",str(seconds)],
            stdin=sp.PIPE, stdout=sp.PIPE, stderr=err) as proc:
        try:
            for raw in proc.stdout:
                event = json.loads(raw)
                kind = event["event"]
                if kind == "request":
                    body = event.pop("body")
                    t = time.monotonic()
                    remaining = seconds-(t-start)
                    if remaining <= 0:
                        break
                    status, reply = send(body,min(remaining, int(os.getenv("SEED_HTTP_TIMEOUT","180"))))
                    duration = time.monotonic()-t
                    usage = reply.get("usage") or {}
                    n = usage.get("prompt_tokens",0)
                    hit = (usage.get("prompt_tokens_details") or {}).get("cached_tokens") or usage.get("prompt_cache_hit_tokens",0)
                    report["requests"] += 1
                    report["api_s"] += duration
                    report["peak"] = max(report["peak"], n)
                    report["prompt"] += n
                    report["hit"] += hit
                    report["completion"] += usage.get("completion_tokens",0)
                    event.update(status=status, prompt=n, cached=hit, elapsed=round(duration,3),
                                 completion=usage.get("completion_tokens",0))
                    proc.stdin.write((json.dumps([status,reply])+"\n").encode())
                    proc.stdin.flush()
                elif kind == "tool":
                    report["tools"] += 1
                    report["tool_s"] += event["elapsed_us"]/1e6
                    report["tool_bytes"] += event["size"]
                    report["mentions"] += int(event["transcript"])
                elif kind == "transcript_revert":
                    report["reverts"] += 1
                elif kind == "transcript_edit":
                    report["edits"] += 1
                elif kind == "finish":
                    report.update({k:event[k] for k in ("status","edits","estimated_usd")})
                print(json.dumps(event), file=log, flush=True)
        except (BrokenPipeError, TimeoutError):
            report["status"] = "transport_timeout"
        finally:
            try:
                proc.stdin.close()
            except BrokenPipeError:
                pass
            code = proc.wait()
    if code == 124 or (report["status"] != "done" and time.monotonic()-start >= seconds):
        report["status"] = "deadline"
    elif code and report["status"] == "interrupted":
        raise RuntimeError(f"runtime failed {code}, see local runtime.err")
    report["miss"] = report["prompt"] - report["hit"]
    for k in ("api_s","tool_s"):
        report[k] = round(report[k],2)
    return report


def smoke(folder, paper):
    turns = []
    image = ("data:image/png;base64,iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwC"
             "AAAAC0lEQVR42mNk+A8AAQUBAScY42YAAAAASUVORK5CYII=")
    edited = [{"role":"user","content":"KEEP"},
              {"role":"user","content":[{"type":"image_url","image_url":{"url":image}}]}]
    def simulate(body, timeout):
        turns.append(body)
        n = len(turns)
        messages = str(body["messages"])
        assert body["tools"][0]["function"]["name"] == "bash" and len(body["tools"]) == 1
        spec = body["tools"][0]["function"]["parameters"]
        assert ("description" in spec["required"]) != paper
        assert set(spec["properties"]) == ({"command","timeout_s"} if paper else {"command","timeout_s","description"})
        msg = {"role":"assistant","content":"done"}
        if n in (1,2,3):
            value = {1:json.dumps(edited), 2:'bad-json',
                     3:'[{"role":"user","content":"REJECT"}]'}[n]
            cmd = "printf '%s' '"+value+"' > /tmp/freehand/transcript.json"
            args = {"command":cmd}
            if not paper:
                args["description"] = "Check transcript updates"
            msg.update(content="",tool_calls=[dict(id=str(n),type="function",function=dict(
                name="bash",arguments=json.dumps(args)))])
        if n == 2:
            assert body["messages"][1:3] == edited and "ORIGINAL" not in messages
            assert "[harness] turn 1" in messages and "cached 0" in messages
        if n == 3:
            assert "could not be loaded" in messages
        if n == 4:
            assert body["messages"][1]["content"] == "REJECT"
            return 400, {"error":{"message":"invalid messages"}}
        if n == 5:
            assert "restored" in messages and "KEEP" in messages
        return 200, {"choices":[dict(message=msg,finish_reason="stop")],
                     "usage":{"prompt_tokens":100,"completion_tokens":10}}
    with workspace(history=True) as root:
        install(root, "ORIGINAL", paper)
        report = session(root,folder,simulate,30)
        print(report)
        assert len(turns)==5 and report["status"]=="done" and report["edits"]==2 and report["reverts"]==1


def trial(out, name, paper, *, job=None, send=relay, retention=False):
    lang, mode = name.split("-")
    folder = out/name
    folder.mkdir()
    _, path, _ = CASES[lang]
    start = time.monotonic()
    with workspace(history=True) as root:
        source = configure(root, lang, mode)
        original = source.read_bytes()
        install(root, job or request(path), paper, path if retention else None)
        result = session(root,folder,send,int(os.getenv("SEED_TRIAL_SECONDS","420")))
        result["agent_s"] = round(time.monotonic()-start,2)
        snap = sp.run(["bash","tests/sandbox.sh",root,"snapshot",path],capture_output=True,timeout=25)
        valid = snap.returncode == 0 and 0 < len(snap.stdout) < 524288
        if not valid:
            result["status"] = "snapshot_failed"
            result["snapshot_exit"] = snap.returncode
        result["changed"] = valid and snap.stdout != original
        completed = result["status"] == "done" and valid
        if valid:
            (folder/("candidate" if completed else "partial")).write_bytes(snap.stdout)
        checks = root/"cache/checks.jsonl"
        result["checks"] = []
        if checks.is_file() and not checks.is_symlink() and checks.stat().st_size < 65536:
            for line in checks.read_text().splitlines():
                row = json.loads(line)
                if len(row) == 4 and all(isinstance(n,(int,float)) for n in row):
                    result["checks"].append(row)
    (folder/"session.json").write_text(json.dumps(result,indent=2))
    result["passed"] = False
    if completed:
        result["passed"], log = judge(lang,snap.stdout)
        (folder/"acceptance.txt").write_text(log)
    result["wall_s"] = round(time.monotonic()-start,2)
    (folder/"result.json").write_text(json.dumps(result,indent=2))
    print(name,result,flush=True)
    return result


if __name__ == "__main__":
    import argparse
    parser = argparse.ArgumentParser()
    parser.add_argument("mode", choices=("check","live","paper"))
    parser.add_argument("arms", nargs="*")
    args = parser.parse_args()
    names = [f"{lang}-{mode}" for lang in CASES for mode in ("full","seed")]
    if args.arms and (args.mode == "check" or not set(args.arms) <= set(names)
                      or len(set(args.arms)) != len(args.arms)):
        parser.error("choose unique live arms from " + ", ".join(names))
    if args.mode == "check" and not __debug__:
        parser.error("checks require assertions enabled")
    os.umask(0o077)
    setup()
    folder = Path(tempfile.mkdtemp(prefix="fh-", dir="build"))
    print(folder, flush=True)
    if args.mode == "check":
        for paper in (True, False):
            check = folder/("paper" if paper else "current")
            check.mkdir()
            smoke(check, paper)
    else:
        names = args.arms or names
        with ThreadPoolExecutor(4) as pool:
            jobs = {n:pool.submit(trial,folder,n,args.mode=="paper") for n in names}
            results = {n:job.result() for n,job in jobs.items()}
        (folder/"summary.json").write_text(json.dumps(results,indent=2)+"\n")
        if any(r["status"] != "done" for r in results.values()):
            raise SystemExit(1)
