"""Finds, for each video clip, the mic recording that sounds like the same moment (sound only, no talking needed, dates
do not matter). Each mic file is decoded ONCE and compared with every clip; a clip with no confident match keeps its own
phone audio. Results go to HOME/mic-match2.json. run() is called by the join (timeline.py) and by the panel's old
background route; status() is what the panel polls.

Uses sync.py's loudness shape and slice correlation. The thresholds below are guesses (UNTESTED on real clips)."""
import json
import os
import sys
import threading
import time

import config

MAX_MICS = 12              # the mics closest in time to the clips (when none were picked); a phone has no time for hundreds
RATE = 20                  # loudness-shape values per second for the rough pass (sync.py uses 100; 20 is 5x cheaper)
ROUGH_MIN = 1.25           # the rough pass must stand this far above the next best guess to be checked closely (GUESS)
STRONG = 8.0               # a match this strong ends the search for that clip: no more mics are tried for it
MIN_MIC_SECONDS = 10.0     # shorter files are sound effects, not a recording of the shoot
MIN_CLIP_SECONDS = 2.0     # a clip with less sound than this cannot be matched by sound
AGREE = 0.04               # the two slices of a clip must agree within this many seconds (about one frame)
MIN_RATIO_TWO = 1.5        # peak vs next peak, when two slices agree (GUESS)
MIN_RATIO_ONE = 3.0        # short clips get one slice: stronger peak needed (GUESS)
OUT = os.path.join(config.HOME, "mic-match2.json")
LOCK = threading.Lock()
STATE = {"running": False, "done": 0, "total": 0, "finished_at": None, "note": None, "last_error": None}

sys.path.insert(0, config.KIT)


def _sync():
    import sync
    return sync


def _quiet_load(sync, path):
    try:
        return sync.load(path)
    except (SystemExit, Exception):             # no usable sound in this file: skip it, never stop
        return None


def _shape(sync, np, x):
    hop = sync.SR // RATE
    e = np.log(np.abs(x[:len(x) // hop * hop]).reshape(-1, hop).mean(1) + 1e-4)
    return e - e.mean()


def compare(sync, np, v, vshape, m, mshape):
    """v, m: normalised 8 kHz samples; vshape, mshape: their loudness shapes.
    Returns ((offset seconds, score) or None, info) where info = how close a rejected guess was (for tuning)."""
    SR = sync.SR
    vdur, mdur = len(v) / SR, len(m) / SR
    lag, rratio = sync.correlate(vshape, mshape, min(sync.MIN_OVERLAP, vdur) * RATE)
    info = {"rough": round(float(rratio), 2), "slice": 0.0}
    if rratio < ROUGH_MIN:
        return None, info
    rough = lag / RATE
    first, last = max(0.0, -rough), min(vdur, mdur - rough)
    span = last - first
    if span < min(MIN_CLIP_SECONDS, vdur * 0.8):
        return None, info
    if span < 12.0:                              # short: one slice over all of the overlap
        o, r = sync.slice_offset(v, m, first, rough, span)
        info["slice"] = round(float(r), 2)
        return ((o, r) if r >= MIN_RATIO_ONE else None), info
    length = min(sync.SLICE, span / 2) if span < 2 * sync.SLICE else sync.SLICE
    (o1, r1) = sync.slice_offset(v, m, first, rough, length)
    (o2, r2) = sync.slice_offset(v, m, max(first, last - length), rough, length)
    info["slice"] = round(float(min(r1, r2)), 2)
    if abs(o1 - o2) > AGREE or min(r1, r2) < MIN_RATIO_TWO:
        return None, info
    return ((o1 + o2) / 2, min(r1, r2)), info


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


def run(videos, mics, progress=None, cancelled=None, picked=False):
    """videos [{path,date}], mics [{path,date,length}]; picked=True: the user chose these mics, try them all. Returns {video path: {mic, offset, ratio, how}}."""
    import numpy as np
    sync = _sync()
    results = load()
    paths = [v["path"] for v in videos]
    for p in paths:
        results[p] = {"mic": None, "how": "time"}
    mid = sorted(v.get("date") or 0 for v in videos)[len(videos) // 2] if videos else 0
    mics = [m for m in mics if not m.get("length") or m["length"] >= MIN_MIC_SECONDS]
    mics = sorted(mics, key=lambda m: abs((m.get("date") or 0) - mid))
    if not picked:
        mics = mics[:MAX_MICS]
    with LOCK:
        STATE.update(total=len(mics), done=0, note=None if mics else "no mics")
    clips, shapes = {}, {}
    for v in videos:
        x = _quiet_load(sync, v["path"])
        if x is not None and len(x) / sync.SR >= MIN_CLIP_SECONDS:
            clips[v["path"]] = x
            shapes[v["path"]] = _shape(sync, np, x)
    best, closest = {}, {}
    for k, m in enumerate(mics):
        if cancelled and cancelled():
            break
        todo = [p for p in clips if best.get(p, (0, 0, 0))[2] < STRONG]
        if not todo:                              # every clip has a strong match: the other mics are not needed
            if progress:
                progress(len(mics), len(mics))
            break
        mx = _quiet_load(sync, m["path"])
        if mx is not None and len(mx) / sync.SR >= MIN_MIC_SECONDS:
            ms = _shape(sync, np, mx)
            for p in todo:
                if cancelled and cancelled():
                    break
                try:
                    hit, info = compare(sync, np, clips[p], shapes[p], mx, ms)
                    if info["rough"] > closest.get(p, {"rough": -1})["rough"]:
                        closest[p] = info
                except Exception as e:           # one bad pair never stops the rest
                    hit = None
                    with LOCK:
                        STATE["last_error"] = str(e)[:160]
                if hit and (p not in best or hit[1] > best[p][2]):
                    best[p] = (m["path"], round(hit[0], 3), round(hit[1], 3))
                    results[p] = {"mic": m["path"], "offset": round(hit[0], 3), "ratio": round(hit[1], 3), "how": "sound"}
        del mx
        _write(results)
        with LOCK:
            STATE["done"] = k + 1
        if progress:
            progress(k + 1, len(mics))
    results["_diag"] = {"clips": len(videos), "with_sound": len(clips), "mics": len(mics),
                       "matched": sum(1 for p in paths if (results.get(p) or {}).get("mic")),
                       "best_rough": max([c["rough"] for c in closest.values()] or [0]),
                       "best_slice": max([c["slice"] for c in closest.values()] or [0])}
    _write(results)
    return results


def _bg(videos, mics):
    try:
        run(videos, mics)
    except Exception as e:
        with LOCK:
            STATE["last_error"] = str(e)[:160]
    finally:
        with LOCK:
            STATE.update(running=False, finished_at=time.time())


def start(videos, mics):
    with LOCK:
        if STATE["running"]:
            return False
        STATE.update(running=True, done=0, total=0, finished_at=None, last_error=None)
    threading.Thread(target=_bg, args=(videos, mics), daemon=True).start()
    return True


def status():
    with LOCK:
        return dict(STATE, results=load())
