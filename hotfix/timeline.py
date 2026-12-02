"""Joins picked clips into one video, in the order given (shot order). No reframing: each clip is fitted
inside a 720x1280 frame, with a blurred copy of itself behind it ("blur") or black bars ("black").
Before joining, the job can find each clip's mic by sound (micmatch.py). Each clip's sound comes from its matched mic
or else its own phone audio. A clip that will not take its mic falls back to its own sound; a clip that will not
encode at all is skipped and noted, so one bad file never ruins the join. Cancel stops it between clips.
Sandbox-tested; not run on the phone yet (UNTESTED there)."""
import json
import os
import subprocess
import threading
import time

W, H, FPS = 720, 1280, 30            # the joined timeline is a working copy: 720x1280 joins 2x faster than 1080x1920


class Cancelled(Exception):
    pass


def probe(path):
    out = subprocess.run(["ffprobe", "-v", "error", "-show_entries", "stream=codec_type:format=duration",
                          "-of", "json", path], capture_output=True, text=True, check=True).stdout
    d = json.loads(out)
    has_audio = any(s.get("codec_type") == "audio" for s in d.get("streams", []))
    return float(d["format"]["duration"]), has_audio


def _fit(bg):
    if bg == "black":
        return ("[0:v]scale={w}:{h}:force_original_aspect_ratio=decrease,setsar=1,"
                "pad={w}:{h}:(ow-iw)/2:(oh-ih)/2:black,fps={f},format=yuv420p[v]").format(w=W, h=H, f=FPS)
    # the blurred copy is made tiny and scaled up: looks the same, costs a fraction on a phone
    return ("[0:v]split[a][b];"
            "[a]scale=72:128:force_original_aspect_ratio=increase,crop=72:128,boxblur=3:2,scale={w}:{h},setsar=1[bg];"
            "[b]scale={w}:{h}:force_original_aspect_ratio=decrease,setsar=1[fg];"
            "[bg][fg]overlay=(W-w)/2:(H-h)/2,fps={f},format=yuv420p[v]").format(w=W, h=H, f=FPS)


def _segment(c, dur, own_audio, seg, work, i, bg, use_mic):
    cmd = ["ffmpeg", "-v", "error", "-y", "-i", c["path"]]
    how = "own"
    if use_mic:
        from sync import align
        wav = align(c["mic"], float(c["offset"]), dur, os.path.join(work, "mic%03d.wav" % i), channels=2)
        cmd += ["-i", wav, "-map", "1:a:0"]
        how = "mic"
    elif own_audio:
        cmd += ["-map", "0:a:0"]
    else:
        cmd += ["-f", "lavfi", "-i", "anullsrc=r=48000:cl=stereo", "-map", "1:a:0", "-shortest"]
        how = "none"
    cmd += ["-filter_complex", _fit(bg), "-map", "[v]", "-t", "%.3f" % dur,
            "-c:v", "libx264", "-preset", "ultrafast", "-crf", "22",
            "-c:a", "aac", "-ar", "48000", "-ac", "2", seg]
    subprocess.run(cmd, check=True, capture_output=True)
    return how


