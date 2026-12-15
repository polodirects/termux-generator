"""Chunked render (low memory): the cut is rendered in chunks of about 8 s, each its own small ffmpeg run with ONLY the
inputs that chunk needs, video only, with that chunk's effects. The audio is rendered once, on its own, straight from the
original (never re-encoded per chunk). Then the chunks are joined with no re-encode and the audio is muxed in.
Used by build.py (default). See build.py for the options; every step and every chunk's memory goes to crash.log in the media folder.

 - Chunk boundaries are jump cuts (joins between kept ranges), never inside an effect's active window.
 - A chunk whose ffmpeg grows past MEM_LIMIT_MB is stopped and split at another allowed jump cut, then re-run.
 - A finished chunk is kept in <workdir>/chunks/; if the run dies, running it again skips every chunk that is already
   done (same cut, effects and settings) and continues from the next one.
"""
import hashlib, json, os, shutil, subprocess, sys, tempfile, time
import captions as CAP
import crashlog as CL
import gags as G
import jobs
import kit

FPS = 30
def _threads():
    """Encoder threads: the style's number (benchmarked on an 8 GB phone), but at most 2 on a phone with 5 GB of memory or less,
    so a 4 GB phone is not pushed into the Android memory killer. UNTESTED on a real 4 GB phone."""
    want = int(kit.STYLE["encode"].get("threads", 4))
    try:
        with open("/proc/meminfo") as f:
            total_kb = int(next(l for l in f if l.startswith("MemTotal:")).split()[1])
        if total_kb < 5_500_000:
            want = min(want, 2)
    except (OSError, StopIteration, ValueError, IndexError):
        pass
    return str(max(1, want))


THREADS = _threads()      # benchmark 2026-11-26: 4+4 threads, superfast (8 GB phone)
JOIN_GAP = 5.0
MEM_LIMIT_MB = 1000
TARGET = 8.0



def has_sound(path):
    """Does this file have a sound track? A silent clip has none, and an audio filter on it fails."""
    try:
        out = subprocess.run(["ffprobe", "-v", "error", "-select_streams", "a", "-show_entries", "stream=index", "-of", "csv=p=0", path],
                             capture_output=True, text=True, timeout=60).stdout
    except (OSError, subprocess.SubprocessError):
        return True                                    # cannot tell: keep the old behaviour
    return bool(out.strip())

def rss_mb(pid):
    try:
        for l in open(f"/proc/{pid}/status"):
            if l.startswith("VmRSS"):
                return int(l.split()[1]) // 1024
    except OSError:
        pass
    return 0


def run_ffmpeg(name, cmd, limit):
    """Run ffmpeg with its stderr in a file, sample its memory every 0.5 s. Returns (rc, peak_mb, stderr_tail, too_big)."""
    errf = tempfile.TemporaryFile("w+")
    p = subprocess.Popen(cmd, stderr=errf)
    peak, big, last = 0, False, 0
    while p.poll() is None:
        m = rss_mb(p.pid); peak = max(peak, m)
        if limit and m > limit:
            big = True; p.kill(); break
        if time.time() - last > 10:
            CL.log(f"  {name}: ffmpeg memory {m} MB (peak {peak})"); last = time.time()
        time.sleep(0.5)
    p.wait(); errf.seek(0)
    tail = [l for l in errf.read().strip().splitlines()][-6:]
    return p.returncode, peak, tail, big


def windows(gl):
    """Active windows (cut timeline) of every effect: no chunk boundary may fall inside one."""
    out = []
    for g in gl:
        if g["type"] in ("redzoom", "sharpzoom"):
            out.append((g["at"] - G.RZ_LEAD - 0.05, g["at"] + g["dur"] + 0.05))
        else:
            out.append((g["at"] - 0.05, g["at"] + g["dur"] + 0.05))
    return out


def inside(t, wins):
    return any(a < t < b for a, b in wins)


def frame_t(t):
    return round(t * FPS) / FPS


def pick(lo, hi, goal, cuts, wins):
    """A boundary time in [lo, hi] nearest `goal`: a jump cut outside every effect window if there is one, otherwise a
    frame-aligned time outside every window (mid-range, the video continues across it). None if the whole span is inside windows."""
    c = [t for t in cuts if lo <= t <= hi and not inside(t, wins)]
    if c:
        return min(c, key=lambda t: abs(t - goal))
    g = [frame_t(lo + i * 0.1) for i in range(int((hi - lo) / 0.1) + 1)]
    g = [t for t in g if lo <= t <= hi and not inside(t, wins)]
    return min(g, key=lambda t: abs(t - goal)) if g else None


