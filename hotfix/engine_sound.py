"""usage: engine_sound.py <workdir> <recording> <out.m4a> [--mic F] [--mic-offset S] [--captions F | --no-captions]
The finished sound of the edit for the one engine, made by the export's own sound code, sound only (seconds, not minutes):
  1. the voice: the recording (or the synced mic) cut to the edit, with each clip's volume (chunks.py's audio pass)
  2. sound effects, freezes, speed changes and hard cuts mixed in (sfx_mix.py), when the video has any
  3. volume levelling (loudness.py), like the export's last step
  4. voice-over takes mixed on top (voiceover.py's own mixer), like the export does after it is made (--video <name>)
Not here yet: clips with their own sound (the video pauses for them). Prints JSON {"ok", "missing": [...]}."""
import json
import os
import subprocess
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
ARGS = sys.argv[1:]


def opt(k, d=None):
    return ARGS[ARGS.index(k) + 1] if k in ARGS and ARGS.index(k) + 1 < len(ARGS) else d


def cut_ranges(work, src, dur):
    """The kept ranges of the recording, in the edit's order, chosen the way build.py chooses them."""
    import choices as CHOICES
    import handcuts as HAND
    keepf = os.path.join(work, "keep.json")
    keep = [tuple(r) for r in json.load(open(keepf))]
    keep = CHOICES.apply(work, keep, dur, quiet=True)
    capfile = opt("--captions")
    eff = HAND.files(work)
    eff.update(keep=keepf, captions=capfile if capfile not in (None, "auto") else eff["captions"])
    return [tuple(r) for r in HAND.enforce(work, keep, eff)]


