"""Run matched FreeHand repairs. Hold the prompt and task fixed within each pair."""
from concurrent.futures import ThreadPoolExecutor
from copy import deepcopy
import hashlib
import json
import os
from pathlib import Path
from queue import Empty, Queue
import sys
import tempfile
from threading import Barrier
import time

from freehand import MODEL, REV, relay, setup, trial
from repair import CASES, request

ARMS = ("plain", "described")
REPEATS = 5
RETENTION_ARMS = ("described", "retained")
RETENTION_REPEATS = 3


def fingerprint(body, described, retained=False):
    normalized = deepcopy(body)
    params = normalized["tools"][0]["function"]["parameters"]
    if retained:
        from retention import FIELD
        if params["properties"].pop("retain") != FIELD:
            raise ValueError("retention schema changed")
        params["required"].remove("retain")
    if described:
        field = params["properties"].pop("description")
        if field["type"] != "string" or not field["description"]:
            raise ValueError("description schema changed")
        params["required"].remove("description")
    if set(params["properties"]) != {"command", "timeout_s"} or params["required"] != ["command"]:
        raise ValueError("unexpected bash schema")
    return hashlib.sha256(json.dumps(normalized, sort_keys=True).encode()).hexdigest()


def pair(root, name, repeat, cores, arms):
    path = root/f"{name}-{repeat}"
    path.mkdir()
    job = request(CASES[name.split("-")[0]][1])
    h = {}

    def verify():
        if len(set(h.values())) != 1:
            raise ValueError("first request did not match")
    gate = Barrier(2, action=verify, timeout=30)

    def one(arm, cpu):
        os.sched_setaffinity(0, cpu)
        described = arm != "plain"
        retained = arm == "retained"
        out = path/arm
        out.mkdir()
        counts = dict(calls=0, filled=0, invalid=0)
        start = None

        def send(body, seconds):
            nonlocal start
            if start is None:
                h[arm] = fingerprint(body, described, retained)
                gate.wait()
                start = time.time()
                (out/"start.json").write_text(json.dumps([start, h[arm]]))
            status, response = relay(body, seconds)
            if status == 200:
                for call in response["choices"][0]["message"].get("tool_calls") or []:
                    counts["calls"] += 1
                    try:
                        args = json.loads(call["function"]["arguments"])
                        text = args.get("description")
                        counts["filled"] += int(isinstance(text, str) and bool(text.strip()))
                    except (ValueError, TypeError, AttributeError, KeyError):
                        counts["invalid"] += 1
            (out/"counts.json").write_text(json.dumps(counts))
            return status, response

        try:
            result = trial(out, name, not described, job=job, send=send, retention=retained)
            return result["status"]
        except Exception as exc:
            gate.abort()
            (out/"exception.txt").write_text(type(exc).__name__)
            print("error", path.name, arm, type(exc).__name__, flush=True)
            return "exception"

    # Swap CPU placement and launch order across repeats.
    order = arms if bool(repeat % 2) == name.endswith("seed") else arms[::-1]
    print("start", path.name, flush=True)
    with ThreadPoolExecutor(2) as pool:
        runs = [pool.submit(one, arm, cores[i]) for i,arm in enumerate(order)]
        print("end", path.name, [f.result() for f in runs], flush=True)


def lane(root, queue, cores, arms):
    while True:
        try:
            name, repeat = queue.get_nowait()
        except Empty:
            return
        pair(root, name, repeat, cores, arms)


def main(retention=False):
    arms = RETENTION_ARMS if retention else ARMS
    repeats = RETENTION_REPEATS if retention else REPEATS
    os.umask(0o077)
    setup()
    root = Path(tempfile.mkdtemp(prefix="retain-" if retention else "desc-", dir="build"))
    print(root, flush=True)
    cpus = sorted(os.sched_getaffinity(0))
    slots = int(os.getenv("SEED_PAIR_JOBS", "6"))
    if not 2 <= slots <= 6:
        raise ValueError("SEED_PAIR_JOBS must be 2..6")
    config = dict(model=MODEL, revision=REV, repeats=repeats, slots=slots,
                  seconds=int(os.getenv("SEED_TRIAL_SECONDS","420")))
    (root/"plan.json").write_text(json.dumps(config))
    queues = {lang:Queue() for lang in CASES}
    for repeat in range(1,repeats+1):
        for mode in ("seed","full"):
            for lang in queues:
                queues[lang].put((f"{lang}-{mode}",repeat))
    with ThreadPoolExecutor(slots) as pool:
        jobs = []
        for i in range(slots):
            lang = "py" if i < (2 if slots >= 4 else 1) else "go"
            cores = [[cpus[(i*4+j*2+d) % len(cpus)] for d in range(2)] for j in range(2)]
            jobs.append(pool.submit(lane,root,queues[lang],cores,arms))
        for job in jobs:
            job.result()
    if any(root.glob("*/*/exception.txt")):
        raise SystemExit("incomplete sessions, see exception.txt in the affected runs")


if __name__ == "__main__":
    if sys.argv[1:] not in ([], ["retention"]):
        sys.exit("usage: description.py [retention]")
    main(bool(sys.argv[1:]))
