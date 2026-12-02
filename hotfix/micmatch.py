"""Finds, for each video clip, the mic recording that sounds like the same moment. Pass 1: sound alone, no dates. Pass 2: the
files' own times narrow the search to a small window, and the matches fix where the mic's clock sits (pauses in the
recording show up as jumps), which places clips that have no voice. Each mic file is decoded ONCE and compared with every
clip; a clip with no confident match keeps its own phone audio. Results go to HOME/mic-match2.json. run() is called by the join (timeline.py) and by the panel's old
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
CLOCK_TOL = 3.0            # seconds: two sound matches sit on the same stretch of the mic when their clock gap differs by less than this
PRIOR_WIN = 60.0           # seconds either side of where the files' times say a clip is that the sound search looks (phone clocks differ a little)
NEAR_WIN = 6.0             # the same, once a sound match has fixed the mic's clock
WIN_MIN = 1.6              # in a small window a peak this far above the next one is believed (GUESS)
NEAR_ANCHOR = 90.0         # a clip with no voice is placed by time only within this many seconds of a sound match on the same stretch
DECIMATE = 4               # the window searches use 2 kHz audio (voice lives below 1 kHz): 4x cheaper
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


def fast_window(sync, np, v, m, pred, win):
    """Where in mic m (around second pred) does clip v sit? Searches only pred-win .. pred+win, on 2 kHz audio.
    Returns (offset seconds, ratio) when one peak stands out, else None."""
    SR, D = sync.SR, DECIMATE
    vdur, mdur = len(v) / SR, len(m) / SR
    start = max(0.0, pred - win)
    end = min(mdur, pred + vdur + win)
    if end - start < vdur * 0.8 or pred > mdur or pred + vdur < 0:
        return None
    def low(x):
        n = len(x) // D * D
        return x[:n].astype(np.float64).reshape(-1, D).mean(1)
    a = low(v)
    seg = low(m[int(start * SR):int(end * SR)])
    a, b = np.diff(a, prepend=a[:1]), np.diff(seg, prepend=seg[:1])
    if len(b) < len(a):
        return None
    lag, ratio = sync.correlate(a, b, len(a))
    if ratio < WIN_MIN:
        return None
    return start + lag / (SR / D), float(ratio)


def mic_start_guesses(path, date, length):
    """Possible times (seconds) the mic file started: its own creation tag, or its file date taken as the end (or start)."""
    out = []
    t = clip_time(path, 0)
    if t:
        out.append(t)
    if date and length:
        out.append(float(date) - float(length))
    if date:
        out.append(float(date))
    uniq = []
    for g in out:
        if all(abs(g - u) > 5 for u in uniq):
            uniq.append(g)
    return uniq


def pause_free(path, date, length):
    """True when the file's recording time (creation tag to file date) equals its audio length: nothing was paused."""
    tag = clip_time(path, 0)
    return bool(tag and date and length and abs((float(date) - tag) - float(length)) <= 4.0)


