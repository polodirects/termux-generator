"""Cut silences from a video and export 1080x1920 30 fps, optionally with a separate mic recording and all overlays
in the same run. Cut settings, preset and CRF come from style.json.

HOW IT CUTS (cuts.py): fillers first, then pauses found against the recording's own noise, never inside a word, keeping
laughs and reactions (settings keep_laughs and cut_fillers in style.json). It needs the transcript first: run transcribe.py <workdir>/audio.wav <workdir>/words.json, then build.py.

SEPARATE MIC (the default whenever there is one): first run sync.py <workdir> <video> <mic>. build.py then finds
<workdir>/sync.json by itself, and the silence cut and the final sound come from the mic, never from the camera audio.

usage: python3 -I build.py <workdir> <src> <out> [--plan] [--keep keep.json] [--mic mic.m4a --mic-offset S]
                           [--gags gags.json] [--crf N] [--preset P] [--size portrait|landscape]
  <workdir>   without a separate mic it must contain audio.wav (16 kHz mono, extracted from <src>) unless --keep is given.
              With a mic, sync.py writes audio.wav from the mic.
  --plan      only print the cut summary and write <workdir>/cuts.json; don't render.
  --keep F    use these kept ranges [[a, b], ...] (source seconds, e.g. chosen takes) instead of silence detection.
  --words F   transcript with word times (default <workdir>/words.json); --no-words cuts without it (words can get clipped).
  --mic F     use this recording for the silence cut and the final sound (not needed after sync.py);
  --mic-offset S = mic time minus video time, so video time t plays mic sample t + S (not needed after sync.py).
  --gags F    overlay gags.json (gags.py format, cut-timeline times) in this same run. Run build.py with the
              Python that has Pillow (text pops and slams need it).
  --max-seconds N  warn when the cut is longer than N s
  --crf/--preset  x264 settings. Use --crf 12 for an intermediate that hook.py re-encodes.
Only the kept parts are decoded: kept ranges closer than 5 s share one seeked input, farther ones get their own.
The render is wrapped with review/render_progress.py so the panel's bar moves.
"""
import json, os, re, subprocess, sys, tempfile

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import jobs
if __name__ == "__main__":
    jobs.track()      # an interrupted job continues the next time the app opens
if "--size" in sys.argv:   # --size landscape (1920x1080) | portrait (default); gags.py and prep.py read PD_SIZE
    os.environ["PD_SIZE"] = "1920x1080" if sys.argv[sys.argv.index("--size") + 1].lower().startswith("land") else "1080x1920"
import gags as G  # noqa: E402
import crashlog as CL  # noqa: E402
import kit  # noqa: E402
import sync  # noqa: E402
import cuts as CUTS  # noqa: E402
import captions as CAP  # noqa: E402
import choices as CHOICES  # noqa: E402
import handcuts as HAND  # noqa: E402
import clipcaps as CLIPCAPS  # noqa: E402

S, SRC, OUT = sys.argv[1], sys.argv[2], sys.argv[3]
args = sys.argv[4:]
opt = lambda k, d=None: args[args.index(k) + 1] if k in args else d
PLAN_ONLY = "--plan" in args
SKIP = set((opt("--skip") or "").split(","))      # e.g. --skip namepop: leave those gag types out of this render
SINGLE = "--single-pass" in args                  # old one-pass render (uses a lot of memory with many cuts)
PY = sys.executable
CL.log(f"build.py start: {' '.join(sys.argv[1:])}")
CRF, PRESET = opt("--crf", G.DEFAULT_CRF), opt("--preset", G.DEFAULT_PRESET)
KEEP, MIC, GAGS = opt("--keep"), opt("--mic"), opt("--gags")
MIC_OFF = float(opt("--mic-offset", "0"))
SYNCED = json.load(open(f"{S}/sync.json")) if os.path.exists(f"{S}/sync.json") else None
if SYNCED:      # sync.py was run for this folder: the mic is used, never the camera audio
    if SYNCED["video_size"] != os.path.getsize(SRC) or os.path.basename(SYNCED["video"]) != os.path.basename(SRC):
        kit.fail("This work folder was synced for a different video: run sync.py again or use a new folder.",
                 "Esta carpeta se sincronizó con otro video: vuelve a correr sync.py o usa una carpeta nueva.")
    if MIC and os.path.abspath(MIC) != SYNCED["mic"]:
        kit.fail("That is not the mic recording this folder was synced with: run sync.py again.",
                 "Esa no es la grabación con la que se sincronizó esta carpeta: vuelve a correr sync.py.")
    MIC = SYNCED["mic"]
    if "--mic-offset" not in args:
        MIC_OFF = SYNCED["offset"]
