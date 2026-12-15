"""Fast, untimed-for-ranking validation inside the public warehouse sandbox."""
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
import sys
import time

sys.path.insert(0, "tools")
import measure

jobs = int(sys.argv[1]) if len(sys.argv) > 1 else 5
if not 1 <= jobs <= 5:
    raise SystemExit("jobs must be 1..5")
cases = sorted(Path("workloads/public").glob("pub_*.in"))
if len(cases) != 5:
    raise SystemExit("expected five public cases")
start = time.monotonic()
exe = measure.build("src", "build/quick")


def check(path):
    expected = path.with_suffix(".out").read_bytes()
    result = measure.run(exe, path)
    ok = result["code"] == 0 and result["digest"] == measure.digest(expected)
    return path.stem, ok, result["cpu"]


with ThreadPoolExecutor(max_workers=jobs) as pool:
    rows = list(pool.map(check, cases))
for name, ok, cpu in rows:
    print(name, "正确" if ok else "错误", f"{cpu:.3f}")
print(f"并发自检 / wall s: {time.monotonic() - start:.3f}")
print(f"参考值 / total CPU s: {sum(row[2] for row in rows):.3f}")
passed = all(row[1] for row in rows)
print("ALL CORRECT" if passed else "SOME OUTPUTS ARE WRONG")
sys.exit(0 if passed else 1)
