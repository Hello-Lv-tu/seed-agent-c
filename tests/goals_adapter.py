"""Run inside the workspace. The chat transport has no credentials here."""
import json
from pathlib import Path
import sys

sys.path.insert(0, "/work/freehand/runtime")
import agent
import providers


def chat(runtime, url, headers, body, read_stream):
    if body["messages"][0] == {"role":"system", "content":""}:
        body["messages"].pop(0)
    print(json.dumps(body), flush=True)
    status, reply = json.loads(sys.stdin.readline())
    if status != 200:
        raise providers.HTTPStatusError(status, json.dumps(reply))
    return reply


class Runner(agent.Agent):
    @property
    def tools(self):
        tools = agent._tool_specs(self.user)
        tools[0]["description"] = "bash(command, timeout_s?)"
        return tools


providers._post = chat
runtime = Runner(Path("/work/freehand"))
runtime.log_to_stderr = False
sys.exit(runtime.run())