elif MIC and "--mic-offset" not in args:
    kit.fail("Run sync.py first, or give --mic-offset (mic time minus video time).",
             "Primero corre sync.py, o escribe --mic-offset (tiempo del micrófono menos tiempo del video).")
JOIN_GAP = 5.0

DUR = float(subprocess.check_output(["ffprobe", "-v", "error", "-show_entries", "format=duration",
                                     "-of", "csv=p=0", SRC]))
DETECT = f"{S}/audio.wav"      # what the silence cut listens to
if MIC:      # put the mic on the video's timeline once; the cut and the final sound both come from this file
    MIC = sync.align(MIC, MIC_OFF, DUR, f"{S}/mic_on_video.wav")
    DETECT, MIC_OFF = MIC, 0.0
    print("silence cut and final sound: from the mic recording")
if KEEP:
    keep = [tuple(r) for r in json.load(open(KEEP))]
    cuts = HAND.gaps(keep)
else:
    WORDS = opt("--words") or f"{S}/words.json"
    words = None
    if "--no-words" in args:
        print("WARNING: cutting without a transcript, so words can get clipped")
    elif not os.path.exists(WORDS):
        kit.fail(f"Run transcribe.py first so no word gets cut: I need {WORDS} (or add --no-words).",
                 f"Primero corre transcribe.py para no cortar palabras: necesito {WORDS} (o agrega --no-words).")
    elif not opt("--words") and os.path.exists(f"{S}/audio.wav") and os.path.getmtime(WORDS) < os.path.getmtime(f"{S}/audio.wav"):
        kit.fail("The transcript is older than the audio: run transcribe.py again.",
                 "La transcripción es más vieja que el audio: vuelve a correr transcribe.py.")
    else:
        words = json.load(open(WORDS, encoding="utf-8"))
    cuts, keep, info = CUTS.find_cuts(DETECT, DUR, words, kit.STYLE["cut"], video=SRC,
                                      face_model=os.path.join(kit.KIT, "models", "face_landmarker.task"))
    print(CUTS.summary(info))
    if kit.STYLE["cut"]["keep_laughs"] and kit.STYLE["cut"]["smile_threshold"] and not info["face_checked"]:
        print("WARNING: silent laughs were not checked (the face tools are missing or still downloading) / "
              "AVISO: no se revisaron las risas silenciosas (faltan las herramientas de cara o siguen bajando)")

keep = CHOICES.apply(S, keep, DUR)                  # pauses the user chose to keep or cut in the app
effects = HAND.files(S)                              # the user's hand cuts always win, whatever the ranges say
effects.update(keep=KEEP, gags=GAGS or effects["gags"], captions=opt("--captions") if opt("--captions") not in (None, "auto") else effects["captions"])
keep = [tuple(r) for r in HAND.enforce(S, keep, effects)]
if not keep:
    kit.fail("The hand cuts leave nothing to render.", "Los cortes a mano no dejan nada que renderizar.")
cuts = HAND.gaps(keep)
CAPFILE = opt("--captions")                          # a captions.json, or "auto" = made from the transcript
if CAPFILE is None and kit.STYLE.get("add_captions") and "--no-captions" not in args and os.path.exists(f"{S}/words.json"):
    CAPFILE = "auto"
if not kit.STYLE.get("add_captions"):                # the app's Captions switch wins over a captions file too
    CAPFILE = None
CAPTIONS = []
if CAPFILE == "auto":
    CAPTIONS = CAP.from_words(json.load(open(opt("--words") or f"{S}/words.json", encoding="utf-8")), keep)
elif CAPFILE:
    CAPTIONS = CAP.load(CAPFILE)
CAPTIONS = CLIPCAPS.apply(S, keep, CAPTIONS, bool(kit.STYLE.get("add_captions")) and "--no-captions" not in args) \
    if "--no-captions" not in args else []                # captions on single clips, wherever their clip plays now
