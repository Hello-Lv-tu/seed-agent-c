"""Check each matched repair and summarize prompt, cache and delivery separately."""
import argparse
from collections import Counter
import json
from pathlib import Path
from statistics import median
import sys

from description import ARMS, REPEATS, RETENTION_ARMS, RETENTION_REPEATS
from repair import CASES

SCENARIOS = ("py-full","py-seed","go-full","go-seed")
METRICS = ("requests","tools","prompt","hit","miss","completion","peak","agent_s","wall_s",
           "tool_s","api_s","edits","reverts","tool_bytes","multi_requests","batched_tools",
           "http_errors","compactions","invalid","calls","filled","near_limit")


def retention_stats(events):
    edits = []
    modes = Counter(e["mode"] for e in events if e["event"] == "retain")
    counts = {mode:modes[mode] for mode in ("once","until_edit","keep","fallback")}
    counts.update(expired_once=0, expired_edit=0, rewrites=0, rewrite_prompt=0,
                  rewrite_miss=0, hidden=0, saved_bytes=0,
                  input_down=0, miss_up=0, shorter_with_more_misses=0)
    previous = None
    request_no = 0
    # Only include views whose request returned. A deadline can leave one pending.
    for i, req in enumerate(events):
        if req["event"] != "request":
            continue
        request_no += 1
        view = events[i-1]
        assert i and view["event"] == "view"
        counts["expired_once"] += view["once"]
        counts["expired_edit"] += view["until_edit"]
        counts["hidden"] += view["hidden"]
        counts["saved_bytes"] += view["saved_bytes"]
        if view["until_edit"]:
            edits.append(dict(request_no=request_no, expired=view["until_edit"], once=view["once"],
                              before_prompt=previous["prompt"], before_hit=previous["cached"],
                              after_prompt=req["prompt"], after_hit=req["cached"]))
        if view["once"] or view["until_edit"]:
            counts["rewrites"] += 1
            counts["rewrite_prompt"] += req["prompt"]
            miss = req["prompt"] - req["cached"]
            counts["rewrite_miss"] += miss
            if previous and previous["status"] == req["status"] == 200:
                shorter = req["prompt"] < previous["prompt"]
                more_misses = miss > previous["prompt"] - previous["cached"]
                counts["input_down"] += shorter
                counts["miss_up"] += more_misses
                counts["shorter_with_more_misses"] += shorter and more_misses
        previous = req
    return counts, edits


def load_arm(folder, name):
    path = folder/name
    report = json.loads((path/"result.json").read_text())
    events = [json.loads(line) for line in (path/"events.jsonl").read_text().splitlines()]
    requests = [r for r in events if r["event"] == "request"]
    assert report["requests"] == len(requests)
    assert report["prompt"] == sum(r["prompt"] for r in requests)
    assert report["hit"] == sum(r["cached"] for r in requests)
    assert report["completion"] == sum(r["completion"] for r in requests)
    batches = []
    for event in events:
        if event["event"] == "request":
            batches.append(0)
        elif event["event"] == "tool":
            batches[-1] += 1
    assert report["tools"] == sum(batches)
    tools = [r for r in events if r["event"] == "tool"]
    assert report["tool_bytes"] == sum(r["size"] for r in tools)
    assert abs(report["tool_s"] - sum(r["elapsed_us"] for r in tools)/1e6) <= 0.00501
    assert report["edits"] == sum(r["event"] == "transcript_edit" for r in events)
    if report["status"] == "done":
        log = (path/"acceptance.txt").read_text()
        count = CASES[name.split("-")[0]][2]
        if name.startswith("py"):
            accepted = f"Ran {count} tests" in log and log.strip().endswith("OK")
        else:
            accepted = sum(s.startswith("ok ") for s in log.splitlines()) == count and "FAIL" not in log
        assert report["passed"] == accepted
    counts = json.loads((folder/"counts.json").read_text())
    if folder.name == "retained":
        report["retention"], report["edit_events"] = retention_stats(events)
    return {**report, **counts, "first":requests[0]["prompt"],
            "multi_requests":sum(n > 1 for n in batches),
            "batched_tools":sum(max(0, n-1) for n in batches),
            "near_limit":sum(r["elapsed_us"] >= 89_900_000 for r in tools),
            "compactions":sum(r["event"] == "compaction" for r in events),
            "http_errors":sum(r["status"] != 200 for r in requests)}


def collect(root, labels=ARMS, repeats=REPEATS):
    data = {"plan":json.loads((root/"plan.json").read_text()), "pairs":[]}
    for name in SCENARIOS:
        for repeat in range(1,repeats+1):
            folder = root/f"{name}-{repeat}"
            starts = [json.loads((folder/a/"start.json").read_text()) for a in labels]
            assert starts[0][1] == starts[1][1]
            arms = {a:load_arm(folder/a,name) for a in labels}
            data["pairs"].append(dict(scenario=name, repeat=repeat, normalized_sha256=starts[0][1],
                                      start_gap_ms=round(abs(starts[0][0]-starts[1][0])*1000,2), **arms))
    return data


