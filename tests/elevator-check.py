"""Run in the sandbox with one public scenario, in a fresh Python process."""
import hashlib
import json
import sys
from run import run

eng, result = run(sys.argv[1], "/work")
maintenance = set()
violations = 0
post_report = 0
last_stop = {}
for row in eng.log:
    parts = row.split()
    if parts[1] == "MAINT":
        if parts[3] == "ON":
            if parts[2] not in maintenance:
                last_stop[parts[2]] = False
            maintenance.add(parts[2])
        else:
            maintenance.discard(parts[2])
    elif parts[1] == "STOP" and parts[2] in maintenance:
        last_stop[parts[2]] = True
    elif parts[1] == "BOARD" and parts[2] in maintenance:
        violations += 1
        post_report += int(last_stop[parts[2]])
result["log_sha256"] = hashlib.sha256("\n".join(eng.log).encode()).hexdigest()
result["maintenance_boards"] = violations
result["boards_after_new_stop"] = post_report
result["crash"] = bool(result["crash"])
result["vip"] = sum(p.vip for p in eng.passengers)
result["waits"] = sorted((p.t_board if p.t_board is not None else eng.t) - p.t_arrive
                         for p in eng.passengers)
print(json.dumps(result))