def render(work, clips, out, bg="blur", progress=None):
    """clips: [{"path", "mic", "offset"}] in shot order. Returns (out, total seconds, notes)."""
    os.makedirs(work, exist_ok=True)
    parts, notes, total = [], [], 0.0
    for i, c in enumerate(clips):
        seg = os.path.join(work, "seg%03d.mp4" % i)
        try:
            dur, own_audio = probe(c["path"])
            want_mic = bool(c.get("mic") and c.get("offset") is not None and os.path.isfile(c["mic"]))
            try:
                how = _segment(c, dur, own_audio, seg, work, i, bg, want_mic)
            except Exception:
                if not want_mic:
                    raise
                how = _segment(c, dur, own_audio, seg, work, i, bg, False)      # the mic would not fit: own sound
                notes.append("clip %d: mic failed, phone sound" % (i + 1))
            if how == "own":
                notes.append("clip %d: phone sound" % (i + 1))
            elif how == "none":
                notes.append("clip %d: no sound" % (i + 1))
            total += dur
            parts.append(seg)
        except Exception:
            notes.append("clip %d: skipped, it would not open" % (i + 1))
        if progress:
            progress(i + 1)
    if not parts:
        raise RuntimeError("none of the clips would open")
    listing = os.path.join(work, "list.txt")
    with open(listing, "w", encoding="utf-8") as f:
        for p in parts:
            f.write("file '%s'\n" % os.path.abspath(p))
    subprocess.run(["ffmpeg", "-v", "error", "-y", "-f", "concat", "-safe", "0", "-i", listing,
                    "-c", "copy", out], check=True, capture_output=True)
    return out, total, notes


_LOCK = threading.Lock()
STATE = {"running": False, "error": None, "out": None, "total": 0.0, "notes": [], "at": None,
         "done": 0, "count": 0, "phase": None, "started": None, "join_started": None, "cancel": False,
         "mics": 0, "matched": 0, "diag": None}


def cancelled():
    return STATE["cancel"]


def cancel():
    with _LOCK:
        if STATE["running"]:
            STATE["cancel"] = True
        return STATE["running"]


def start(paths, bg, out_dir, work_dir, matcher=None):
    """matcher(paths, progress(done, total)) -> {path: {"mic", "offset"}} runs first when given (finds the mics)."""
    with _LOCK:
        if STATE["running"]:
            return False
        STATE.update(running=True, error=None, out=None, total=0.0, notes=[], at=None, done=0, count=len(paths),
                     phase="match" if matcher else "join", started=time.time(), join_started=None, cancel=False,
                     mics=0, matched=0, diag=None)
    threading.Thread(target=_job, args=(paths, bg, out_dir, work_dir, matcher), daemon=True).start()
    return True


def _job(paths, bg, out_dir, work_dir, matcher):
    try:
        os.makedirs(out_dir, exist_ok=True)
        known = {}
        if matcher:
            def _m(done, total):
                with _LOCK:
                    STATE.update(done=done, count=total)
                if STATE["cancel"]:
                    raise Cancelled()
            try:
                known = matcher(paths, _m) or {}
            except Cancelled:
                raise
            except Exception:                        # matching broke: join with the phone sound, never stop
                known = {}
            if STATE["cancel"]:
                raise Cancelled()
        with _LOCK:
            STATE.update(phase="join", done=0, count=len(paths), join_started=time.time(), diag=known.get("_diag"),
                         matched=sum(1 for p in paths if (known.get(p) or {}).get("mic")))
        clips = [{"path": p, "mic": (known.get(p) or {}).get("mic"), "offset": (known.get(p) or {}).get("offset")} for p in paths]
        out = os.path.join(out_dir, "Timeline %s.mp4" % time.strftime("%Y-%m-%d %H%M%S"))

        def _tick(n):
            with _LOCK:
                STATE["done"] = n
            if STATE["cancel"]:
                raise Cancelled()
        _, total, notes = render(work_dir, clips, out, bg=bg, progress=_tick)
        with _LOCK:
            STATE.update(out=out, total=round(total, 1), notes=notes)
    except Cancelled:
        with _LOCK:
            STATE["error"] = "stopped"
    except Exception as e:                           # the panel shows a plain line, the log keeps the rest
        with _LOCK:
            STATE["error"] = (str(e) or e.__class__.__name__)[:200]
    finally:
        with _LOCK:
            STATE.update(running=False, at=time.time(), cancel=False)


def status():
    with _LOCK:
        s = dict(STATE)
    now = time.time()
    end = now if s["running"] else (s["at"] or now)
    s["elapsed"] = round(end - s["started"], 1) if s["started"] else 0
    s["join_elapsed"] = round(end - s["join_started"], 1) if s["join_started"] else 0
    return s
