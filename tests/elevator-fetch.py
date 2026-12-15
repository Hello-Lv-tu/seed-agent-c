"""Stage just the engine and first-round public files used by this experiment."""
from concurrent.futures import ThreadPoolExecutor
from hashlib import sha256
from pathlib import Path
from urllib.parse import quote
from urllib.request import urlopen

REV = "3baa074b2a9db79c755583d0d1669232a8ffb141"
BASE = f"https://raw.githubusercontent.com/chen-006/meow-ai-arena/{REV}/elevator/"
DEST = Path("build/elevator-public")
FILES = {
    "run.py": "engine/run.py",
    "sim/__init__.py": "engine/sim/__init__.py",
    "sim/engine.py": "engine/sim/engine.py",
    "sim/scenario.py": "engine/sim/scenario.py",
    "dispatch/__init__.py": "workspace/示例程序/dispatch/__init__.py",
    "API.md": "workspace/_共用/接口说明.md",
    "gen.py": "workspace/_共用/tools/gen.py",
    "requirements.md": "workspace/第一阶段/需求说明.md",
}
HASHES = {
    "run.py": "db9b1c20bfacb717ecaa0ace7c7cb21d968631e50abedd680066694fdb5edc94",
    "sim/__init__.py": "e3b0c44298fc1c149afbf4c8996fb92427ae41e4649b934ca495991b7852b855",
    "sim/engine.py": "cfc5c29ae286fcdf87224f692bc3180c4ab64a588e231342c3c057329c3a9576",
    "sim/scenario.py": "0ceb18f73be04407cedae1ee8e4e3e0c919c04f2e0621e3168d0fb6fef65d3e6",
    "dispatch/__init__.py": "e8716a4346c15e2ff14403eecc6b8494a68e8c2de19cdb195bec27be2b2bf4af",
    "API.md": "fdfeddaf475599724d1b0318aea0098eeae76ab5b8473c33bb7da2f9e6cbbc44",
    "gen.py": "d3338ef56a00eed8fe3ad85ade28346b9eb1980664820dab63adec5df37653f7",
    "requirements.md": "363b0508b23da3a4951cde812afe1ad7bec51e300772e9ad37d18606c37686da",
}


def fetch(name):
    path = DEST / name
    if path.exists():
        data = path.read_bytes()
    else:
        with urlopen(BASE + quote(FILES[name]), timeout=30) as r:
            data = r.read()
    if sha256(data).hexdigest() != HASHES[name]:
        raise ValueError(f"unexpected public input {name}")
    if not path.exists():
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(data)


with ThreadPoolExecutor(4) as pool:
    list(pool.map(fetch, FILES))
print(REV, len(FILES), "elevator inputs verified")