def main():
    import chunks
    import sync
    work, src, out = ARGS[0], ARGS[1], ARGS[2]
    dur = float(subprocess.check_output(["ffprobe", "-v", "error", "-show_entries", "format=duration", "-of", "csv=p=0", src]))
    keep = cut_ranges(work, src, dur)
    mic, mic_off = opt("--mic"), float(opt("--mic-offset", "0"))
    synced = os.path.join(work, "sync.json")
    if os.path.exists(synced):                           # sync.py was run: the mic is used, never the camera sound
        s = json.load(open(synced))
        mic = s["mic"]
        if "--mic-offset" not in ARGS:
            mic_off = s["offset"]
    if mic:
        mic, mic_off = sync.align(mic, mic_off, dur, os.path.join(work, "mic_on_video.wav")), 0.0
    tmp = tempfile.mkdtemp(prefix="engsound_")
    voice = os.path.join(tmp, "voice.m4a")
    # 1. the voice: chunks.py's audio pass, filter for filter
    inputs, f, seg, groups = [], [], 0, []
    for a, b in keep:
        if groups and 0 <= a - groups[-1][-1][1] < chunks.JOIN_GAP:
            groups[-1].append((a, b))
        else:
            groups.append([(a, b)])
    n = 0
    for grp in groups:
        g0, g1 = grp[0][0], grp[-1][1]
        ai = n
        if mic:
            inputs += ["-threads", "1", "-ss", f"{g0 + mic_off:.3f}", "-t", f"{g1 - g0 + 0.05:.3f}", "-i", mic]
        else:
            inputs += ["-threads", "1", "-ss", f"{g0:.3f}", "-t", f"{g1 - g0 + 0.05:.3f}", "-vn", "-i", src]
        n += 1
        for a, b in grp:
            d, ra, rb = b - a, a - g0, b - g0
            f.append(f"[{ai}:a]atrim={ra:.3f}:{rb:.3f},asetpts=PTS-STARTPTS,aresample=44100,{chunks.clip_volume(work, a, b)}"
                     f"afade=t=in:d=0.01,afade=t=out:st={max(d - 0.01, 0):.3f}:d=0.01[a{seg}]")
            seg += 1
    f.append("".join(f"[a{j}]" for j in range(seg)) + f"concat=n={seg}:v=0:a=1[ca]")
    length = sum(b - a for a, b in keep)
    if chunks.has_sound(mic or src):
        script = os.path.join(tmp, "audio_filter.txt")
        open(script, "w").write(";\n".join(f))
        subprocess.run(["ffmpeg", "-v", "error", "-y", *inputs, "-filter_complex_script", script, "-map", "[ca]",
                        "-c:a", "aac", "-b:a", "192k", "-ar", "44100", voice], check=True)
    else:
        subprocess.run(["ffmpeg", "-v", "error", "-y", "-f", "lavfi", "-i", "anullsrc=r=44100:cl=stereo", "-t", f"{length + 0.5:.3f}",
                        "-c:a", "aac", "-b:a", "64k", voice], check=True)
    read = lambda p, d: (json.load(open(p, encoding="utf-8")) if os.path.exists(p) else d)
    # 1b. clips with their own sound: gags.py stops the voice at each one, plays the clip's sound, then goes on
    gl0 = read(os.path.join(work, "gags.json"), []) or []
    snd = [g for g in gl0 if isinstance(g, dict) and g.get("file") and os.path.isfile(str(g["file"])) and g.get("at") is not None
           and not str(g["file"]).lower().endswith((".jpg", ".jpeg", ".png", ".webp", ".bmp", ".gif"))
           and g.get("sound", "_sound" in os.path.basename(str(g["file"]))) and g.get("dur")]
    snd.sort(key=lambda g: float(g["at"]))                 # gags.py splices them in time order
    if snd:
        ins, fl, pieces, t0 = ["-i", voice], [], [], 0.0
        fl.append("[0:a]asplit=%d" % (len(snd) + 1) + "".join("[as%d]" % i for i in range(len(snd) + 1)))
        for i, g in enumerate(snd):
            ins += ["-ss", "%.3f" % float(g.get("src", 0.0)), "-t", "%.3f" % float(g["dur"]), "-i", g["file"]]
            fl.append("[as%d]atrim=%.3f:%.3f,asetpts=PTS-STARTPTS[ma%d]" % (i, t0, float(g["at"]), i))
            fl.append("[%d:a]aresample=44100,aformat=channel_layouts=stereo,asetpts=PTS-STARTPTS[sa%d]" % (i + 1, i))
            pieces += ["[ma%d]" % i, "[sa%d]" % i]
            t0 = float(g["at"])
        fl.append("[as%d]atrim=start=%.3f,asetpts=PTS-STARTPTS[ma%d]" % (len(snd), t0, len(snd)))
        pieces.append("[ma%d]" % len(snd))
        fl.append("".join(pieces) + "concat=n=%d:v=0:a=1[o]" % len(pieces))
        spliced = os.path.join(tmp, "spliced.m4a")
        subprocess.run(["ffmpeg", "-v", "error", "-y", *ins, "-filter_complex", ";".join(fl), "-map", "[o]", "-c:a", "aac", "-b:a", "192k", spliced], check=True)
        voice = spliced
        length += sum(float(g["dur"]) for g in snd)
    # 2. sound effects, freezes, speed changes, hard cuts: sfx_mix.py, as the export runs it
    fx = read(os.path.join(work, "fx.json"), {}) or {}
    cues = read(os.path.join(work, "cues.json"), []) or []
    timed = {k: fx[k] for k in ("freezes", "speeds", "hardcuts") if isinstance(fx, dict) and fx.get(k)}
    final = voice
    if cues or timed:
        cfg = dict(read(os.path.join(work, "sfx_cfg.json"), {}) or {}, **timed)
        cfgf, cuesf, mix = os.path.join(tmp, "sfx.json"), os.path.join(tmp, "cues.json"), os.path.join(tmp, "mix.wav")
        json.dump(cfg, open(cfgf, "w"))
        json.dump(cues, open(cuesf, "w"))
        subprocess.run([sys.executable, "-I", os.path.join(HERE, "sfx_mix.py"), voice, cfgf, cuesf, mix], check=True, stdout=sys.stderr)
        final = os.path.join(tmp, "final.m4a")              # the export's last mux: AAC 192k
        subprocess.run(["ffmpeg", "-v", "error", "-y", "-i", mix, "-c:a", "aac", "-b:a", "192k", final], check=True)
    # 3. volume levelling: loudness.py, the export's last step, on the sound alone
    import contextlib
    import loudness
    loud = os.path.join(tmp, "level.m4a")
    if final.endswith(".m4a"):
        os.replace(final, loud)
    else:
        subprocess.run(["ffmpeg", "-v", "error", "-y", "-i", final, "-c:a", "aac", "-b:a", "192k", loud], check=True)
    with contextlib.redirect_stdout(sys.stderr):
        loudness.main(loud)
    final = loud
    # 4. voice-over: the takes mixed on top with voiceover.py's own graph (kept, muted or ducked original)
    video = opt("--video")
    if video:
        sys.path.insert(0, os.path.join(HERE, "review"))
        import voiceover as VO
        st = VO.load(video)
        takes = [t for t in st.get("takes") or [] if os.path.exists(t.get("file", ""))]
        if takes:
            st = dict(st, takes=takes, video=final, vdur=VO.probe(final)[0])
            graph, _ = VO.build_graph(st, True)
            mixed = os.path.join(tmp, "vo.m4a")
            cmd = ["ffmpeg", "-v", "error", "-y", "-i", final]
            for t in takes:
                cmd += ["-i", t["file"]]
            subprocess.run(cmd + ["-filter_complex", graph, "-map", "[out]", "-c:a", "aac", "-b:a", "192k", "-t", "%.3f" % st["vdur"], mixed], check=True)
            final = mixed
    os.replace(final, out)
    print(json.dumps({"ok": True, "seconds": round(length, 3), "mic": bool(mic), "cues": len(cues), "inserts": len(snd), "missing": []}))


if __name__ == "__main__":
    main()
