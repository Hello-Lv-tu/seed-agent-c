"""Stage versioned suites and Linux x86-64 tools under build/, without sudo."""
from concurrent.futures import ThreadPoolExecutor
from hashlib import sha256
import json
import os
from pathlib import Path
import shutil
import subprocess
from urllib.request import urlopen
from zipfile import ZipFile

ROOT = Path("build/poly")
TOOLS = ROOT/"tools"
FILES = json.loads(Path("tests/poly-sources.json").read_text())


def fetch(name):
    url, digest = FILES[name]
    path = ROOT/name
    if not path.exists():
        path.parent.mkdir(parents=True, exist_ok=True)
        if name.endswith(".deb"):
            url = os.getenv("UBUNTU_MIRROR", "https://archive.ubuntu.com/ubuntu").rstrip("/") + "/pool/" + url.split("/pool/")[1]
        with urlopen(url, timeout=90) as response:
            data = response.read()
        if sha256(data).hexdigest() != digest:
            raise ValueError("download checksum mismatch: " + name)
        path.write_bytes(data)
    elif sha256(path.read_bytes()).hexdigest() != digest:
        raise ValueError("cache checksum mismatch: " + name)
    return path


def extract(path):
    if path.suffix == ".deb":
        subprocess.run(["dpkg-deb", "-x", path, TOOLS], check=True)
    elif path.suffix == ".tgz":
        dest = TOOLS/path.stem
        dest.mkdir(exist_ok=True)
        members = ["package/bin/node"] if path.stem == "node" else []
        subprocess.run(["tar", "-xzf", path, "--strip-components=1", "-C", dest, *members], check=True)
    else:
        dest = ROOT/"sources"/path.stem
        with ZipFile(path) as archive:
            for member in archive.infolist():
                if member.is_dir():
                    continue
                name = Path(member.filename.partition("/")[2])
                if not name.parts or name.is_absolute() or ".." in name.parts:
                    raise ValueError(member.filename)
                target = dest/name
                target.parent.mkdir(exist_ok=True, parents=True)
                target.write_bytes(archive.read(member))


if __name__ == "__main__":
    TOOLS.mkdir(exist_ok=True, parents=True)
    with ThreadPoolExecutor(6) as pool:
        for path in pool.map(fetch, FILES):
            extract(path)
    (TOOLS/"hosts").write_text("127.0.0.1 localhost\n")
    lock = Path("tests/poly-lock.json")
    shutil.copyfile(lock, TOOLS/"package-lock.json")
    (TOOLS/"package.json").write_text(json.dumps(json.loads(lock.read_text())["packages"][""]))
    subprocess.run(["./node/bin/node", "npm/bin/npm-cli.js", "ci", "--ignore-scripts",
                    "--no-fund", "--no-audit", "--prefer-offline", "--cache", "../npm-cache",
                    "--registry", "https://registry.npmjs.org"], cwd=TOOLS, check=True)
