"""Sandbox-only unittest adapter. Keep test evidence separate from source hints."""
import ast
from contextlib import redirect_stderr
import hashlib
import io
import json
from pathlib import Path
import sys
import traceback
import unittest


class Evidence(unittest.TextTestResult):
    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.issues = []

    def record(self, test, err):
        frames = traceback.extract_tb(err[2])
        relevant = [f for f in frames if f.filename.startswith("/work/")]
        if not relevant:
            relevant = frames[-1:]
        spans = [dict(file=f.filename.removeprefix("/work/"), line=f.lineno,
                      function=f.name, source=f.line) for f in relevant]
        self.issues.append(dict(test=test.id(), error=err[0].__name__, message=str(err[1]),
                                spans=spans))

    def addFailure(self, test, err):
        self.record(test, err)
        super().addFailure(test, err)

    def addError(self, test, err):
        self.record(test, err)
        super().addError(test, err)


def hints(issues, path, follow):
    # Only resolve names in the target module, without running code to find definitions.
    source = path.read_text()
    try:
        defs = {n.name: n for n in ast.parse(source).body if isinstance(n, ast.FunctionDef)}
    except SyntaxError:
        return []
    lines = source.splitlines()
    names = {}
    for issue in issues:
        for frame in reversed(issue["spans"]):
            if frame["file"] == str(path):
                names[frame["function"]] = None
            try:
                tree = ast.parse(frame["source"])
            except SyntaxError:
                continue
            for call in ast.walk(tree):
                if isinstance(call, ast.Call) and isinstance(call.func, ast.Name):
                    names[call.func.id] = None
    direct = set(names)
    if follow:
        for name in list(names):
            if name not in defs:
                continue
            for call in ast.walk(defs[name]):
                if isinstance(call, ast.Call) and isinstance(call.func, ast.Name):
                    names.setdefault(call.func.id, name)
    results = []
    for name in names:
        if name not in defs:
            continue
        node = defs[name]
        body = lines[node.lineno-1:node.end_lineno]
        results.append(dict(function=name, file=str(path), start=node.lineno, end=node.end_lineno,
                            excerpt="\n".join(body[:24])[:1400],
                            digest=hashlib.sha256("\n".join(body).encode()).hexdigest()))
        if name not in direct:
            results[-1]["called_by"] = names[name]
        if len(results) == 3:
            break
    return results


def report(result, log, mode):
    if mode == "full":
        return log
    if mode == "summary":
        offset = log.find("="*70)
        return log[offset:] if offset >= 0 else "\n".join(log.splitlines()[-2:])
    if not result.wasSuccessful() and not result.issues:
        return log
    facts = dict(tests=result.testsRun, ok=result.wasSuccessful(), skipped=len(result.skipped),
                 failures=len(result.failures), errors=len(result.errors), diagnostics=result.issues)
    related = hints(result.issues, Path("youtube_dl/utils.py"), "--follow" in sys.argv) if result.issues else []
    digest = hashlib.sha256(json.dumps([facts, related], sort_keys=True).encode()).hexdigest()
    for item in related:
        del item["digest"]
    if related:
        facts["possible_definitions_not_proven_causes"] = related
    previous = Path("/task/initial.sha256")
    if previous.exists() and previous.read_text() == digest:
        facts.pop("possible_definitions_not_proven_causes", None)
        facts["diagnostics"] = "same as initial run including related definitions; tests rerun"
    return json.dumps(dict(facts, fingerprint=digest), ensure_ascii=False, separators=(",", ":"))


if __name__ == "__main__":
    sys.path.insert(0, "/work")
    mode = "full" if "--full" in sys.argv else Path("/task/mode").read_text()
    suite = unittest.defaultTestLoader.loadTestsFromName("test.test_utils")
    output = io.StringIO()
    with redirect_stderr(output):
        result = unittest.TextTestRunner(stream=output, verbosity=2, resultclass=Evidence).run(suite)
    print(report(result, output.getvalue(), mode))
    sys.exit(not result.wasSuccessful())
