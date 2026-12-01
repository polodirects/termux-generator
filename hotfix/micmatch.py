"""Finds, for each video clip, the mic recording that sounds like the same moment (sound only, no talking needed).
A clip with no confident match keeps its own phone audio and is marked "time" so the app can warn.
Results go to HOME/mic-match.json. Runs in a background thread; the panel polls status().

Uses sync.py's offset finder (the camera's audio only sets the offset, the mic is used after that)."""
import json
import os
import sys
import threading
import time

import config

WINDOW = 6 * 3600          # only mics recorded within six hours of the clip are tried
NEAREST = 8               # at most this many mics per clip, the closest in time (keeps the phone from stalling)
AGREE = 0.04               # the two slices must agree within this many seconds (about one frame)
MIN_RATIO = 0.25           # sync.py's correlation strength; tuned on real clips later (UNTESTED)
OUT = os.path.join(config.HOME, "mic-match.json")
LOCK = threading.Lock()
STATE = {"running": False, "done": 0, "total": 0, "finished_at": None}

sys.path.insert(0, config.KIT)


def _sync():
    import sync
    return sync


def match_one(video, mics):
    """video, mics: dicts with path, date (seconds), length. Returns (mic path, offset, ratio) or None."""
    sync = _sync()
    best = None
    near = sorted(mics, key=lambda m: abs((m.get("date") or 0) - (video.get("date") or 0)))
    near = [m for m in near if abs((m.get("date") or 0) - (video.get("date") or 0)) <= WINDOW][:NEAREST]
    for m in near:
        try:
            found, _ = sync.find_offset(video["path"], m["path"])
        except SystemExit:
            continue
        except Exception:
            continue
        (s1, o1, r1), (s2, o2, r2) = found[0], found[-1]
        if abs(o1 - o2) > AGREE or min(r1, r2) < MIN_RATIO:
            continue
        score = min(r1, r2)
        if best is None or score > best[2]:
            best = (m["path"], round((o1 + o2) / 2, 3), round(score, 3))
    return best


def _write(results):
    tmp = OUT + ".part"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(results, f, indent=1)
    os.replace(tmp, OUT)


def load():
    try:
        with open(OUT, encoding="utf-8") as f:
            return json.load(f)
    except (OSError, ValueError):
        return {}


def _run(videos, mics):
    results = load()
    for v in videos:
        t0 = time.time()
        try:
            hit = match_one(v, mics)
        except Exception as e:                  # one bad clip never stops the rest; the panel still moves on
            hit = None
            with LOCK:
                STATE["last_error"] = str(e)[:160]
        if hit:
            results[v["path"]] = {"mic": hit[0], "offset": hit[1], "ratio": hit[2], "how": "sound"}
        else:
            results[v["path"]] = {"mic": None, "how": "time"}
        with LOCK:
            STATE["done"] += 1
            STATE["last_seconds"] = round(time.time() - t0, 1)
        _write(results)
    with LOCK:
        STATE["running"] = False
        STATE["finished_at"] = time.time()


def start(videos, mics):
    with LOCK:
        if STATE["running"]:
            return False
        STATE.update(running=True, done=0, total=len(videos), finished_at=None)
    threading.Thread(target=_run, args=(videos, mics), daemon=True).start()
    return True


def status():
    with LOCK:
        return dict(STATE, results=load())
