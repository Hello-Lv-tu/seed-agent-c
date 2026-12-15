"""Inside the sandbox only. Record per-test calls and query current source by name."""
import ast
from contextlib import redirect_stderr
import hashlib
import io
import json
from pathlib import Path
import sys
import unittest

SRC = Path("youtube_dl/utils.py")
TEST = Path("test/test_utils.py")
INDEX = Path("/task/index.json")


def digest(text):
    return hashlib.sha256(text.encode()).hexdigest()


def index():
    text = SRC.read_text()
    tree = ast.parse(text)
    definitions = {}
    rest = []
    for n in tree.body:
        if isinstance(n, ast.FunctionDef) and n.name not in definitions:
            definitions[n.name] = n
            # Changes to module bindings, order, defaults or decorators affect import-time behavior.
            rest.append((n.name, ast.dump(n.args), [ast.dump(d) for d in n.decorator_list]))
        else:
            rest.append(ast.dump(n))
    globals_key = digest(repr(rest) + TEST.read_text())
    keys = {name: digest(ast.dump(n)) for name, n in definitions.items()}
    return text, definitions, keys, globals_key


class Trace(unittest.TestResult):
    def __init__(self, defs):
        super().__init__()
        self.by_line = {line: name for name, n in defs.items()
                        for line in range(min([n.lineno]+[x.lineno for x in n.decorator_list]), n.end_lineno+1)}
        self.calls = {}

    def startTest(self, test):
        super().startTest(test)
        self.current = set()
        sys.setprofile(self.observe)

    def observe(self, frame, event, arg):
        if event == "call" and frame.f_code.co_filename == "/work/" + str(SRC):
            # Map comprehensions and nested helpers back to the containing function.
            self.current.add(self.by_line.get(frame.f_code.co_firstlineno, "*"))

    def stopTest(self, test):
        sys.setprofile(None)
        self.calls[test.id()] = sorted(self.current)
        super().stopTest(test)


def capture(pending=None):
    _, defs, keys, module = index()
    suite = (unittest.defaultTestLoader.loadTestsFromName("test.test_utils") if pending is None
             else unittest.defaultTestLoader.loadTestsFromNames(pending))
    result = Trace(defs)
    with redirect_stderr(io.StringIO()):
        suite.run(result)
    failed = [t.id() for t, _ in result.failures + result.errors]
    return dict(calls=result.calls, failed=failed, keys=keys, module=module)


def impact(before):
    _, _, keys, module = index()
    changed = {k for k in keys.keys() | before["keys"].keys() if keys.get(k) != before["keys"].get(k)}
    all_dirty = module != before["module"]
    dirty = [t for t, deps in before["calls"].items()
             if all_dirty or changed.intersection(deps) or (changed and "*" in deps)]
    return dict(changed=sorted(changed), module_changed=all_dirty, pending=dirty,
                review_notes=sorted(set(dirty).intersection(before["failed"])))


def show(names):
    text, defs, _, _ = index()
    lines = text.splitlines()
    for name in names:
        n = defs.get(name)
        if n is None:
            print("unknown function", name)
            continue
        print(f"{SRC}:{n.lineno}-{n.end_lineno}")
        print("\n".join(lines[n.lineno-1:n.end_lineno]))


if __name__ == "__main__":
    sys.path.insert(0, "/work")
    if sys.argv[1:] == ["--capture"]:
        print(json.dumps(capture()))
    elif sys.argv[1:] == ["--refresh"]:
        previous = json.loads(INDEX.read_text())
        status = impact(previous)
        if status["module_changed"]:
            print(json.dumps(capture()))
            sys.exit()
        todo = status["pending"]
        current = capture(todo)
        if set(current["calls"]) != set(todo):
            raise ValueError("unexpected selected tests")
        current["calls"] = {**previous["calls"], **current["calls"]}
        current["failed"] += sorted(set(previous["failed"]) - set(todo))
        print(json.dumps(current))
    elif sys.argv[1:] == ["--status"]:
        print(json.dumps(impact(json.loads(INDEX.read_text()))))
    else:
        show(sys.argv[1:])