def plan_chunks(cuts, new_dur, wins, target):
    """Chunk boundaries in cut time: ~target s each, at jump cuts where possible, never inside an effect window."""
    bounds, cur = [0.0], 0.0
    while new_dur - cur > target * 1.4:
        t = None
        for span in (1.4, 2.0, 3.0):
            t = pick(cur + target * 0.6, cur + target * span, cur + target, cuts, wins)
            if t is not None:
                break
        if t is None:
            break
        bounds.append(t); cur = t
    bounds.append(new_dur)
    return list(zip(bounds, bounds[1:]))


def split_chunk(T0, T1, cuts, wins):
    t = pick(T0 + 0.5, T1 - 0.5, (T0 + T1) / 2, cuts, wins)
    return None if t is None else ((T0, t), (t, T1))


def clip_volume(S, a, b):
    """The volume filter for the kept range a-b (recording seconds), from the work folder's clipvol.json [[a, b, gain], ...]:
    the gain of the entry that holds the middle of the range. Nothing when there is none or the gain is 1."""
    try:
        rows = json.load(open(os.path.join(S, "clipvol.json")))
        mid = (a + b) / 2
        for r in rows:
            if float(r[0]) <= mid < float(r[1]):
                g = max(0.0, min(4.0, float(r[2])))
                return "" if abs(g - 1) < 0.01 else f"volume={g:.3f},"
    except (OSError, ValueError, TypeError, IndexError):
        pass
    return ""


