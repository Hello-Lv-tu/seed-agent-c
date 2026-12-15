"""Fetch only public first-round contestant blobs, outside all solver workspaces."""
import concurrent.futures
import hashlib
import json
from pathlib import Path
import re
from urllib.request import Request, urlopen

REPO = "chen-006/meow-ai-arena"
REV = "3baa074b2a9db79c755583d0d1669232a8ffb141"
PREFIX = "warehouse/workspace/"
DEST = Path("build/warehouse-public")
DEST.mkdir(mode=0o700, parents=True, exist_ok=True)

def fetch(url):
    req = Request(url, headers={"User-Agent": "seed-agent-public-lab"})
    with urlopen(req, timeout=40) as response:
        return response.read()

tree = json.loads(fetch(f"https://api.github.com/repos/{REPO}/git/trees/{REV}?recursive=1"))
if tree["sha"] != REV or tree["truncated"]:
    raise ValueError("wrong or incomplete tree")
blobs = {x["path"][len(PREFIX):]: x for x in tree["tree"]
         if x["path"].startswith(PREFIX) and x["type"] == "blob"}
if len(blobs) != 29:
    raise ValueError("unexpected contestant package")
def sha(data):
    return hashlib.sha1(b"blob %d\0" % len(data) + data).hexdigest()
def download(name):
    meta = blobs[name]
    if not re.fullmatch(r"[\w./-]+", name) or '..' in name or name.startswith('/') or meta["mode"] not in ("100644","100755"):
        raise ValueError(name)
    path = DEST/name
    if path.exists() and sha(path.read_bytes()) == meta["sha"]:
        return
    data = fetch(f"https://raw.githubusercontent.com/{REPO}/{REV}/{PREFIX}{name}")
    if sha(data) != meta["sha"] or data.startswith(b"version https://git-lfs.github.com"):
        raise ValueError(f"invalid or LFS blob: {name}")
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(data)
with concurrent.futures.ThreadPoolExecutor(6) as pool:
    list(pool.map(download, sorted(blobs)))
if set(p.relative_to(DEST).as_posix() for p in DEST.rglob('*') if not p.is_dir()) != blobs.keys():
    raise ValueError("unexpected file in staging directory")
for p in (DEST/'src').iterdir():
    if p.read_bytes() != (DEST/'baseline'/p.name).read_bytes():
        raise ValueError("baseline mismatch")
print(REV, len(blobs), 'verified public contestant files')
