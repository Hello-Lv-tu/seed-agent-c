"""Small command-line view of the same Seed verifier used in history replay."""
import json
from pathlib import Path
import time
from verify import go_tests, python_tests

lang, mode = json.loads(Path("/task/repair.json").read_text())
state = Path("/cache/check.json")
previous = None
if mode == "seed":
    previous = json.loads(state.read_text()) if state.exists() else {}
start = time.monotonic()
report = {"go": go_tests, "py": python_tests}[lang](previous, details=True)
if "state" in report:
    temp = state.with_suffix(".tmp")
    temp.write_text(json.dumps(report.pop("state")))
    temp.replace(state)
duration = round(time.monotonic()-start, 3)
with Path("/cache/checks.jsonl").open("a") as log:
    print(json.dumps([report["ran"], report["total"], len(report["failed"]), duration]), file=log)
print(f"Executed {report['ran']} of {report['total']}, failures {len(report['failed'])}, "
      f"skipped {len(report['skipped'])}, {duration}s. Final acceptance runs the entire suite.")
raise SystemExit(int(bool(report["failed"])))
