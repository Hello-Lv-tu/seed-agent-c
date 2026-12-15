"""Offline tests of actual requests produced by the pinned FreeHand runtime."""
import json
from pathlib import Path
import tempfile

from description import fingerprint
from description_report import retention_stats
from retention import Retention
from freehand import install, session, setup
from trials import workspace


def check(folder):
    policy = Retention(folder/"target")
    msg = dict(role="tool",tool_call_id="a",content="old")
    policy.record("a", {"retain":"once"}, "old", 1)
    assert policy.apply([msg], 2)["hidden"] == 0
    assert policy.apply([dict(msg, content="revised")], 3)["hidden"] == 0
    assert policy.apply([msg], 3)["once"] == 1 and msg["content"] == "old"
    assert policy.apply([msg], 4)["once"] == 0
    assert policy.record("a", {}, "old", 4) == "fallback"
    assert policy.apply([msg], 5)["hidden"] == 0

    calls = []

    def simulate(body, seconds):
        fingerprint(body, True, True)
        calls.append(body)
        seen = {m["tool_call_id"]:m["content"] for m in body["messages"] if m["role"] == "tool"}
        n = len(calls)
        msg = dict(role="assistant", content="")
        if n == 1:
            batch = [("keep","echo architecture"),("until_edit","cat target"),("once","printf 'scr%s\\n' atch"),
                     ("until_edit","echo failed; exit 1")]
        elif n == 2:
            assert "architecture" in seen["1-0"] and "old" in seen["1-1"]
            assert "scratch" in seen["1-2"] and "failed" in seen["1-3"]
            batch = [("keep","echo unrelated > other; echo old > target")]
        elif n == 3:
            assert "old" in seen["1-1"] and "failed" in seen["1-3"]
            assert seen["1-2"].startswith("[expired]")
            batch = [("until_edit","echo new > target; cat target"), ("until_edit","cat target")]
        elif n == 4:
            assert "architecture" in seen["1-0"]
            assert seen["1-1"].startswith("[expired]") and seen["1-3"].startswith("[expired] [exit 1")
            assert "new" in seen["3-0"] and "new" in seen["3-1"]
            batch = [("once","grep -q scratch /tmp/freehand/transcript.json && echo archived")]
        else:
            assert n == 5 and "archived" in seen["4-0"]
            msg["content"] = "done"
            batch = []
        if batch:
            msg["tool_calls"] = [dict(id=f"{n}-{i}",type="function",function=dict(name="bash",
                arguments=json.dumps(dict(command=cmd,description="test",retain=mode))))
                for i,(mode,cmd) in enumerate(batch)]
        return 200, {"choices":[dict(message=msg,finish_reason="stop")],
                     "usage":{"prompt_tokens":100,"completion_tokens":10}}

    with workspace(history=True) as root:
        (root/"work/target").write_text("old\n")
        install(root, "Retention smoke", False, "target")
        result = session(root,folder,simulate,30)
        assert result["status"] == "done" and len(calls) == 5
    events = [json.loads(line) for line in (folder/"events.jsonl").read_text().splitlines()]
    views = [e for e in events if e["event"] == "view"]
    assert [v["hidden"] for v in views] == [0,0,1,3,3]
    stats, edits = retention_stats(events)
    assert len(edits) == 1 and edits[0]["expired"] == 2 and edits[0]["request_no"] == 4
    assert stats["rewrites"] == 2 and stats["expired_edit"] == 2 and stats["expired_once"] == 1
    assert stats["hidden"] == 7 and stats["fallback"] == 0
    print("retention: paired IDs, failed result, unchanged file, edit, fresh output and archive passed")


if __name__ == "__main__":
    if not __debug__:
        raise SystemExit("checks require assertions enabled")
    setup()
    with tempfile.TemporaryDirectory(dir="build") as folder:
        check(Path(folder))
