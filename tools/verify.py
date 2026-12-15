"""Seed experiment: one process per revision, one durable record per project."""
import ast
import hashlib
import io
import json
from pathlib import Path
import subprocess as sp
import sys
import unittest


def digest(obj):
    return hashlib.sha256(json.dumps(obj, sort_keys=True).encode()).hexdigest()


def flatten(suite):
    for test in suite:
        if isinstance(test, unittest.TestSuite):
            yield from flatten(test)
        else:
            yield test


def fingerprints():
    keys, lines, bindings = {}, {}, {}
    for path in sorted(Path.cwd().rglob("*.py")):
        scope = str(path)
        header = []
        for node in ast.parse(path.read_bytes()).body:
            if not isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
                header.append(ast.dump(node))
                continue
            key = scope + ":" + node.name
            if key in keys:
                header.append(ast.dump(node))
                continue
            keys[key] = digest(ast.dump(node))
            decorators = node.decorator_list
            signature = [ast.dump(d) for d in decorators]
            if isinstance(node, ast.ClassDef):
                signature.extend(ast.dump(d) for d in node.bases + node.keywords)
            else:
                signature.append(ast.dump(node.args))
            header.append((node.name, signature))
            start = decorators[0].lineno if decorators else node.lineno
            for line in range(start, node.end_lineno + 1):
                lines[scope, line] = key
        bindings[scope] = header
    return keys, lines, digest([sys.version, bindings])


class Trace(unittest.TextTestResult):
    def __init__(self, *args, lines, calls, **kwargs):
        super().__init__(*args, **kwargs)
        self.lines, self.calls = lines, calls

    def observe(self, code, offset):
        if code.co_filename.startswith("/work/"):
            key = self.lines.get((code.co_filename, code.co_firstlineno), "*")
            self.current.add(key)
        # One hit per code location suffices, including calls in worker threads.
        return sys.monitoring.DISABLE

    def startTest(self, test):
        super().startTest(test)
        self.current = set()
        sys.monitoring.restart_events()
        events = sys.monitoring.events
        sys.monitoring.set_events(0, events.PY_START | events.PY_RESUME)

    def stopTest(self, test):
        sys.monitoring.set_events(0, 0)
        self.calls[test.id()] = sorted(self.current)
        super().stopTest(test)


def python_tests(previous, details=False):
    sys.path.insert(0, "/work")
    loader = unittest.TestLoader()
    tests = list(flatten(loader.discover(".")))
    if loader.errors:
        raise RuntimeError(loader.errors)
    ids = [t.id() for t in tests]
    if not ids or len(set(ids)) != len(ids):
        raise ValueError("empty or duplicate test ids")
    selected = tests
    stream = io.StringIO()
    runner = unittest.TextTestRunner(stream=stream, verbosity=2)
    if previous is not None:
        keys, lines, binding = fingerprints()
        old = previous.get("keys", {})
        changed = {k for k in old.keys() | keys.keys() if old.get(k) != keys.get(k)}
        reset = binding != previous.get("binding")
        current_ids = set(ids)
        calls = {k:v for k,v in previous.get("calls", {}).items() if k in current_ids}
        retry = set(previous.get("failed", []) + previous.get("skipped", []))
        selected = [t for t in tests if reset or t.id() not in calls or t.id() in retry
                    or changed.intersection(calls[t.id()])
                    or (changed and ("*" in calls[t.id()] or not calls[t.id()]
                                     or type(t).__module__ == "doctest"))]
        monitor = sys.monitoring
        monitor.use_tool_id(0, "seed")
        def tracing(*args, **kwargs):
            result = Trace(*args, lines=lines, calls=calls, **kwargs)
            for event in (monitor.events.PY_START, monitor.events.PY_RESUME):
                monitor.register_callback(0, event, result.observe)
            return result
        runner.resultclass = tracing
    result = runner.run(unittest.TestSuite(selected))
    failed = sorted({getattr(t, "test_case", t).id() for t,_ in result.failures+result.errors})
    if result.testsRun != len(selected) or not set(failed) <= set(ids) or result.unexpectedSuccesses:
        raise RuntimeError(stream.getvalue()[-700:])
    if details and failed:
        for test, message in (result.failures + result.errors)[:5]:
            print(test, message[-1500:])
    report = dict(total=len(tests), inventory=digest(sorted(ids)), ran=result.testsRun,
                  failed=failed, skipped=sorted(t.id() for t,_ in result.skipped),
                  output_bytes=len(stream.getvalue().encode()))
    if previous is not None:
        if set(calls) != set(ids):
            raise ValueError("incomplete test trace")
        report.update(reset=reset, changed=len(changed), edges=sum(map(len,calls.values())),
                      refreshed=sum(calls[t.id()] != previous.get("calls",{}).get(t.id())
                                    for t in selected if t.id() in previous.get("calls",{})),
                      state=dict(keys=keys, binding=binding, calls=calls, failed=failed,
                                 skipped=report["skipped"]))
    return report


