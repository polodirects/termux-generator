"""Joins picked clips into one video, in the order given (shot order). No reframing: each clip is fitted
inside a 720x1280 frame, with a blurred copy of itself behind it ("blur") or black bars ("black").
Before joining, the job can find each clip's mic by sound (micmatch.py). Each clip's sound comes from its matched mic
or else its own phone audio. A clip that will not take its mic falls back to its own sound; a clip that will not
encode at all is skipped and noted, so one bad file never ruins the join. Cancel stops it between clips.
Sandbox-tested; not run on the phone yet (UNTESTED there)."""
import json
import os
import subprocess
import sys
import threading
import time

sys.dont_write_bytecode = True
HERE = os.path.dirname(os.path.abspath(__file__))
sys.path[:0] = [HERE, os.path.dirname(HERE)]
import config  # noqa: E402

# the matching and the sound alignment need numpy: they run in a child on the Python that has it (the panel's own has none)
TOOLPY = config.VPY if os.path.exists(config.VPY) else sys.executable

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
            "-c:v", "libx264", "-preset", "ultrafast", "-crf", "22", "-threads", "2",
            "-c:a", "aac", "-ar", "48000", "-ac", "2", seg]
    subprocess.run(cmd, check=True, capture_output=True)
    return how


def render(work, clips, out, bg="blur", progress=None):
    """clips: [{"path", "mic", "offset"}] in shot order. Returns (out, total seconds, notes)."""
    os.makedirs(work, exist_ok=True)
    def one(i, c):
        seg = os.path.join(work, "seg%03d.mp4" % i)
        ns = []
        try:
            dur, own_audio = probe(c["path"])
            want_mic = bool(c.get("mic") and c.get("offset") is not None and os.path.isfile(c["mic"]))
            try:
                how = _segment(c, dur, own_audio, seg, work, i, bg, want_mic)
            except Exception:
                if not want_mic:
                    raise
                how = _segment(c, dur, own_audio, seg, work, i, bg, False)      # the mic would not fit: own sound
                ns.append("clip %d: mic failed, phone sound" % (i + 1))
            if how == "own":
                ns.append("clip %d: phone sound" % (i + 1))
            elif how == "none":
                ns.append("clip %d: no sound" % (i + 1))
            return i, seg, dur, ns
        except Exception:
            return i, None, 0.0, ["clip %d: skipped, it would not open" % (i + 1)]

    from concurrent.futures import ThreadPoolExecutor, as_completed
    workers = max(1, min(3, (os.cpu_count() or 2) // 2))      # a few clips at once: decoding is mostly one core each
    done_n, got = 0, {}
    with ThreadPoolExecutor(max_workers=workers) as ex:
        futs = [ex.submit(one, i, c) for i, c in enumerate(clips)]
        for f in as_completed(futs):
            i, seg, dur, ns = f.result()
            got[i] = (seg, dur, ns)
            done_n += 1
            if progress:
                progress(done_n)
    parts, notes, total = [], [], 0.0
    for i in sorted(got):
        seg, dur, ns = got[i]
        notes += ns
        if seg:
            parts.append(seg)
            total += dur
    if not parts:
        raise RuntimeError("none of the clips would open")
    listing = os.path.join(work, "list.txt")
    with open(listing, "w", encoding="utf-8") as f:
        for p in parts:
            f.write("file '%s'\n" % os.path.abspath(p))
    subprocess.run(["ffmpeg", "-v", "error", "-y", "-f", "concat", "-safe", "0", "-i", listing,
                    "-c", "copy", out], check=True, capture_output=True)
    return out, total, notes


def _put(path, state):
    tmp = path + ".part"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(state, f)
    os.replace(tmp, path)


def child(jobfile):
    """Runs in its own process on TOOLPY: finds the mics (when asked), then joins. Progress goes to jobfile + .state."""
    spec = json.load(open(jobfile, encoding="utf-8"))
    sf = jobfile + ".state"
    paths = spec["paths"]
    state = {"phase": "join", "done": 0, "count": len(paths), "notes": [], "error": None,
             "out": None, "total": 0.0, "matched": 0, "diag": None, "join_started": None, "finished": False}
    known = {}
    try:
        if spec.get("mics"):
            state.update(phase="match", count=0)
            _put(sf, state)
            try:
                import micmatch
                known = micmatch.run(spec["vids"], spec["mics"], lambda d, n: (state.update(done=d, count=n), _put(sf, state)),
                                     None, bool(spec.get("picked"))) or {}
            except Exception as e:                   # matching broke: say why on the screen, join with the phone sound
                known = {"_diag": {"error": ("%s: %s" % (type(e).__name__, e))[:160]}}
        state.update(phase="join", done=0, count=len(paths), join_started=time.time(), diag=known.get("_diag"),
                     matched=sum(1 for p in paths if (known.get(p) or {}).get("mic")))
        _put(sf, state)
        clips = [{"path": p, "mic": (known.get(p) or {}).get("mic"), "offset": (known.get(p) or {}).get("offset")} for p in paths]
        os.makedirs(spec["out_dir"], exist_ok=True)
        out = os.path.join(spec["out_dir"], "Timeline %s.mp4" % time.strftime("%Y-%m-%d %H%M%S"))
        _, total, notes = render(spec["work_dir"], clips, out, bg=spec.get("bg", "blur"),
                                 progress=lambda n: (state.update(done=n), _put(sf, state)))
        state.update(out=out, total=round(total, 1), notes=notes)
    except Exception as e:
        state["error"] = (str(e) or e.__class__.__name__)[:200]
    state["finished"] = True
    _put(sf, state)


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


def start(paths, bg, out_dir, work_dir, vids=None, mics=None, picked=False):
    """vids [{path,date}] and mics [{path,date,length}] (optional): the mics are matched by sound before the join."""
    with _LOCK:
        if STATE["running"]:
            return False
        STATE.update(running=True, error=None, out=None, total=0.0, notes=[], at=None, done=0, count=len(paths),
                     phase="match" if mics else "join", started=time.time(), join_started=None, cancel=False,
                     mics=len(mics or []), matched=0, diag=None)
    spec = {"paths": paths, "bg": bg, "out_dir": out_dir, "work_dir": work_dir, "vids": vids or [], "mics": mics or [], "picked": picked}
    threading.Thread(target=_job, args=(spec,), daemon=True).start()
    return True


_KEYS = ("phase", "done", "count", "notes", "error", "out", "total", "matched", "diag", "join_started")


def _mirror(sf):
    try:
        with open(sf, encoding="utf-8") as f:
            s = json.load(f)
    except (OSError, ValueError):
        return {}
    with _LOCK:
        STATE.update({k: s[k] for k in _KEYS if k in s})
    return s


def _job(spec):
    p = None
    try:
        os.makedirs(spec["work_dir"], exist_ok=True)
        jobfile = os.path.join(spec["work_dir"], "job.json")
        sf = jobfile + ".state"
        for stale in (sf, jobfile):
            try:
                os.remove(stale)
            except OSError:
                pass
        with open(jobfile, "w", encoding="utf-8") as f:
            json.dump(spec, f)
        log_path = os.path.join(spec["work_dir"], "job.log")
        with open(log_path, "w") as log:
            p = subprocess.Popen([TOOLPY, "-B", os.path.abspath(__file__), "job", jobfile], stdin=subprocess.DEVNULL,
                                 stdout=log, stderr=log, start_new_session=True)
            while p.poll() is None:
                if STATE["cancel"]:
                    p.terminate()
                    try:
                        p.wait(5)
                    except subprocess.TimeoutExpired:
                        p.kill()
                    raise Cancelled()
                _mirror(sf)
                time.sleep(0.6)
        s = _mirror(sf)
        if not s.get("finished"):                      # the child died before it could say why: the log's last line
            try:
                last = [l for l in open(log_path, encoding="utf-8", errors="replace").read().splitlines() if l.strip()][-1]
            except (OSError, IndexError):
                last = "the join stopped"
            with _LOCK:
                STATE["error"] = last[:200]
    except Cancelled:
        with _LOCK:
            STATE["error"] = "stopped"
    except Exception as e:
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


if __name__ == "__main__":
    if len(sys.argv) == 3 and sys.argv[1] == "job":
        child(sys.argv[2])
    else:
        sys.exit("timeline.py job <jobfile>")
