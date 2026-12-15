"""Inside Bubblewrap: original FreeHand loop and tools, stdio instead of network."""
import json
from pathlib import Path
import shutil
import sys
import time

sys.path.insert(0, "/task/runtime")
import agent
import providers


def emit(event, **fields):
    print(json.dumps(dict(event=event, **fields)), flush=True)


def post(runtime, url, headers, body, read_stream):
    emit("request", body=body)
    status, reply = json.loads(sys.stdin.readline())
    if status != 200:
        raise providers.HTTPStatusError(status, json.dumps(reply))
    return reply


class Runner(agent.Agent):
    @property
    def tools(self):
        if self.cfg.get("paper_schema"):
            return agent._tool_specs(self.user)
        return super().tools

    def tool_bash(self, args, k):
        start = time.monotonic()
        timeout = args.get("timeout_s")
        try:
            if 90 < float(timeout) <= 86400:
                args = dict(args, timeout_s=90)
        except (ValueError, TypeError):
            pass
        result = super().tool_bash(args, k)
        emit("tool", elapsed_us=int((time.monotonic()-start)*1e6), size=len(result.encode()),
             transcript="transcript.json" in args.get("command", ""))
        return result

    def journal(self, kind, **fields):
        if kind in ("transcript_edit","transcript_revert","compaction"):
            emit(kind)
        super().journal(kind, **fields)


providers._post = post
session = Path("/tmp/freehand")
runtime = Runner(session)
runtime.log_to_stderr = False
for src, dest in [("prompt.md","prompt.md"), ("job.txt","task.md"), ("config.json","config.json")]:
    shutil.copyfile(Path("/task")/src, session/dest)
rc = runtime.run()
emit("finish", status=runtime.meta["status"], edits=runtime.meta["transcript_edits"],
     estimated_usd=runtime.meta["cost_usd"] if runtime.meta["cost_known"] else None)
sys.exit(rc)