STYLED = CAP.styled_text(json.load(open(GAGS, encoding="utf-8")) if GAGS and os.path.exists(GAGS) else [])
CAPTIONS = sorted(CAPTIONS + STYLED, key=lambda c: c["start"])
is_styled = lambda g: bool(g.get("look")) and g.get("type", "text") in ("text", "slam")
if CAPTIONS:
    print(f"captions: {len(CAPTIONS)}, burned in during this render (no second pass)")


def remap(x):
    """Map a source timestamp to the cut timeline (for timing overlays)."""
    return HAND.to_base(keep, x)


def unmap(t):
    """Cut-timeline time -> source time (for grabbing video frames, e.g. the name pop's person mask)."""
    acc = 0.0
    for a, b in keep:
        if t < acc + (b - a):
            return a + t - acc
        acc += b - a
    return keep[-1][1]


G.FRAME_SOURCE = lambda t: G.grab_frame(SRC, unmap(t))
G.FRAME_DUR = sum(b - a for a, b in keep)


new_dur = sum(b - a for a, b in keep)
json.dump({"source": SRC, "duration": DUR, "new_duration": new_dur, "cuts": cuts, "keep": keep},
          open(f"{S}/cuts.json", "w"), indent=1)
print(f"source {DUR:.2f}s -> {new_dur:.2f}s: {len(cuts)} pauses cut ({DUR - new_dur:.2f}s removed), "
      f"longest {max((b - a for a, b in cuts), default=0):.2f}s")
MAXS = float(opt("--max-seconds", "0") or 0)
if MAXS and new_dur > MAXS:
    msg = f"WARNING: the cut is {new_dur:.1f} s, over the {MAXS:.0f} s maximum: drop lines and list them in the plan"
    print(msg); CL.log(msg)
if PLAN_ONLY:
    sys.exit(0)

if not SINGLE:   # default: low-memory chunked render (chunks.py)
    import chunks
    gl = [g for g in (G.load(GAGS) if GAGS else []) if g["type"] not in SKIP and not is_styled(g)]
    G.FRAME_SOURCE = lambda t: G.grab_frame(SRC, unmap(t)); G.FRAME_DUR = new_dur
    CL.log(f"chunked render start: {len(keep)} kept ranges, {new_dur:.1f} s, {len(gl)} effects, skipping {sorted(SKIP - {''})}")
    rc = chunks.render(S, SRC, OUT, keep, gl, MIC, MIC_OFF, PRESET, CRF, key=os.path.basename(S.rstrip("/")), captions=CAPTIONS)
    CL.log(f"build.py finished: {CL.explain(rc)}")
    sys.exit(rc)

# group kept ranges into seeked inputs so the cut-out parts are never decoded
groups = []
for a, b in keep:
    if groups and 0 <= a - groups[-1][-1][1] < JOIN_GAP:
        groups[-1].append((a, b))
    else:
        groups.append([(a, b)])

def _silent_clip(path):
    """True when the file has no sound track (an audio filter on it would fail). If we cannot tell: False."""
    try:
        out = subprocess.run(["ffprobe", "-v", "error", "-select_streams", "a", "-show_entries", "stream=index", "-of", "csv=p=0", path],
                             capture_output=True, text=True, timeout=60).stdout
    except (OSError, subprocess.SubprocessError):
        return False
    return not out.strip()


SILENT = _silent_clip(SRC)
inputs, f, seg = [], [], 0
for grp in groups:
    g0, g1 = grp[0][0], grp[-1][1]
    vi = G.n_inputs(inputs)
    inputs += ["-threads", "1", "-ss", f"{g0:.3f}", "-t", f"{g1 - g0 + 0.05:.3f}", "-i", SRC]   # 1 decoder thread = low memory
    ai = vi
    if SILENT and not MIC:                  # a clip with no sound track (stock footage): cut silence instead of sound
        ai = G.n_inputs(inputs)
        inputs += ["-f", "lavfi", "-t", f"{g1 - g0 + 0.05:.3f}", "-i", "anullsrc=r=44100:cl=stereo"]
    if MIC:
        if g0 + MIC_OFF < 0:
            sys.exit(f"mic starts after video time {g0:.2f}s (offset {MIC_OFF}); can't use the mic there")
        ai = G.n_inputs(inputs)
        inputs += ["-threads", "1", "-ss", f"{g0 + MIC_OFF:.3f}", "-t", f"{g1 - g0 + 0.05:.3f}", "-i", MIC]
    for a, b in grp:
        d, ra, rb = b - a, a - g0, b - g0
        f.append(f"[{vi}:v]trim={ra:.3f}:{rb:.3f},setpts=PTS-STARTPTS[v{seg}]")
        f.append(f"[{ai}:a]atrim={ra:.3f}:{rb:.3f},asetpts=PTS-STARTPTS,aresample=44100,"
                 f"{__import__('chunks').clip_volume(S, a, b)}afade=t=in:d=0.01,afade=t=out:st={max(d - 0.01, 0):.3f}:d=0.01[a{seg}]")
        seg += 1