def place_by_clock(sync, np, mx, mpath, clips, vt, best, results, no_pauses=False, meta_start=None):
    """The sound matches on this mic say where its clock sits (clip time - offset). A pause in the recording shows as a
    jump in that gap (a file that was never paused has none). Clips with no voice get the offset of the stretch they fall in: by a small sound search when there
    is something to hear, by time alone when the same stretch lies on both sides (or very near). Returns (n placed
    with sound, n by time only, number of pauses seen, the clips that lie inside this mic's recording time)."""
    mdur = len(mx) / sync.SR
    anchors = sorted((vt[p], best[p][1], p) for p in best if best[p][0] == mpath and best[p][2] > 0 and p in vt)
    if not anchors and meta_start is None:
        return 0, 0, 0, set()
    segs, seg_of = [], {}
    if not anchors:                                # no voice to fix the clock, but the file was never paused and its own
        segs.append([meta_start, meta_start, meta_start])      # start time is known: use it (the sound search still refines)
        no_pauses = True                         # stretches: [start time, end time, delta]
    for t, off, p in anchors:
        delta = t - off
        if segs and abs(delta - segs[-1][2]) <= CLOCK_TOL:
            segs[-1][1] = t
        else:
            segs.append([t, t, delta])
        seg_of[p] = len(segs) - 1
    if no_pauses and len(segs) == 1:
        segs[0][0], segs[0][1] = -1e18, 1e18          # one clock for the whole file: every clip is "inside" a stretch
    first, last = min(s[2] for s in segs), segs[-1][2]
    inside = {p for p in clips if p in vt and first - 1.0 <= vt[p] <= last + mdur + 1.0}
    n_sound = n_time = 0
    for p, x in clips.items():
        if p in best or p not in vt:
            continue
        t, vdur = vt[p], len(x) / sync.SR
        before = [s for s in range(len(segs)) if segs[s][0] <= t]
        prev = max(before) if before else None
        nxt = min(s for s in range(len(segs)) if segs[s][1] >= t) if any(segs[s][1] >= t for s in range(len(segs))) else None
        cands = []
        if prev is not None and nxt is not None and prev == nxt:
            cands = [(segs[prev][2], True)]                # the same stretch on both sides: no pause in between
        else:
            for s in (prev, nxt):
                if s is not None:
                    gap = max(0.0, segs[s][0] - t, t - segs[s][1])
                    cands.append((segs[s][2], gap <= NEAR_ANCHOR))
        tried = []
        for delta, sure in cands:
            pred = t - delta
            if pred < -1.0 or pred + vdur > mdur + 1.0:
                continue
            tried.append((delta, sure, pred))
            hit = fast_window(sync, np, clips[p], mx, pred, NEAR_WIN)
            if hit:
                best[p] = (mpath, round(hit[0], 3), 0.0)
                results[p] = {"mic": mpath, "offset": round(hit[0], 3), "ratio": round(hit[1], 3), "how": "clock+sound"}
                n_sound += 1
                break
        else:
            sure = [c for c in tried if c[1]]
            if len(sure) == 1 and len(tried) == 1:         # one possible clock and it is trusted: place by time
                pred = max(0.0, sure[0][2])
                best[p] = (mpath, round(pred, 3), 0.0)
                results[p] = {"mic": mpath, "offset": round(pred, 3), "ratio": 0.0, "how": "clock"}
                n_time += 1
    return n_sound, n_time, max(0, len(segs) - 1), inside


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
    vt = {v["path"]: clip_time(v["path"], v.get("date")) for v in videos}
    n_window = n_clock = n_pauses = 0
    in_range = set()
    mic_info = []
    for k, m in enumerate(mics):
        if cancelled and cancelled():
            break
        t_mic = time.time()
        todo = [p for p in clips if best.get(p, (0, 0, 0))[2] < STRONG]
        if not todo:                              # every clip has a strong match: the other mics are not needed
            if progress:
                progress(len(mics), len(mics))
            break
        mx = _quiet_load(sync, m["path"])
        mi = {"path": m["path"], "name": os.path.splitext(os.path.basename(m["path"]))[0][:18], "len": 0, "read": mx is not None,
              "tried": 0, "inside": 0, "paused": 0}
        mic_info.append(mi)
        if mx is not None:
            mi["len"] = round(len(mx) / sync.SR)
        if mx is not None and len(mx) / sync.SR >= MIN_MIC_SECONDS:
            ms = _shape(sync, np, mx)
            for p in todo:
                if cancelled and cancelled():
                    break
                mi["tried"] += 1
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
            # second pass: the files' times. Search each clip only near where its recording time says it is in this mic;
            # the matches fix the mic's clock, which then places the clips that have no voice to match.
            try:
                guesses = mic_start_guesses(m["path"], m.get("date"), m.get("length") or len(mx) / sync.SR)
                tried_g = []
                for g in guesses:
                    found = 0
                    for p in clips:
                        if cancelled and cancelled():
                            break
                        if p in best and best[p][2] > 0 or not vt.get(p):
                            continue
                        pred = vt[p] - g
                        if pred < -PRIOR_WIN or pred > len(mx) / sync.SR + PRIOR_WIN:
                            continue
                        hit = fast_window(sync, np, clips[p], mx, pred, PRIOR_WIN)
                        if hit and (p not in best or best[p][2] == 0):
                            best[p] = (m["path"], round(hit[0], 3), round(hit[1], 3))
                            results[p] = {"mic": m["path"], "offset": round(hit[0], 3), "ratio": round(hit[1], 3), "how": "time+sound"}
                            found += 1
                    tried_g.append(found)
                    if found >= 3:
                        break
                meta_g = clip_time(m["path"], 0) or None
                ns, nt, pauses, inside = place_by_clock(sync, np, mx, m["path"], clips, vt, best, results,
                                                        pause_free(m["path"], m.get("date"), len(mx) / sync.SR),
                                                        meta_g if pause_free(m["path"], m.get("date"), len(mx) / sync.SR) else None)
                in_range |= inside
                mi["inside"], mi["paused"] = len(inside), pauses
                n_window += ns
                n_clock += nt
                n_pauses += pauses
            except Exception as e:
                with LOCK:
                    STATE["last_error"] = str(e)[:160]
        del mx
        _write(results)
        with LOCK:
            STATE["done"] = k + 1
        if progress:
            progress(k + 1, len(mics))
    for mi in mic_info:
        mine = [(results.get(p) or {}) for p in paths]
        mi["sound"] = sum(1 for r in mine if r.get("mic") == mi["path"] and r.get("how") != "clock")
        mi["time"] = sum(1 for r in mine if r.get("mic") == mi["path"] and r.get("how") == "clock")
        del mi["path"]
    results["_diag"] = {"clips": len(videos), "with_sound": len(clips), "mics": len(mics),
                       "matched": sum(1 for p in paths if (results.get(p) or {}).get("mic")),
                       "best_rough": max([c["rough"] for c in closest.values()] or [0]),
                       "best_slice": max([c["slice"] for c in closest.values()] or [0]),
                       "pauses": n_pauses, "in_range": len(in_range) if in_range else None, "outside": (len(clips) - len(in_range)) if in_range else None, "note": ("the mic was paused about %d times" % n_pauses) if n_pauses else None,
                       "sound": sum(1 for p in paths if (results.get(p) or {}).get("mic") and (results.get(p) or {}).get("how") != "clock"),
                       "time": n_clock, "mics_info": mic_info}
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