def summarize(pairs, labels=ARMS):
    for arm in labels:
        rows = [p[arm] for p in pairs]
        tally = {key:sum(r[key] for r in rows) for key in
                 ("passed","prompt","miss","completion","requests","tools","filled","calls","edits",
                  "multi_requests","batched_tools","compactions","http_errors","invalid","near_limit")}
        mid = {key:round(median(r[key] for r in rows),2)
               for key in ("prompt","miss","requests","tools","agent_s","wall_s")}
        print(arm, dict(Counter(r["status"] for r in rows)), tally, "median", mid)
        if arm == "retained":
            print("retention", {k:sum(r["retention"][k] for r in rows) for k in rows[0]["retention"]})
    both = [p for p in pairs if all(p[a]["passed"] for a in labels)]
    for sample, fields in ((pairs, ("prompt","miss","completion","requests","tools")),
                           (both, ("prompt","miss","agent_s","wall_s"))):
        if not sample:
            continue
        diff = {key:[p[labels[1]][key]-p[labels[0]][key] for p in sample] for key in fields}
        print(len(sample), f"pairs, {labels[1]} lower", {k:sum(x < 0 for x in v) for k,v in diff.items()})
        print("paired median delta", {k:round(median(v),2) for k,v in diff.items()})


def retention_costs(pairs):
    # USD per million tokens from FreeHand a5e3ebe, deepseek-v4.1-flash.
    # Include metered responses even when a deadline prevented a final estimate.
    def estimate(row):
        return (0.003*row["hit"] + 0.15*row["miss"] + 0.60*row["completion"])/1_000_000

    remaining = [p["retained"]["requests"] - e["request_no"] + 1
                 for p in pairs for e in p["retained"]["edit_events"]]
    print("requests from each edit expiry through finish, inclusive", remaining)
    for label in RETENTION_ARMS:
        rows = [p[label] for p in pairs]
        delivered = sum(r["passed"] for r in rows)
        total = sum(estimate(r) for r in rows)
        matched = sum(estimate(p[label]) for p in pairs if all(p[a]["passed"] for a in RETENTION_ARMS))
        print(label, "estimated USD", round(total, 6), "both passed USD", round(matched, 6))
        if delivered:
            print("per acceptance", round(total/delivered, 6), "USD",
                  round(sum(r["wall_s"] for r in rows)/delivered, 2), "session seconds")
    print("retained cheaper", sum(estimate(p["retained"]) < estimate(p["described"]) for p in pairs))


def audit(data, labels=ARMS, repeats=REPEATS):
    pairs = data["pairs"]
    assert data["plan"]["repeats"] == repeats
    assert len(pairs) == len(set(p["normalized_sha256"] for p in pairs)) == len(SCENARIOS)*repeats
    assert {(p["scenario"],p["repeat"]) for p in pairs} == {
        (s,i) for s in SCENARIOS for i in range(1,repeats+1)}
    for p in pairs:
        for arm in labels:
            r = p[arm]
            assert all(r[k] >= 0 for k in METRICS)
            assert r["miss"] == r["prompt"] - r["hit"]
            assert 0 <= r["filled"] <= r["calls"]
            assert r["multi_requests"] <= r["batched_tools"] <= r["tools"] <= r["calls"]
            assert r["multi_requests"] <= r["tools"] - r["batched_tools"] <= r["requests"]
            assert r["near_limit"] <= r["tools"]
            assert r["first"] <= r["peak"] <= r["prompt"]
            assert not r["passed"] or (r["changed"] and r["status"] == "done")
            assert r["agent_s"] <= r["wall_s"]
            if arm == "retained":
                t = r["retention"]
                assert sum(e["expired"] for e in r["edit_events"]) == t["expired_edit"]
                for e in r["edit_events"]:
                    assert 2 <= e["request_no"] <= r["requests"]
                    assert 0 <= e["before_hit"] <= e["before_prompt"] <= r["peak"]
                    assert 0 <= e["after_hit"] <= e["after_prompt"] <= r["peak"]
                assert all(v >= 0 for k,v in t.items() if k != "saved_bytes")
                assert t["expired_once"] <= t["once"] and t["expired_edit"] <= t["until_edit"]
                assert t["rewrites"] <= t["expired_once"] + t["expired_edit"] <= t["hidden"]
                assert t["shorter_with_more_misses"] <= t["input_down"] <= t["rewrites"]
                assert t["shorter_with_more_misses"] <= t["miss_up"] <= t["rewrites"]
                assert t["rewrites"] <= r["requests"] and t["rewrite_miss"] <= r["miss"]
                assert t["rewrite_miss"] <= t["rewrite_prompt"] <= r["prompt"]
                assert sum(t[k] for k in ("once","until_edit","keep","fallback")) <= r["calls"]
    for name in SCENARIOS:
        print(name)
        summarize([p for p in pairs if p["scenario"] == name], labels)
    print("all")
    summarize(pairs, labels)
    if labels == RETENTION_ARMS and data["plan"]["model"] == "deepseek-v4.1-flash":
        retention_costs(pairs)


if __name__ == "__main__":
    if not __debug__:
        sys.exit("audit requires assertions")
    parser = argparse.ArgumentParser()
    parser.add_argument("--retention", action="store_true")
    parser.add_argument("folder", nargs="?", type=Path)
    args = parser.parse_args()
    labels, repeats = (RETENTION_ARMS, RETENTION_REPEATS) if args.retention else (ARMS, REPEATS)
    if args.folder:
        data = collect(args.folder, labels, repeats)
        audit(data, labels, repeats)
        (args.folder/"report.json").write_text(json.dumps(data,indent=2)+"\n")
    else:
        name = "retention" if args.retention else "description"
        audit(json.loads(Path(f"results/{name}.json").read_text()), labels, repeats)