def go_index():
    # Build two graphs: normal imports propagate, test-only imports stop at their suite.
    template = '{{.ImportPath}}|{{.Dir}}|{{join .Imports " "}}|{{join .TestImports " "}} {{join .XTestImports " "}}'
    listing = sp.check_output(["go", "list", "-f", template, "./..."], text=True)
    links, roots, files = {}, {}, {}
    for line in listing.splitlines():
        pkg, folder, deps, extra = line.split("|")
        links[pkg] = set(deps.split())
        base = Path(folder)
        sources = list(base.glob("*.go"))
        files[pkg] = [p for p in sources if not p.name.endswith("_test.go")]
        tests = [p for p in sources if p.name.endswith("_test.go")]
        if tests:
            roots[pkg] = (set(extra.split()) | {pkg}, tests + list((base/"testdata").rglob("*")))
    version = sp.check_output(["go", "version"], text=True)
    signatures, graph = {}, {}
    for name, (pending, paths) in roots.items():
        seen = set()
        while pending:
            dep = pending.pop()
            if dep in seen or dep not in links:
                continue
            seen.add(dep)
            paths.extend(files[dep])
            pending.update(links[dep])
        graph[name] = sorted(seen)
        paths.extend([Path("go.mod"), Path("go.sum")])
        signatures[name] = digest([version, graph[name], {
            str(p): hashlib.sha256(p.read_bytes()).hexdigest() for p in paths if p.is_file()}])
    if not signatures:
        raise ValueError("no Go test packages")
    return signatures, graph


def go_tests(previous, details=False):
    selected = ["./..."]
    if previous is not None:
        keys, graph = go_index()
        selected = [k for k,v in keys.items() if previous.get("keys",{}).get(k) != v
                    or k in previous.get("failed",[])]
    statuses, size = {}, 0
    if selected:
        proc = sp.run(["go", "test", "-vet=off", "-count=1", *selected], capture_output=True)
        size = len(proc.stdout) + len(proc.stderr)
        for line in proc.stdout.decode().splitlines():
            parts = line.split()
            if len(parts) >= 3 and parts[0] in ("ok", "FAIL") and parts[2].endswith("s"):
                statuses[parts[1]] = parts[0]
        if not statuses or proc.returncode != int("FAIL" in statuses.values()) or proc.stderr:
            raise RuntimeError((proc.stdout[-700:], proc.stderr[-500:]))
        if details and proc.returncode:
            print(proc.stdout.decode(errors="replace")[-6000:])
    if previous is not None and set(statuses) != set(selected):
        raise ValueError("incomplete package results")
    inventory = keys if previous is not None else statuses
    failed = sorted(k for k,v in statuses.items() if v == "FAIL")
    report = dict(total=len(inventory), inventory=digest(sorted(inventory)), ran=len(statuses),
                  failed=failed, skipped=[], output_bytes=size)
    if previous is not None:
        old = previous.get("graph", {})
        report.update(selected=selected, edges=sum(map(len,graph.values())),
                      refreshed=sum(k in old and old[k]!=v for k,v in graph.items()),
                      state=dict(keys=keys, graph=graph, failed=failed))
    return report


if __name__ == "__main__":
    state = Path("/task/previous.json")
    previous = None
    if sys.argv[2].startswith("seed") or sys.argv[2] == "audit":
        previous = json.loads(state.read_text()) if state.exists() else {}
    verify = {"go": go_tests, "py": python_tests}[sys.argv[1]]
    print(json.dumps(verify(previous)))
