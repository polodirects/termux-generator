#!/usr/bin/env python3
"""Save a copy of the user's own work to the phone's shared storage, and put it back after a reinstall.

The copy lives in the backups folder (config folder.backups), outside the app, so deleting the app does not delete it.
It holds: style.json (the look), review/data (past requests and each video's state) and the editor's style notes.
It never holds the Claude login, API keys or the secret token. Files over 20 MB are left out.

  python3 backup.py save        make the copy (prints one JSON line)
  python3 backup.py restore     put the newest copy back
  python3 backup.py info        when the copy was made, or null
"""
import glob
import json
import os
import sys
import tarfile
import time

KIT = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, KIT)
import config  # noqa: E402

DEST = os.environ.get("PD_BACKUPS") or config.BACKUPS
NAME = "pocket-editor-my-work.tar.gz"
FILE = os.path.join(DEST, NAME)
DATA = os.path.join(KIT, "review", "data")
BIGGEST = 20 * 1024 * 1024
TOTAL = 300 * 1024 * 1024
HOME = os.environ.get("PD_HOME") or os.path.expanduser("~")


def memory_dirs():
    return sorted(glob.glob(os.path.join(HOME, ".claude", "projects", "*", "memory")))


def save():
    os.makedirs(DEST, exist_ok=True)
    tmp = FILE + ".part"
    used = 0
    count = 0
    with tarfile.open(tmp, "w:gz") as t:
        style = os.path.join(KIT, "style.json")
        if os.path.isfile(style):
            t.add(style, "style.json")
            count += 1
        for root, dirs, files in os.walk(DATA):
            dirs[:] = [d for d in dirs if d != "__pycache__"]
            for f in files:
                p = os.path.join(root, f)
                try:
                    size = os.path.getsize(p)
                except OSError:
                    continue
                if os.path.islink(p) or size > BIGGEST or used + size > TOTAL:
                    continue
                used += size
                t.add(p, os.path.join("review", "data", os.path.relpath(p, DATA)))
                count += 1
        for d in memory_dirs()[:1]:
            for p in glob.glob(os.path.join(d, "*.md")):
                if os.path.isfile(p) and os.path.getsize(p) <= BIGGEST:
                    t.add(p, os.path.join("memory", os.path.basename(p)))
                    count += 1
    os.replace(tmp, FILE)
    return {"ok": True, "files": count, "bytes": os.path.getsize(FILE), "folder": DEST}


def info():
    if not os.path.isfile(FILE):
        return {"saved": None}
    return {"saved": int(os.path.getmtime(FILE)), "bytes": os.path.getsize(FILE)}


def _target(name):
    """Where a name inside the copy goes. Only the three places above; anything else is refused."""
    if name == "style.json":
        return os.path.join(KIT, "style.json")
    parts = name.split("/")
    if ".." in parts or name.startswith("/") or not parts[-1]:
        return None
    if parts[0] == "review" and parts[1:2] == ["data"] and len(parts) > 2:
        return os.path.join(DATA, *parts[2:])
    if parts[0] == "memory" and len(parts) == 2 and parts[1].endswith(".md"):
        dirs = memory_dirs()
        return os.path.join(dirs[0], parts[1]) if dirs else None
    return None


def restore():
    if not os.path.isfile(FILE):
        return {"ok": False, "why": "none"}
    count = 0
    with tarfile.open(FILE, "r:gz") as t:
        for m in t:
            if not m.isreg():
                continue
            dest = _target(m.name)
            if not dest:
                continue
            os.makedirs(os.path.dirname(dest), exist_ok=True)
            src = t.extractfile(m)
            with open(dest + ".part", "wb") as out:
                out.write(src.read())
            os.replace(dest + ".part", dest)
            count += 1
    return {"ok": True, "files": count}


if __name__ == "__main__":
    what = sys.argv[1] if len(sys.argv) > 1 else "info"
    fn = {"save": save, "restore": restore, "info": info}.get(what)
    if not fn:
        sys.exit("use: backup.py save | restore | info")
    try:
        print(json.dumps(fn()))
    except (OSError, tarfile.TarError) as e:
        print(json.dumps({"ok": False, "why": "error", "message": str(e)}))
        sys.exit(1)
