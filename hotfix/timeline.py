"""Joins picked clips into one video, in the order given (shot order). No reframing: each clip is fitted
inside a 1080x1920 frame, with a blurred copy of itself behind it ("blur") or black bars ("black").
Each clip's sound comes from its matched mic (synced by sync.py's offset) or else its own phone audio.
Writes intermediate files into a work folder. Not run on the phone yet (UNTESTED there)."""
import json
import os
import subprocess

W, H, FPS = 1080, 1920, 30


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
    return ("[0:v]split[a][b];"
            "[a]scale={w}:{h}:force_original_aspect_ratio=increase,crop={w}:{h},boxblur=20:5[bg];"
            "[b]scale={w}:{h}:force_original_aspect_ratio=decrease,setsar=1[fg];"
            "[bg][fg]overlay=(W-w)/2:(H-h)/2,fps={f},format=yuv420p[v]").format(w=W, h=H, f=FPS)


def render(work, clips, out, bg="blur", progress=None):
    """clips: [{"path", "mic", "offset"}] in shot order. Returns (out, total seconds, notes)."""
    os.makedirs(work, exist_ok=True)
    parts, notes, total = [], [], 0.0
    for i, c in enumerate(clips):
        dur, own_audio = probe(c["path"])
        total += dur
        seg = os.path.join(work, "seg%03d.mp4" % i)
        cmd = ["ffmpeg", "-v", "error", "-y", "-i", c["path"]]
        if c.get("mic") and c.get("offset") is not None:
            from sync import align
            wav = align(c["mic"], float(c["offset"]), dur, os.path.join(work, "mic%03d.wav" % i), channels=2)
            cmd += ["-i", wav, "-map", "1:a:0"]
        elif own_audio:
            cmd += ["-map", "0:a:0"]
            notes.append("clip %d: phone sound" % (i + 1))
        else:
            cmd += ["-f", "lavfi", "-i", "anullsrc=r=48000:cl=stereo", "-map", "1:a:0", "-shortest"]
            notes.append("clip %d: no sound" % (i + 1))
        if c.get("mic") and c.get("offset") is not None:
            notes.append("clip %d: mic" % (i + 1))
        cmd += ["-filter_complex", _fit(bg), "-map", "[v]", "-t", "%.3f" % dur,
                "-c:v", "libx264", "-preset", "veryfast", "-crf", "23",
                "-c:a", "aac", "-ar", "48000", "-ac", "2", seg]
        subprocess.run(cmd, check=True)
        parts.append(seg)
        if progress:
            progress(i + 1)
    listing = os.path.join(work, "list.txt")
    with open(listing, "w", encoding="utf-8") as f:
        for p in parts:
            f.write("file '%s'\n" % os.path.abspath(p))
    subprocess.run(["ffmpeg", "-v", "error", "-y", "-f", "concat", "-safe", "0", "-i", listing,
                    "-c", "copy", out], check=True)
    return out, total, notes


import threading
import time

_LOCK = threading.Lock()
STATE = {"running": False, "error": None, "out": None, "total": 0.0, "notes": [], "at": None, "done": 0, "count": 0}
WORK = None


def start(clips, bg, out_dir, work_dir):
    with _LOCK:
        if STATE["running"]:
            return False
        STATE.update(running=True, error=None, out=None, total=0.0, notes=[], at=None, done=0, count=len(clips))
    threading.Thread(target=_job, args=(clips, bg, out_dir, work_dir), daemon=True).start()
    return True


def _job(clips, bg, out_dir, work_dir):
    try:
        os.makedirs(out_dir, exist_ok=True)
        out = os.path.join(out_dir, "Timeline %s.mp4" % time.strftime("%Y-%m-%d %H%M%S"))
        def _tick(n):
            with _LOCK:
                STATE["done"] = n
        _, total, notes = render(work_dir, clips, out, bg=bg, progress=_tick)
        with _LOCK:
            STATE.update(out=out, total=round(total, 1), notes=notes)
    except Exception as e:                       # the panel shows a plain line, the log keeps the rest
        with _LOCK:
            STATE["error"] = str(e)[:200]
    finally:
        with _LOCK:
            STATE.update(running=False, at=time.time())


def status():
    with _LOCK:
        return dict(STATE)