def render(S, SRC, OUT, keep, gl, MIC, MIC_OFF, PRESET, CRF, key="video", captions=()):
    keep = [tuple(r) for r in keep]
    n = len(keep)
    starts = [0.0]
    for a, b in keep:
        starts.append(starts[-1] + b - a)
    new_dur = starts[-1]
    PY = sys.executable
    prep = [PY, "-I", os.path.join(os.path.dirname(os.path.abspath(__file__)), "prep.py")]
    kfile = f"{S}/keep_used.json"; json.dump([list(k) for k in keep], open(kfile, "w"))
    if any(g["sound"] for g in gl):
        sys.exit("chunked render does not support _sound inserts; use --single-pass")

    # ---- heavy steps, ONE AT A TIME, each in its own process (memory freed before the next) ----
    if any(g["type"] in ("redzoom", "sharpzoom", "quote", "namepop") for g in gl):
        if CL.run_step("face finder", prep + ["face", S, SRC, kfile]):
            sys.exit(f"face finder failed: see {CL.LOG}")
    G.FACE_CACHE = f"{S}/face.json"
    for g in [g for g in gl if g["type"] == "namepop"]:
        if CL.run_step(f"name pop cut-out ({os.path.basename(g['file'])})", prep + ["cutout", g["file"]]):
            sys.exit(f"cut-out failed: see {CL.LOG}")
        for t in G.namepop_mask_times(g):
            if CL.run_step(f"name pop mask at {t:.2f}s", prep + ["masks", S, SRC, kfile, f"{t:.4f}"]):
                sys.exit(f"mask failed: see {CL.LOG}")
        G.MASK_DIR = f"{S}/masks"

    wins = windows(gl)
    cuts = starts[1:-1]
    todo = plan_chunks(cuts, new_dur, wins, TARGET)
    CL.log(f"CHUNK PLAN: {len(todo)} chunks of ~{TARGET:.0f} s, cut {new_dur:.1f} s, {n} kept ranges, {len(gl)} effects: "
           + ", ".join(f"{a:.1f}-{b:.1f}" + ("" if any(abs(a - c) < 1e-6 for c in cuts) or a == 0 else "(mid-range)") for a, b in todo))

    def ranges_in(T0, T1):
        """The kept source ranges (clipped) that fall in cut time [T0, T1)."""
        out, c = [], 0.0
        for a, b in keep:
            lo, hi = max(T0, c), min(T1, c + b - a)
            if hi - lo > 1e-4:
                out.append((a + lo - c, a + hi - c))
            c += b - a
        return out

    cdir = os.path.abspath(f"{S}/chunks"); os.makedirs(cdir, exist_ok=True)
    done, i = [], 0
    while todo:
        T0, T1 = todo.pop(0); i += 1
        rng = ranges_in(T0, T1)
        N = round(T1 * FPS) - round(T0 * FPS)
        local = []
        for g in gl:                                   # this chunk's effects, times relative to the chunk start
            if g["at"] >= T0 - 1e-6 and g["at"] < T1:
                h = dict(g); h["abs_at"] = g["at"]; h["at"] = g["at"] - T0; local.append(h)
        path = f"{cdir}/c_{round(T0 * 1000)}_{round(T1 * 1000)}.mp4"
        words = [c for c in captions if float(c["end"]) > T0 and float(c["start"]) < T1]
        sig = hashlib.sha1(json.dumps([rng, local, PRESET, CRF, os.path.getsize(SRC), kit.STYLE, words], sort_keys=True, default=str).encode()).hexdigest()
        if os.path.exists(path) and os.path.exists(path + ".sig") and open(path + ".sig").read() == sig:
            CL.log(f"CHUNK {T0:.2f}-{T1:.2f} s: already done, skipped (resume)"); done.append(path); continue
        jobs.remove(path + ".sig")      # from here the file is unfinished until a new .sig is written
        tmp = tempfile.mkdtemp()
        inputs, f, seg, grp = [], [], 0, []
        groups = []
        for a, b in rng:
            if groups and 0 <= a - groups[-1][-1][1] < JOIN_GAP:
                groups[-1].append((a, b))
            else:
                groups.append([(a, b)])
        for grp in groups:
            g0, g1 = grp[0][0], grp[-1][1]; vi = G.n_inputs(inputs)
            inputs += ["-threads", THREADS, "-ss", f"{g0:.3f}", "-t", f"{g1 - g0 + 0.05:.3f}", "-i", SRC]
            for a, b in grp:
                f.append(f"[{vi}:v]trim={a - g0:.3f}:{b - g0:.3f},setpts=PTS-STARTPTS[v{seg}]"); seg += 1
        f.append("".join(f"[v{j}]" for j in range(seg)) + f"concat=n={seg}:v=1:a=0[cv]")
        f.append(f"[cv]scale={G.W}:{G.H}:force_original_aspect_ratio=decrease,pad={G.W}:{G.H}:(ow-iw)/2:(oh-ih)/2,setsar=1,"
                 "fps=30,tpad=stop_mode=clone:stop_duration=0.5[base]")
        CL.log(f"CHUNK {i} START: cut {T0:.2f}-{T1:.2f} s ({N} frames, {len(rng)} ranges, {len(groups)} inputs, "
               f"{len(local)} effects: {[g['type'] for g in local]})")
        vlabel, _, _ = G.add_overlays(local, inputs, f, "[base]", None, tmp)
        if words and CAP.write_ass(f"{tmp}/captions.ass", words, T0, T1, G.W, G.H):
            f.append(f"{vlabel}{CAP.ass_filter(f'{tmp}/captions.ass')},format=yuv420p[vcap]"); vlabel = "[vcap]"
        script = f"{tmp}/filter.txt"; open(script, "w").write(";\n".join(f))
        cmd = ["ffmpeg", "-v", "error", "-y", *inputs, "-filter_complex_script", script, "-filter_complex_threads", "1",
               "-map", vlabel, "-an", *G.ENC, "-threads", THREADS, "-preset", PRESET, "-crf", CRF, "-frames:v", str(N), path]
        rc, peak, tail, big = run_ffmpeg(f"chunk {i}", cmd, MEM_LIMIT_MB)
        if big:
            sp = split_chunk(T0, T1, cuts, wins)
            CL.log(f"CHUNK {i} STOPPED: ffmpeg passed {MEM_LIMIT_MB} MB (peak {peak} MB)"
                   + (f"; splitting at {sp[0][1]:.2f} s and retrying" if sp else "; cannot split here, retrying without a limit"))
            if sp:
                todo[0:0] = list(sp)
            else:
                rc, peak, tail, big = run_ffmpeg(f"chunk {i}", cmd, 0)
            if sp:
                shutil.rmtree(tmp, ignore_errors=True); continue
        CL.log(f"CHUNK {i} END: {CL.explain(rc)}, peak ffmpeg memory {peak} MB (limit {MEM_LIMIT_MB}), file "
               f"{os.path.getsize(path) // 1024 if os.path.exists(path) else -1} KB" + (("\n  stderr: " + "\n  ".join(tail)) if tail else ""))
        shutil.rmtree(tmp, ignore_errors=True)
        jobs.check(rc)
        if rc:
            sys.exit(f"chunk {i} failed ({CL.explain(rc)}): see {CL.LOG}")
        open(path + ".sig", "w").write(sig); done.append(path)
        subprocess.run(["python3", os.path.join(kit.KIT, "review", "status.py"), "rendering", "--video", key,
                        "--percent", str(round(100 * T1 / new_dur)), "--message", f"chunk {len(done)}"], capture_output=True)

    # ---- audio: ONE pass straight from the original (never re-encoded per chunk) ----
    inputs, f, seg = [], [], 0
    groups = []
    for a, b in keep:
        if groups and 0 <= a - groups[-1][-1][1] < JOIN_GAP:
            groups[-1].append((a, b))
        else:
            groups.append([(a, b)])
    for grp in groups:
        g0, g1 = grp[0][0], grp[-1][1]; ai = G.n_inputs(inputs)
        if MIC:
            inputs += ["-threads", "1", "-ss", f"{g0 + MIC_OFF:.3f}", "-t", f"{g1 - g0 + 0.05:.3f}", "-i", MIC]
        else:
            inputs += ["-threads", "1", "-ss", f"{g0:.3f}", "-t", f"{g1 - g0 + 0.05:.3f}", "-vn", "-i", SRC]
        for a, b in grp:
            d, ra, rb = b - a, a - g0, b - g0
            f.append(f"[{ai}:a]atrim={ra:.3f}:{rb:.3f},asetpts=PTS-STARTPTS,aresample=44100,{clip_volume(S, a, b)}"
                     f"afade=t=in:d=0.01,afade=t=out:st={max(d - 0.01, 0):.3f}:d=0.01[a{seg}]"); seg += 1
    f.append("".join(f"[a{j}]" for j in range(seg)) + f"concat=n={seg}:v=0:a=1[ca]")
    apath = f"{cdir}/audio.m4a"; script = f"{cdir}/audio_filter.txt"; open(script, "w").write(";\n".join(f))
    CL.log(f"AUDIO PASS START ({len(groups)} inputs)")
    if has_sound(MIC or SRC):
        rc, peak, tail, _ = run_ffmpeg("audio", ["ffmpeg", "-v", "error", "-y", *inputs, "-filter_complex_script", script, "-map", "[ca]",
                                                 "-c:a", "aac", "-b:a", "192k", "-ar", "44100", apath], 0)
    else:                                              # a silent clip (stock footage): there is no sound to cut, so make silence
        CL.log("AUDIO PASS: this clip has no sound track, making silence of the same length")
        rc, peak, tail, _ = run_ffmpeg("audio", ["ffmpeg", "-v", "error", "-y", "-f", "lavfi", "-i", "anullsrc=r=44100:cl=stereo",
                                                 "-t", f"{new_dur + 0.5:.3f}", "-c:a", "aac", "-b:a", "64k", apath], 0)
    CL.log(f"AUDIO PASS END: {CL.explain(rc)}, peak ffmpeg memory {peak} MB" + (("\n  stderr: " + "\n  ".join(tail)) if tail else ""))
    jobs.check(rc)
    if rc:
        sys.exit(f"audio pass failed: see {CL.LOG}")

    # ---- join: chunks with no re-encode + the audio ----
    lst = f"{cdir}/list.txt"; open(lst, "w").write("".join(f"file '{p}'\n" for p in done))
    CL.log(f"JOIN START: {len(done)} chunks (stream copy) + audio")
    rc, peak, tail, _ = run_ffmpeg("join", ["ffmpeg", "-v", "error", "-y", "-f", "concat", "-safe", "0", "-i", lst, "-i", apath,
                                            "-map", "0:v", "-map", "1:a", "-c", "copy", "-movflags", "+faststart", OUT], 0)
    size = os.path.getsize(OUT) // 1024 if os.path.exists(OUT) else -1
    CL.log(f"JOIN END: {CL.explain(rc)}, output {size} KB" + (("\n  stderr: " + "\n  ".join(tail)) if tail else ""))
    jobs.check(rc)
    return rc
