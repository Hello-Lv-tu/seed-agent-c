"""Seed experiment for the single-file repair lab. Runs inside the offline sandbox."""
import hashlib
import os
from pathlib import Path
import stat

FIELD = {
    "type":"string",
    "enum":["keep", "until_edit", "once"],
    "description":(
        "Choose how long to show this output. keep: durable project facts or instructions. "
        "until_edit: source views or test results, expire when the repair target changes. "
        "once: disposable exploration, visible for the next model turn only. "
        "Expired text remains in /tmp/freehand/transcript.json."
    ),
}


def version(target):
    try:
        with os.fdopen(os.open(target, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK), "rb") as f:
            if not stat.S_ISREG(os.fstat(f.fileno()).st_mode):
                return None
            data = f.read(524288)
            return hashlib.sha256(data).digest() if len(data) < 524288 else None
    except FileNotFoundError:
        return b"missing"
    except OSError:
        return None


class Retention:
    def __init__(self, target):
        self.target = Path(target)
        self.records = {}
        self.expired = set()

    def record(self, ident, args, result, turn):
        mode = args.get("retain") if isinstance(args, dict) else None
        if mode not in FIELD["enum"]:
            mode = "fallback"
        if ident in self.records:
            # A reused ID cannot safely identify which message to expire.
            self.records[ident] = None
        elif ident:
            stamp = version(self.target) if mode == "until_edit" else None
            self.records[ident] = mode, stamp, turn, hashlib.sha256(result.encode()).digest()
        return mode

    def apply(self, messages, turn):
        current = version(self.target)
        stats = dict(once=0, until_edit=0, hidden=0, saved_bytes=0)
        for i, msg in enumerate(messages):
            if msg.get("role") != "tool":
                continue
            ident = msg.get("tool_call_id")
            entry = self.records.get(ident)
            if not entry:
                continue
            mode, stamp, created, digest = entry
            stale = (mode == "once" and turn > created+1) or (
                mode == "until_edit" and current is not None and stamp is not None and current != stamp)
            if not stale and ident not in self.expired:
                continue
            raw = msg["content"].encode()
            if hashlib.sha256(raw).digest() != digest:
                continue
            if ident not in self.expired:
                self.expired.add(ident)
                stats[mode] += 1
            # Keep the call/result pair and FreeHand's exit or timeout line.
            tail = msg["content"].rsplit("\n", 1)[-1]
            status = tail if tail.startswith(("[exit ", "[killed after ")) else ""
            replacement = "[expired] " + status
            messages[i] = dict(msg, content=replacement)
            stats["hidden"] += 1
            stats["saved_bytes"] += len(raw) - len(replacement.encode())
        return stats
