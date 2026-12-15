"""Automatic tidy-up of leftovers. Standard library only. Never touches a user's video, recording, project or final file.

  python3 sweep.py            tidy now (does nothing while a render job is running)
  python3 sweep.py --list     only print what it would do

What it removes (only things the kit itself made, only when old enough, only when no job holds the lock):
  - half-written files (*.part, *.part.*, *.tmp, *.new<pid>, *.progress) older than 6 hours, in work/, review/data/, logs/, jobs/
  - the job scratch folder jobs/tmp
  - Python scratch folders (tmp*) and fxtest-* folders older than 6 hours in the system temp folder and work/
  - render chunk folders (work/<video>/chunks) of a render that failed, older than 24 hours, when no job could still resume
It also caps the logs that only ever grow (server.log, permission-log.jsonl, ai-usage.jsonl, logs/*.log): over 1 MB keeps the newest half.
Called: when the panel starts, once a day, and after every render (jobs.py)."""
import contextlib
import fcntl
import glob
import os
import shutil
import sys
import tempfile
import time

KIT = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, KIT)
JOBS = os.path.join(KIT, "jobs")
HALF = ("*.part", "*.part.*", "*.tmp", "*.progress", "*.new[0-9]*")
OLD = 6 * 3600
OLD_CHUNKS = 24 * 3600
LOG_MAX = 1_000_000
LOGS = ("review/server.log", "review/data/permission-log.jsonl", "review/data/ai-usage.jsonl", "review/permission-log.jsonl")


def _age(path):
    try:
        return time.time() - os.lstat(path).st_mtime
    except OSError:
        return 0


def _free_lock():
    """The job lock, or None while a render is running (then nothing is touched)."""
    os.makedirs(JOBS, exist_ok=True)
    f = open(os.path.join(JOBS, "lock"), "a")
    try:
        fcntl.flock(f, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except OSError:
        f.close()
        return None
    return f


def _inside(path, folder):
    path, folder = os.path.realpath(path), os.path.realpath(folder)
    return path == folder or path.startswith(folder + os.sep)


def cap(path, keep=LOG_MAX // 2):
    """A log over LOG_MAX keeps its newest half (cut at a line start)."""
    try:
        if os.path.getsize(path) <= LOG_MAX:
            return 0
        with open(path, "rb") as f:
            f.seek(-keep, os.SEEK_END)
            data = f.read()
            tail = data.partition(b"\n")[2] or data
        with open(path, "wb") as f:
            f.write(tail)
        return 1
    except OSError:
        return 0


def sweep(dry=False):
    """Returns a list of short lines saying what was (or would be) removed."""
    held = _free_lock()
    if held is None:
        return ["a render is running: nothing touched"]
    out = []

    def gone(path, why):
        out.append("%s  %s" % (why, path))
        if dry:
            return
        with contextlib.suppress(OSError):
            shutil.rmtree(path) if os.path.isdir(path) and not os.path.islink(path) else os.remove(path)

    try:
        roots = [os.path.join(KIT, d) for d in ("work", os.path.join("review", "data"), "logs", "jobs")]
        for root in roots:
            for dirpath, dirs, files in os.walk(root):
                for pat in HALF:
                    for p in glob.glob(os.path.join(dirpath, pat)):
                        if _inside(p, KIT) and os.path.isfile(p) and _age(p) > OLD:
                            gone(p, "half-written")
        tmp = os.path.join(JOBS, "tmp")
        if os.path.isdir(tmp):
            gone(tmp, "job scratch")
        for base in {tempfile.gettempdir(), os.path.join(KIT, "work")}:
            for p in glob.glob(os.path.join(base, "tmp*")) + glob.glob(os.path.join(base, "engsound_*")) + glob.glob(os.path.join(base, "fxtest-*")) + glob.glob(os.path.join(base, "*", "fxtest-*")):
                if os.path.isdir(p) and not os.path.islink(p) and os.stat(p).st_uid == os.getuid() and _age(p) > OLD:
                    gone(p, "scratch folder")
        current = os.path.join(JOBS, "current.json")
        could_resume = os.path.exists(current) and _age(current) < 3 * 86400
        if not could_resume:
            for p in glob.glob(os.path.join(KIT, "work", "*", "chunks")):
                if os.path.isdir(p) and _age(p) > OLD_CHUNKS:
                    gone(p, "chunks of a failed render")
        for rel in LOGS:
            p = os.path.join(KIT, rel)
            if os.path.exists(p) and os.path.getsize(p) > LOG_MAX:
                out.append("log cut  " + p)
                if not dry:
                    cap(p)
        for p in glob.glob(os.path.join(KIT, "logs", "*.log")):
            if os.path.getsize(p) > LOG_MAX:
                out.append("log cut  " + p)
                if not dry:
                    cap(p)
    finally:
        held.close()
    return out


if __name__ == "__main__":
    lines = sweep(dry="--list" in sys.argv)
    print("\n".join(lines) if lines else "nothing to tidy")
