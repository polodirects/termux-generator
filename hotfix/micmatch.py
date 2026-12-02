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
ROUGH_MIN = 1.1            # the rough pass must stand this far above the next best guess to be checked closely (GUESS)
STRONG = 8.0               # a match this strong ends the search for that clip: no more mics are tried for it
MIN_MIC_SECONDS = 10.0     # shorter files are sound effects, not a recording of the shoot
MIN_CLIP_SECONDS = 2.0     # a clip with less sound than this cannot be matched by sound
AGREE = 0.04               # the two slices of a clip must agree within this many seconds (about one frame)
MIN_RATIO_TWO = 1.5        # peak vs next peak, when two slices agree (GUESS)
MIN_RATIO_ONE = 3.0        # short clips get one slice: stronger peak needed (GUESS)
ANCHOR_SLICE = 2.0         # a weaker sound match still counts as an "anchor" for the clock fit when two clips agree on the clock
CLOCK_TOL = 3.0            # seconds: anchors agree on the clock when their offsets differ by less than this (GUESS)
WINDOW = 8.0               # seconds either side of the clock's guess that the second pass looks in
WIN_MIN = 1.6              # in that small window a peak this far above the next one is believed (GUESS)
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
    Returns ((offset seconds, score) or None, info); info = the best guess even when it was rejected."""
    SR = sync.SR
    vdur, mdur = len(v) / SR, len(m) / SR
    lag, rratio = sync.correlate(vshape, mshape, min(sync.MIN_OVERLAP, vdur) * RATE)
    info = {"rough": round(float(rratio), 2), "slice": 0.0, "offset": None, "agree": None}
    if rratio < ROUGH_MIN:
        return None, info
    rough = lag / RATE
    first, last = max(0.0, -rough), min(vdur, mdur - rough)
    span = last - first
    if span < min(MIN_CLIP_SECONDS, vdur * 0.8):
        return None, info
    if span < 12.0:                              # short: one slice over all of the overlap
        o, r = sync.slice_offset(v, m, first, rough, span)
        info.update(slice=round(float(r), 2), offset=float(o))
        return ((o, r) if r >= MIN_RATIO_ONE else None), info
    length = min(sync.SLICE, span / 2) if span < 2 * sync.SLICE else sync.SLICE
    (o1, r1) = sync.slice_offset(v, m, first, rough, length)
    (o2, r2) = sync.slice_offset(v, m, max(first, last - length), rough, length)
    info.update(slice=round(float(min(r1, r2)), 2), offset=float((o1 + o2) / 2), agree=abs(o1 - o2))
    if abs(o1 - o2) > AGREE or min(r1, r2) < MIN_RATIO_TWO:
        return None, info
    return ((o1 + o2) / 2, min(r1, r2)), info


def clock_fit(anchors):
    """anchors: [(video date, video seconds, offset)]. The files' dates tell when each clip was shot; if a few sound matches
    agree on how the mic's clock relates to them, that relation places every other clip. Returns (k, delta, members) or None.
    k = -1 when a file's date is its END time (clip start = date - length), 0 when it is its start."""
    best = None
    for k in (-1, 0):
        r = [(o - (d + k * dur), i) for i, (d, dur, o) in enumerate(anchors)]
        for r0, _ in r:
            mem = [i for rv, i in r if abs(rv - r0) <= CLOCK_TOL]
            vals = sorted(rv for rv, i in r if i in mem)
            spread = vals[-1] - vals[0] if vals else 0
            cand = (len(mem), -spread, k, vals[len(vals) // 2], mem)
            if best is None or cand[:2] > best[:2]:
                best = cand
    if best is None or best[0] < 2:
        return None
    return best[2], best[3], best[4]


def window_match(sync, np, v, m, pred):
    """Look for the clip only within WINDOW seconds of where the clock says it is. Returns (offset, ratio) or None."""
    SR = sync.SR
    vdur, mdur = len(v) / SR, len(m) / SR
    start = max(0.0, pred - WINDOW)
    end = min(mdur, pred + vdur + WINDOW)
    if end - start < vdur * 0.8 or pred > mdur or pred + vdur < 0:
        return None
    a = np.diff(v.astype(np.float64), prepend=float(v[0]))
    seg = m[int(start * SR):int(end * SR)].astype(np.float64)
    b = np.diff(seg, prepend=seg[:1])
    lag, ratio = sync.correlate(a, b, min(len(a), len(b)))
    if ratio < WIN_MIN:
        return None
    return start + lag / SR, ratio


def clip_time(path, fallback):
    """When the clip was recorded (seconds): the file's own creation_time tag, else the file date."""
    import datetime
    import subprocess
    try:
        out = subprocess.run(["ffprobe", "-v", "error", "-show_entries", "format_tags=creation_time", "-of", "csv=p=0", path],
                             capture_output=True, text=True, timeout=30).stdout.strip()
        if out:
            return datetime.datetime.fromisoformat(out.replace("Z", "+00:00")).timestamp()
    except Exception:
        pass
    return float(fallback or 0)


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
    dates = {v["path"]: clip_time(v["path"], v.get("date")) for v in videos}
    n_anchor = n_window = n_clock = 0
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
            cands = {}
            for p in todo:
                if cancelled and cancelled():
                    break
                try:
                    hit, info = compare(sync, np, clips[p], shapes[p], mx, ms)
                    if info["rough"] > closest.get(p, {"rough": -1})["rough"]:
                        closest[p] = info
                    if info["offset"] is not None and info["slice"] >= ANCHOR_SLICE:
                        cands[p] = info
                except Exception as e:           # one bad pair never stops the rest
                    hit = None
                    with LOCK:
                        STATE["last_error"] = str(e)[:160]
                if hit and (p not in best or hit[1] > best[p][2]):
                    best[p] = (m["path"], round(hit[0], 3), round(hit[1], 3))
                    results[p] = {"mic": m["path"], "offset": round(hit[0], 3), "ratio": round(hit[1], 3), "how": "sound"}
            # second pass: the clock. Sound matches that agree on the clock place the clips that had too little sound.
            try:
                good = {p: (dates[p], len(clips[p]) / sync.SR, i["offset"]) for p, i in cands.items() if dates.get(p)}
                fit = clock_fit(list(good.values())) if len(good) >= 2 else None
                if fit:
                    kk, delta, members = fit
                    n_anchor = max(n_anchor, len(members))
                    for p in clips:
                        if cancelled and cancelled():
                            break
                        if p in best or not dates.get(p):
                            continue
                        pred = dates[p] + kk * len(clips[p]) / sync.SR + delta
                        hit = window_match(sync, np, clips[p], mx, pred)
                        if hit and (p not in best or hit[1] > best[p][2]):
                            best[p] = (m["path"], round(hit[0], 3), round(hit[1], 3))
                            results[p] = {"mic": m["path"], "offset": round(hit[0], 3), "ratio": round(hit[1], 3), "how": "clock+sound"}
                            n_window += 1
                        elif not hit and p not in best and pred >= -1.0 and pred + len(clips[p]) / sync.SR <= len(mx) / sync.SR + 1.0:
                            # no voice to confirm it (basket, scenery): trust the clock the sound matches agreed on
                            best[p] = (m["path"], round(max(0.0, pred), 3), 0.0)
                            results[p] = {"mic": m["path"], "offset": round(max(0.0, pred), 3), "ratio": 0.0, "how": "clock"}
                            n_clock += 1
            except Exception as e:
                with LOCK:
                    STATE["last_error"] = str(e)[:160]
        del mx
        _write(results)
        with LOCK:
            STATE["done"] = k + 1
        if progress:
            progress(k + 1, len(mics))
    results["_diag"] = {"clips": len(videos), "with_sound": len(clips), "mics": len(mics),
                       "matched": sum(1 for p in paths if (results.get(p) or {}).get("mic")),
                       "best_rough": max([c["rough"] for c in closest.values()] or [0]),
                       "best_slice": max([c["slice"] for c in closest.values()] or [0]),
                       "anchors": n_anchor, "by_clock": n_window, "sound": sum(1 for p in paths if (results.get(p) or {}).get("how") == "sound" and (results.get(p) or {}).get("mic")),
                       "time": n_window + n_clock}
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