f.append("".join(f"[v{i}][a{i}]" for i in range(seg)) + f"concat=n={seg}:v=1:a=1[cv][ca]")
f.append(f"[cv]scale={G.W}:{G.H}:force_original_aspect_ratio=decrease,"
         f"pad={G.W}:{G.H}:(ow-iw)/2:(oh-ih)/2,setsar=1,fps=30[base]")
vlabel, alabel, added = "[base]", "[ca]", 0.0
if GAGS:
    gl = [g for g in G.load(GAGS) if g["type"] not in SKIP and not is_styled(g)]
    if SKIP - {""}:
        CL.log(f"skipping gag types: {sorted(SKIP - {''})}")
    # heavy pre-steps, ONE AT A TIME, each in its own process so its memory is freed before the next (prep.py)
    kfile = f"{S}/keep_used.json"; json.dump([list(k) for k in keep], open(kfile, "w"))
    PREP = [PY, "-I", os.path.join(os.path.dirname(os.path.abspath(__file__)), "prep.py")]
    if any(g["type"] in ("redzoom", "sharpzoom", "quote") for g in gl) or any(g["type"] == "namepop" for g in gl):
        if CL.run_step("face finder", PREP + ["face", S, SRC, kfile]):
            sys.exit(f"face finder failed: see {CL.LOG}")
    G.FACE_CACHE = f"{S}/face.json"
    for g in [g for g in gl if g["type"] == "namepop"]:
        if CL.run_step(f"name pop cut-out ({os.path.basename(g['file'])})", PREP + ["cutout", g["file"]]):
            sys.exit(f"cut-out failed: see {CL.LOG}")
        for t in G.namepop_mask_times(g):
            if CL.run_step(f"name pop mask at {t:.2f}s", PREP + ["masks", S, SRC, kfile, f"{t:.4f}"]):
                sys.exit(f"mask failed: see {CL.LOG}")
        G.MASK_DIR = f"{S}/masks"
    CL.log("heavy steps done; building overlay frames")
    vlabel, alabel, added = G.add_overlays(gl, inputs, f, vlabel, alabel, tempfile.mkdtemp())
    CL.log(f"overlay frames ready ({len(gl)} gags, {G.n_inputs(inputs)} ffmpeg inputs)")
else:
    f.append("[base]format=yuv420p[vout]"); vlabel = "[vout]"

script = f"{S}/filter.txt"
open(script, "w").write(";\n".join(f))
print(f"one pass: {len(groups)} seeked input group(s), {seg} segments, "
      f"{len(gl) if GAGS else 0} gags, x264 {PRESET} CRF {CRF}")
cmd = ["ffmpeg", "-v", "error", "-y", *inputs, "-filter_complex_script", script, "-filter_complex_threads", "1",
       "-map", vlabel, "-map", alabel, *G.ENC, "-threads", "2", "-preset", PRESET, "-crf", CRF,
       "-c:a", "aac", "-b:a", "192k", "-ar", "44100", "-movflags", "+faststart", OUT]
CL.log(f"STEP START main ffmpeg encode -> {OUT} ({len(inputs) // 2} inputs, 1 decoder thread each, 2 encoder threads)")
hb = CL.Heartbeat(OUT); hb.start()
rc = CL.run_step("main ffmpeg encode (stderr below)", ["python3", G.PROGRESS, f"{new_dur + added:.2f}"] + cmd)
hb.stop()
CL.log(f"build.py finished: {CL.explain(rc)}, output {os.path.getsize(OUT) // 1024 if os.path.exists(OUT) else -1} KB")
sys.exit(rc)
