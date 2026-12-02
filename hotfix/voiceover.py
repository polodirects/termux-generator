"""Voice-over for a video: takes of a voice recording laid on the video, cut, trimmed, moved, louder or softer, cleaned,
with the video's own sound kept, muted or ducked (lowered while the voice talks). Nothing is ever changed in the
recordings themselves: every edit is a note in work/<project>/voiceover.json and the sound is built when you mix
(the picture is copied, so a mix takes seconds, not minutes). Every edit can be undone and redone.

usage: python3 voiceover.py <command> <project> ...      (all times in seconds; take times = the recording's own clock)
  add <project> <video> <audio> [--name N] [--at S]   put a recording on the video, starting at S (default 0)
  list <project>                                      takes, where they play, what is cut, how the original sound is
  cut <project> <take> <from> <to>                    remove that part of the take; the rest closes up
  trim <project> <take> <in> <out>                    keep only in..out of the take
  autotrim <project> <take> [--gap S]                 cut the silence at both ends (and pauses longer than --gap S)
  split <project> <take> <t>                          make two takes at t, so each can be moved on its own
  move <project> <take> <S>                           the take starts S seconds into the video (nudge: use + or -)
  gain <project> <take> <dB>                          louder (+) or softer (-)
  fade <project> <take> <S>                           fade in and out of S seconds
  clean <project> <take> on|off                       less hiss and an even loudness
  delete <project> <take>                             remove the take from the video (the recording file stays)
  rename <project> <take> <name>
  original <project> keep|mute|duck [--from A --to B] the video's own sound: whole video, or only A..B
  duck <project> <dB>                                 how much the original drops under the voice (default -14)
  undo <project> | redo <project>
  mix <project> [out]                                 build the video with the voice-over; prints the file
Sandbox-tested only; not run on the phone yet (UNTESTED there)."""
import json
import os
import re
import subprocess
import sys

sys.dont_write_bytecode = True
HERE = os.path.dirname(os.path.abspath(__file__))
sys.path[:0] = [HERE, os.path.dirname(HERE)]
import config  # noqa: E402

KEEP_HISTORY = 40


class Fail(Exception):
    pass


def work_dir(project):
    d = os.path.join(config.HOME, "work", project)
    os.makedirs(d, exist_ok=True)
    return d


def state_file(project):
    return os.path.join(work_dir(project), "voiceover.json")


def load(project):
    try:
        with open(state_file(project)) as f:
            return json.load(f)
    except (OSError, ValueError):
        return {"video": None, "vdur": 0, "takes": [], "next": 1,
                "original": {"mode": "keep", "ranges": [], "duck_db": -14.0}, "undo": [], "redo": []}


def save(project, st):
    tmp = state_file(project) + ".tmp"
    with open(tmp, "w") as f:
        json.dump(st, f)
    os.replace(tmp, state_file(project))


def _snap(st):
    return json.dumps({k: st[k] for k in ("video", "vdur", "takes", "next", "original")})


def checkpoint(st):
    """Call before every change: the state as it is now becomes what Undo goes back to."""
    st["undo"].append(_snap(st))
    del st["undo"][:-KEEP_HISTORY]
    st["redo"] = []


def _restore(st, snap):
    st.update(json.loads(snap))


def probe(path):
    out = subprocess.run(["ffprobe", "-v", "error", "-show_entries", "stream=codec_type:format=duration",
                          "-of", "json", path], capture_output=True, text=True)
    if out.returncode:
        raise Fail("I can't read that file.")
    d = json.loads(out.stdout)
    return float(d["format"]["duration"]), any(s.get("codec_type") == "audio" for s in d.get("streams", []))


def find(st, ref):
    """A take by its number (1, 2 ...) or by its name."""
    for t in st["takes"]:
        if str(t["id"]) == str(ref) or t["name"].lower() == str(ref).lower():
            return t
    raise Fail("There is no voice-over take '%s'." % ref)


def pieces(t):
    """The parts of the recording that play, in order: trim_in..trim_out minus the cuts."""
    a, b = t["trim_in"], t["trim_out"]
    cuts = sorted([max(a, c[0]), min(b, c[1])] for c in t["cuts"] if c[1] > a and c[0] < b)
    out, at = [], a
    for c0, c1 in cuts:
        if c0 > at:
            out.append([at, c0])
        at = max(at, c1)
    if b > at:
        out.append([at, b])
    return [p for p in out if p[1] - p[0] > 0.02]


def length(t):
    return sum(p[1] - p[0] for p in pieces(t))


def interval(t):
    return t["start"], t["start"] + length(t)


