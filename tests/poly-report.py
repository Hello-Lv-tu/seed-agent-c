"""Reconstruct the cache from the recorded selected failures, then check it."""
from collections import Counter
import json
from pathlib import Path
import sys

from poly import GROUPS


def audit(lang, data):
    groups = set(GROUPS[lang].split())
    deps = data["dependencies"]
    rows = data["rows"]
    assert set(data["groups"]) == set(deps) == groups
    assert [r["mask"] for r in rows] == [0, 1, 3, 2, 0, 3, 0]
    previous, cache = 0, set()
    totals = Counter(groups=len(groups), setup=data["probe_build_s"]+data["trace_s"])
    for i, row in enumerate(rows):
        changed = row["mask"] ^ previous
        assert row["changed"] == changed
        selected = {g for g in groups if not i or any(changed & (1 << bit) for bit in deps[g])}
        assert selected == set(row["selected"])
        assert set(row["selected_failed"]) <= selected
        full = set(row["full"])
        assert full <= groups and bool(full) == bool(row["mask"])
        cache = (cache - selected) | set(row["selected_failed"])
        assert sorted(cache) == row["reused_result"]
        assert sorted(full - cache) == row["missed"]
        assert sorted(cache - full) == row["stale"]
        previous = row["mask"]
        if i:
            totals.update(total=len(groups), selected=len(selected), failed=len(full),
                          missed=len(full-cache), stale=len(cache-full))
            for key in ("build_s", "full_s", "selected_s", "full_bytes", "selected_bytes"):
                totals[key] += row[key]
    return totals


if __name__ == "__main__":
    if not __debug__:
        sys.exit("Run without -O to enable audit checks")
    folder = Path(sys.argv[1]) if len(sys.argv) > 1 else Path("results/poly")
    total = Counter()
    for lang in GROUPS:
        row = audit(lang, json.loads((folder/(lang+".json")).read_text()))
        total.update(row)
        print(lang, {k:round(v, 3) for k,v in row.items()})
    print("all", {k:round(v, 3) for k,v in total.items()})