# ---------------------------------------------------------------- editing

def cmd_add(project, video, audio, name=None, at=0.0):
    st = load(project)
    vdur, _ = probe(video)
    adur, has_audio = probe(audio)
    if not has_audio:
        raise Fail("That file has no sound.")
    checkpoint(st)
    st["video"], st["vdur"] = video, vdur
    n = st["next"]
    st["next"] = n + 1
    st["takes"].append({"id": n, "name": name or "Voice-over %d" % n, "file": audio, "dur": adur, "start": float(at),
                        "trim_in": 0.0, "trim_out": adur, "cuts": [], "gain": 0.0, "fade": 0.0, "clean": False})
    save(project, st)
    return "Added '%s' (%s). It plays from %s." % (st["takes"][-1]["name"], clock(adur), clock(float(at)))


def cmd_cut(project, ref, a, b):
    st = load(project)
    t = find(st, ref)
    a, b = sorted((float(a), float(b)))
    a, b = max(a, t["trim_in"]), min(b, t["trim_out"])
    if b - a < 0.02:
        raise Fail("That part is outside the take.")
    checkpoint(st)
    t["cuts"].append([a, b])
    save(project, st)
    return "Cut %s to %s of '%s'. It is now %s long." % (clock(a), clock(b), t["name"], clock(length(t)))


def cmd_trim(project, ref, a, b):
    st = load(project)
    t = find(st, ref)
    a, b = sorted((float(a), float(b)))
    a, b = max(0.0, a), min(t["dur"], b)
    if b - a < 0.05:
        raise Fail("That is too short to keep.")
    checkpoint(st)
    t["trim_in"], t["trim_out"] = a, b
    save(project, st)
    return "'%s' now plays %s to %s of the recording." % (t["name"], clock(a), clock(b))


def silences(path, a, b, noise_db=-35.0, min_len=0.35):
    """[start, end] of the quiet parts of path between a and b (recording time)."""
    r = subprocess.run(["ffmpeg", "-hide_banner", "-nostats", "-ss", str(a), "-t", str(b - a), "-i", path, "-vn",
                        "-af", "silencedetect=noise=%gdB:d=%g" % (noise_db, min_len), "-f", "null", "-"],
                       capture_output=True, text=True)
    starts = [float(x) + a for x in re.findall(r"silence_start: (-?[\d.]+)", r.stderr)]
    ends = [float(x) + a for x in re.findall(r"silence_end: (-?[\d.]+)", r.stderr)]
    out = []
    for i, s in enumerate(starts):
        out.append([max(a, s), ends[i] if i < len(ends) else b])
    return out


def cmd_autotrim(project, ref, gap=None):
    st = load(project)
    t = find(st, ref)
    sil = silences(t["file"], t["trim_in"], t["trim_out"])
    if not sil:
        return "Nothing to cut: no quiet parts found in '%s'." % t["name"]
    checkpoint(st)
    keep = 0.15                                   # a little air stays at the edges of every cut
    a, b = t["trim_in"], t["trim_out"]
    if sil[0][0] <= a + 0.05:
        t["trim_in"] = max(a, sil[0][1] - keep)
    if sil[-1][1] >= b - 0.05:
        t["trim_out"] = min(b, sil[-1][0] + keep)
        sil = sil[:-1] if sil[-1][0] > t["trim_in"] else sil
    n = 0
    if gap:
        for s0, s1 in sil:
            if s0 > t["trim_in"] and s1 < t["trim_out"] and s1 - s0 > float(gap):
                t["cuts"].append([s0 + keep, s1 - keep])
                n += 1
    save(project, st)
    return "Trimmed the quiet at the ends of '%s'%s. It is now %s long." % (
        t["name"], (" and %d long pauses" % n) if n else "", clock(length(t)))


def cmd_split(project, ref, at):
    st = load(project)
    t = find(st, ref)
    at = float(at)
    if not (t["trim_in"] + 0.1 < at < t["trim_out"] - 0.1):
        raise Fail("Pick a moment inside the take.")
    checkpoint(st)
    first = pieces({**t, "trim_out": at})
    lead = sum(p[1] - p[0] for p in first)
    n = st["next"]
    st["next"] = n + 1
    second = {**t, "id": n, "name": t["name"] + " (2)", "trim_in": at, "start": t["start"] + lead, "cuts": [list(c) for c in t["cuts"]]}
    t["trim_out"] = at
    st["takes"].append(second)
    save(project, st)
    return "Split '%s' in two. The second part plays right after the first." % t["name"]


def cmd_move(project, ref, to):
    st = load(project)
    t = find(st, ref)
    to = str(to)
    new = t["start"] + float(to) if to[0] in "+-" else float(to)
    checkpoint(st)
    t["start"] = max(0.0, new)
    save(project, st)
    return "'%s' now starts at %s of the video." % (t["name"], clock(t["start"]))


def cmd_gain(project, ref, db):
    st = load(project)
    t = find(st, ref)
    checkpoint(st)
    t["gain"] = max(-30.0, min(20.0, float(db)))
    save(project, st)
    return "'%s' volume is now %+g dB." % (t["name"], t["gain"])


def cmd_fade(project, ref, secs):
    st = load(project)
    t = find(st, ref)
    checkpoint(st)
    t["fade"] = max(0.0, min(5.0, float(secs)))
    save(project, st)
    return "'%s' fades in and out over %g seconds." % (t["name"], t["fade"])


def cmd_clean(project, ref, on):
    st = load(project)
    t = find(st, ref)
    checkpoint(st)
    t["clean"] = on.lower() in ("on", "yes", "true", "1")
    save(project, st)
    return "Cleaning is %s for '%s'." % ("on" if t["clean"] else "off", t["name"])


def cmd_delete(project, ref):
    st = load(project)
    t = find(st, ref)
    checkpoint(st)
    st["takes"] = [x for x in st["takes"] if x is not t]
    save(project, st)
    return "Removed '%s' from the video. Your recording file is untouched." % t["name"]


def cmd_rename(project, ref, name):
    st = load(project)
    t = find(st, ref)
    checkpoint(st)
    t["name"] = name
    save(project, st)
    return "Renamed to '%s'." % name


def cmd_original(project, mode, a=None, b=None):
    st = load(project)
    if mode not in ("keep", "mute", "duck"):
        raise Fail("The original sound can be kept, muted or ducked.")
    checkpoint(st)
    o = st["original"]
    if a is None:
        o["mode"], o["ranges"] = mode, []
        save(project, st)
        return {"keep": "The video's own sound stays as it is.", "mute": "The video's own sound is muted everywhere.",
                "duck": "The video's own sound drops while the voice-over talks."}[mode]
    a, b = sorted((float(a), float(b)))
    o["ranges"] = [r for r in o["ranges"] if r[1] <= a or r[0] >= b]          # the newest word wins over the same stretch
    if mode != "keep":
        o["ranges"].append([a, b, mode])
    save(project, st)
    return "From %s to %s the video's own sound is %s." % (clock(a), clock(b), {"keep": "kept", "mute": "muted", "duck": "ducked"}[mode])


def cmd_duck(project, db):
    st = load(project)
    checkpoint(st)
    st["original"]["duck_db"] = max(-40.0, min(0.0, -abs(float(db))))
    save(project, st)
    return "The original drops %g dB under the voice." % -st["original"]["duck_db"]


def cmd_undo(project):
    st = load(project)
    if not st["undo"]:
        return "Nothing to undo."
    st["redo"].append(_snap(st))
    _restore(st, st["undo"].pop())
    save(project, st)
    return "Undone."


def cmd_redo(project):
    st = load(project)
    if not st["redo"]:
        return "Nothing to redo."
    st["undo"].append(_snap(st))
    _restore(st, st["redo"].pop())
    save(project, st)
    return "Redone."


def clock(s):
    s = max(0.0, float(s))
    return "%d:%04.1f" % (int(s // 60), s % 60)


def cmd_list(project):
    st = load(project)
    if not st["takes"]:
        return "No voice-over yet."
    o = st["original"]
    lines = []
    for t in st["takes"]:
        a, b = interval(t)
        bits = ["plays %s-%s" % (clock(a), clock(b))]
        if t["cuts"]:
            bits.append("%d cut%s" % (len(t["cuts"]), "" if len(t["cuts"]) == 1 else "s"))
        if t["gain"]:
            bits.append("%+g dB" % t["gain"])
        if t["fade"]:
            bits.append("fade %gs" % t["fade"])
        if t["clean"]:
            bits.append("clean")
        lines.append("%s. %s: %s" % (t["id"], t["name"], ", ".join(bits)))
    lines.append("Original sound: %s%s" % (o["mode"], "".join(", %s %s-%s" % (r[2], clock(r[0]), clock(r[1])) for r in o["ranges"])))
    return "\n".join(lines)


# ---------------------------------------------------------------- mixing

def _modes(st):
    """Stretches of the video, in order, with what the original sound does: [from, to, 'keep'|'mute'|'duck']."""
    o, vdur = st["original"], st["vdur"]
    voice = []
    for t in st["takes"]:
        a, b = interval(t)
        voice.append([a, min(b, vdur)])
    out = []
    if o["mode"] == "mute":
        out.append([0.0, vdur, "mute"])
    elif o["mode"] == "duck":
        out += [[a, b, "duck"] for a, b in voice if b > a]
    for r in o["ranges"]:
        out.append([r[0], r[1], r[2] if r[2] != "duck" else "duck"])
    return out


def _afilters(t, k):
    """The filter chain that turns input k into this take's sound on the video's clock."""
    ps = pieces(t)
    if not ps:
        return None
    parts, names = [], []
    for i, (a, b) in enumerate(ps):
        parts.append("[%d:a]atrim=%.3f:%.3f,asetpts=PTS-STARTPTS[p%d_%d]" % (k, a, b, k, i))
        names.append("[p%d_%d]" % (k, i))
    chain = ["aformat=sample_rates=48000:channel_layouts=stereo"]
    if len(ps) > 1:
        parts.append("%sconcat=n=%d:v=0:a=1[c%d]" % ("".join(names), len(ps), k))
        src = "[c%d]" % k
    else:
        src = names[0]
    if t["clean"]:
        chain += ["highpass=f=80", "afftdn=nf=-25", "loudnorm=I=-16:TP=-1.5:LRA=11"]
    if t["gain"]:
        chain.append("volume=%gdB" % t["gain"])
    ln = length(t)
    f = min(t["fade"], ln / 2)
    if f > 0:
        chain += ["afade=t=in:d=%.3f" % f, "afade=t=out:st=%.3f:d=%.3f" % (ln - f, f)]
    if t["clean"] and t["gain"] == 0:
        pass
    chain.append("adelay=%d|%d" % (round(t["start"] * 1000), round(t["start"] * 1000)))
    parts.append("%s%s[v%d]" % (src, ",".join(chain) + ("," if False else ""), k))
    return ";".join(parts)


def build_graph(st, has_orig_audio):
    takes = [(k + 1, t) for k, t in enumerate(st["takes"]) if pieces(t)]
    g = []
    orig = ["aformat=sample_rates=48000:channel_layouts=stereo"]
    for a, b, mode in _modes(st):
        if b <= a:
            continue
        v = "0" if mode == "mute" else "%gdB" % st["original"]["duck_db"]
        orig.append("volume=%s:enable='between(t,%.3f,%.3f)'" % (v, a, b))
    src = "[0:a]" if has_orig_audio else "[oa]"
    if not has_orig_audio:
        g.append("anullsrc=r=48000:cl=stereo[oa]")
    g.append("%s%s[orig]" % (src, ",".join(orig)))
    labels = ["[orig]"]
    for k, t in takes:
        g.append(_afilters(t, k))
        labels.append("[v%d]" % k)
    g.append("%samix=inputs=%d:normalize=0:duration=first:dropout_transition=0,alimiter=limit=0.95[out]" % ("".join(labels), len(labels)))
    return ";".join(g), [k for k, _ in takes]


def cmd_mix(project, out=None):
    st = load(project)
    if not st["video"] or not os.path.exists(st["video"]):
        raise Fail("The video is gone, so I can't mix.")
    if not st["takes"]:
        raise Fail("There is no voice-over to mix yet.")
    for t in st["takes"]:
        if not os.path.exists(t["file"]):
            raise Fail("The recording '%s' is gone." % t["name"])
    _, has_audio = probe(st["video"])
    graph, used = build_graph(st, has_audio)
    if not out:
        base = os.path.splitext(os.path.basename(st["video"]))[0]
        out = os.path.join(config.MOVIES, base + " voice-over.mp4")
    os.makedirs(os.path.dirname(out) or ".", exist_ok=True)
    cmd = ["ffmpeg", "-v", "error", "-y", "-i", st["video"]]
    for t in st["takes"]:
        cmd += ["-i", t["file"]]
    cmd += ["-filter_complex", graph, "-map", "0:v:0", "-map", "[out]", "-c:v", "copy", "-c:a", "aac", "-b:a", "192k",
            "-t", "%.3f" % st["vdur"], "-movflags", "+faststart", out]
    r = subprocess.run(cmd, capture_output=True, text=True)
    if r.returncode or not os.path.exists(out):
        raise Fail("I couldn't put the voice-over on the video.\n" + r.stderr[-400:])
    return out


# ---------------------------------------------------------------- what the panel shows

def peaks(path, n=180):
    """n loudness bars (0-100) across a recording; the panel draws them as the waveform."""
    from array import array
    r = subprocess.run(["ffmpeg", "-v", "error", "-i", path, "-vn", "-ac", "1", "-ar", "4000", "-f", "s16le", "-"],
                       capture_output=True)
    a = array("h")
    a.frombytes(r.stdout[:len(r.stdout) // 2 * 2])
    if not a:
        return [0] * n
    step = max(1, len(a) // n)
    bars = [max(abs(x) for x in a[i:i + step]) for i in range(0, step * n, step) if a[i:i + step]]
    top = max(bars) or 1
    return [round(100 * b / top) for b in bars]


def _peaks_cached(project, t):
    f = os.path.join(work_dir(project), "vo-peaks.json")
    try:
        with open(f) as fh:
            cache = json.load(fh)
    except (OSError, ValueError):
        cache = {}
    try:
        stamp = "%s|%d" % (t["file"], os.path.getmtime(t["file"]))
    except OSError:
        return []
    if stamp not in cache:
        cache = {stamp: peaks(t["file"])}
        with open(f, "w") as fh:
            json.dump(cache, fh)
    return cache[stamp]


def ui_state(project):
    """Everything the Voice-over screen draws, for one video."""
    st = load(project)
    takes = []
    for t in st["takes"]:
        a, b = interval(t)
        takes.append({"id": t["id"], "name": t["name"], "dur": t["dur"], "start": t["start"], "end": b, "length": length(t),
                      "trim_in": t["trim_in"], "trim_out": t["trim_out"], "cuts": t["cuts"], "gain": t["gain"],
                      "fade": t["fade"], "clean": t["clean"], "missing": not os.path.exists(t["file"]),
                      "peaks": _peaks_cached(project, t)})
    return {"video": st["video"], "vdur": st["vdur"], "takes": takes, "original": st["original"],
            "can_undo": bool(st["undo"]), "can_redo": bool(st["redo"])}


def run_op(project, op, a):
    """One edit from the panel. Returns the sentence to show."""
    ops = {"cut": cmd_cut, "trim": cmd_trim, "autotrim": cmd_autotrim, "split": cmd_split, "move": cmd_move,
           "gain": cmd_gain, "fade": cmd_fade, "clean": cmd_clean, "delete": cmd_delete, "rename": cmd_rename,
           "original": cmd_original, "duck": cmd_duck, "undo": cmd_undo, "redo": cmd_redo}
    if op == "add":
        return cmd_add(project, *a)
    if op not in ops:
        raise Fail("I don't know that edit.")
    return ops[op](project, *a)


def main(argv):
    if len(argv) < 3:
        print(__doc__)
        return 2
    cmd, project, a = argv[1], argv[2], argv[3:]

    def opt(name, default=None):
        if name in a:
            i = a.index(name)
            v = a[i + 1]
            del a[i:i + 2]
            return v
        return default
    try:
        if cmd == "add":
            name, at = opt("--name"), float(opt("--at", "0"))
            msg = cmd_add(project, a[0], a[1], name, at)
        elif cmd == "list":
            msg = cmd_list(project)
        elif cmd == "cut":
            msg = cmd_cut(project, a[0], a[1], a[2])
        elif cmd == "trim":
            msg = cmd_trim(project, a[0], a[1], a[2])
        elif cmd == "autotrim":
            msg = cmd_autotrim(project, a[0], opt("--gap"))
        elif cmd == "split":
            msg = cmd_split(project, a[0], a[1])
        elif cmd == "move":
            msg = cmd_move(project, a[0], a[1])
        elif cmd == "gain":
            msg = cmd_gain(project, a[0], a[1])
        elif cmd == "fade":
            msg = cmd_fade(project, a[0], a[1])
        elif cmd == "clean":
            msg = cmd_clean(project, a[0], a[1])
        elif cmd == "delete":
            msg = cmd_delete(project, a[0])
        elif cmd == "rename":
            msg = cmd_rename(project, a[0], " ".join(a[1:]))
        elif cmd == "original":
            f, t = opt("--from"), opt("--to")
            msg = cmd_original(project, a[0], f, t)
        elif cmd == "duck":
            msg = cmd_duck(project, a[0])
        elif cmd == "undo":
            msg = cmd_undo(project)
        elif cmd == "redo":
            msg = cmd_redo(project)
        elif cmd == "mix":
            msg = "Done: " + cmd_mix(project, a[0] if a else None)
        else:
            print(__doc__)
            return 2
    except Fail as e:
        print("NOT DONE: %s" % e)
        return 1
    except (IndexError, ValueError):
        print("NOT DONE: the command is missing something.\n" + __doc__)
        return 2
    print(msg)
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
