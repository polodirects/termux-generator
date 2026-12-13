"""Makes captions for picked parts of a video, with no AI: only those parts are transcribed (a transcript that is there
already is used again), then saved as one Undo step. Used by the app's prompt bar and by item.py caption."""
import json
import os
import subprocess
import sys
import threading

HERE = os.path.dirname(os.path.abspath(__file__))
KIT = os.path.dirname(HERE)
sys.path[:0] = [HERE, KIT]

import config  # noqa: E402
import edit  # noqa: E402
import clipcaps as CLIP  # noqa: E402
import kit  # noqa: E402
import memguard  # noqa: E402   (was missing: captions that need the speech tool crashed with a NameError)
from livejob import jobs  # noqa: E402

HAND = edit.HAND
TOOLPY = config.VPY if os.path.exists(config.VPY) else sys.executable
RUNNING = {}                                              # rid -> {"proc", "stop"}: the jobs of this app
ONE = threading.Lock()                                    # one transcription at a time (memory)
NAMES = {"en": ("English", "inglés"), "es": ("Spanish", "español")}


class No(Exception):
    def __init__(self, en, es):
        super().__init__(en)
        self.es = es


def sound_of(work):
    """The file whose sound is heard in the video. With a separate mic it is the mic, never the camera."""
    mic = os.path.join(work, "mic_on_video.wav")
    if os.path.isfile(mic):
        return mic
    synced = os.path.isfile(os.path.join(work, "sync.json"))
    if synced and os.path.isfile(os.path.join(work, "audio.wav")):
        return os.path.join(work, "audio.wav")
    source = (jobs.read(os.path.join(work, "cuts.json"), {}) or {}).get("source")
    if synced or not source or not os.path.isfile(source):
        raise No("I can't find this video's sound.", "No encuentro el sonido de este video.")
    return source


def words_for(work, ranges, job):
    """(words on the recording's times covering the ranges, the language heard)."""
    full = jobs.read(os.path.join(work, "words.json"))
    if full:
        return full, ""
    path = os.path.join(work, "clipwords.json")
    have = jobs.read(path) or {"done": [], "words": [], "lang": ""}
    pad = float(kit.STYLE["clip_captions"]["pad_seconds"])
    todo = [r for a, b in ranges for r in HAND.minus([[a, b]], have["done"]) if r[1] - r[0] > 0.1]
    if not todo:
        return have["words"], have.get("lang", "")
    sound, folder = sound_of(work), os.path.join(work, "clipsound")
    os.makedirs(folder, exist_ok=True)
    parts = []
    try:
        for n, (a, b) in enumerate(todo):
            wav, at = os.path.join(folder, "%s-%d.wav" % (job["rid"], n)), max(0.0, a - pad)
            r = subprocess.run(["ffmpeg", "-nostdin", "-v", "error", "-y", "-threads", "2", "-ss", "%.3f" % at, "-i", sound,
                                "-t", "%.3f" % (b + pad - at), "-vn", "-ac", "1", "-ar", "16000", wav], capture_output=True, text=True)
            if r.returncode:
                print(r.stderr[-300:])
                raise No("I couldn't read the sound of that part.", "No pude leer el sonido de esa parte.")
            parts.append([wav, at])
        ask, out = os.path.join(folder, job["rid"] + ".json"), os.path.join(folder, job["rid"] + ".words.json")
        jobs.write(ask, {"parts": parts})
        parts += [[ask, 0], [out, 0]]
        if job.get("stop"):
            raise No("Cancelled.", "Cancelado.")
        job["proc"] = subprocess.Popen([TOOLPY, "-B", os.path.join(KIT, "clipcaps.py"), "listen", ask, out], cwd=KIT,
                                       stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True,
                                       env=dict(os.environ, PD_JOB_CHILD="1"))
        said = job["proc"].communicate()[0]
        heard = jobs.read(out)
        if job.get("stop"):
            raise No("Cancelled.", "Cancelado.")
        if job["proc"].returncode == memguard.GAVE_UP:
            raise No(memguard.TEXT["failed"]["en"], memguard.TEXT["failed"]["es"])
        if job["proc"].returncode or heard is None:
            print(said[-600:])
            raise No("The speech tool couldn't run. Try again.", "La herramienta de voz no pudo funcionar. Intenta otra vez.")
    finally:
        for p, _ in parts:
            if os.path.isfile(p):
                os.remove(p)
    for a, b in todo:
        have["words"] = [w for w in have["words"] if not a <= (w["start"] + w["end"]) / 2 < b]
        have["words"] += [w for w in heard["words"] if a <= (w["start"] + w["end"]) / 2 < b]
        have["done"] = HAND.merge(have["done"] + [[a, b]])
    have["words"].sort(key=lambda w: w["start"])
    have["lang"] = heard["lang"] or have.get("lang", "")
    jobs.write(path, have)
    return have["words"], heard["lang"]


def saved_for(work, keep, a, b):
    """Captions already saved for this video that play in [a, b] of the recording, moved onto the recording's times."""
    data = jobs.read(HAND.files(work)["captions"])
    out = []
    for c in HAND.captions_in(data) if data else []:
        s, e = HAND.to_source(keep, float(c["start"])), HAND.to_source(keep, float(c["end"]), True)
        if a <= (s + e) / 2 < b and e > s:
            out.append(dict({k: c[k] for k in ("color", "scale", "look", "lines") if k in c}, id=os.urandom(4).hex(), a=round(s, 3), b=round(e, 3), words=[]))
    return out


def prepare(work, ranges, job):
    """What turning captions on for these ranges adds: ([(a, b, new captions)], language). Slow when words are needed."""
    duration = float((jobs.read(os.path.join(work, "cuts.json"), {}) or {}).get("duration") or 0)
    keep, data = edit.kept(work, duration), CLIP.read(work)
    ready, need = [], []
    for a, b in ranges:
        mine = [c for c in data["captions"] if a <= (c["a"] + c["b"]) / 2 < b]
        if mine and CLIP.covered(data, a, b) >= b - a - 0.05:    # switched off before: theirs come back, edits and all
            ready.append((a, b, []))
            continue
        saved = saved_for(work, keep, a, b)
        if saved:
            ready.append((a, b, saved))
        else:
            need.append((a, b))
    lang = ""
    if need:
        words, lang = words_for(work, need, job)
        ready += [(a, b, CLIP.make(words, a, b)) for a, b in need]
    return ready, lang


def save(work, made, on):
    """One Undo step. Returns how many captions play in those parts."""
    count = []

    def change():
        data = CLIP.read(work)
        for a, b, new in made:
            if new:
                data["captions"] = [c for c in data["captions"] if not a <= (c["a"] + c["b"]) / 2 < b] + new
            CLIP.set_range(data, a, b, on)
            count.append(sum(1 for c in data["captions"] if c["b"] > a and c["a"] < b))
        data["captions"].sort(key=lambda c: c["a"])
        CLIP.write(work, data)

    HAND.record(work, change)
    return sum(count)


def done_words(count, lang, label, es):
    heard = NAMES.get(lang, (lang, lang))[1 if es else 0] if lang else ""
    if es:
        return "Listo: subtítulos en %s (%d%s)." % (label, count, ", en " + heard if heard else "")
    return "Done: captions on %s (%d caption%s%s)." % (label, count, "" if count == 1 else "s", ", " + heard if heard else "")


def run(work, ranges, label, es, job):
    """Everything for "captions on". Returns the one-line answer; No(sentence) when there is nothing to show."""
    with ONE:
        made, lang = prepare(work, ranges, job)
        data = CLIP.read(work)
        if not any(new or any(a <= (c["a"] + c["b"]) / 2 < b for c in data["captions"]) for a, b, new in made):
            raise No("I couldn't hear any talking in %s." % label, "No escuché a nadie hablando en %s." % label)
        return made, lang


def start(rid, work_, finish):
    """Runs work_(job) in the background; finish(result or None, No or None) is called at the end."""
    job = RUNNING[rid] = {"rid": "".join(c for c in rid if c.isalnum()) or "job", "proc": None, "stop": False}

    def go():
        result = why = None
        try:
            result = work_(job)
        except No as e:
            why = e
        except Exception as e:
            print("captions:", type(e).__name__, e)
            why = No("The captions couldn't be made. Try again.", "No se pudieron hacer los subtítulos. Intenta otra vez.")
        try:
            if not job["stop"]:
                finish(result, why)
        finally:
            RUNNING.pop(rid, None)
    threading.Thread(target=go, daemon=True).start()


def alive(rid):
    return rid in RUNNING


def stop(rid):
    job = RUNNING.get(rid)
    if job:
        job["stop"] = True
        if job["proc"] and job["proc"].poll() is None:
            job["proc"].kill()


def target(work, ref, es):
    """(recording ranges, what to call them): the picked clip, or with nothing picked every part of the video."""
    import item
    if str(ref).startswith("clip:"):
        it = item.find(item.look(work) or {}, ref)
        if not it:
            raise No("That clip just changed. Pick it again.", "Esa parte cambió. Elígela otra vez.")
        a, b = (float(x) for x in ref.split(":")[1:3])
        return [[a, b]], ("la parte %s" if es else "clip %s") % it["name"].split()[-1]
    duration = float((jobs.read(os.path.join(work, "cuts.json"), {}) or {}).get("duration") or 0)
    ranges = HAND.merge(edit.kept(work, duration))
    if not ranges:
        raise No("This video has no clips yet.", "Este video todavía no tiene partes.")
    return ranges, "todo el video" if es else "the whole video"


def apply(work, ref, ranges, on, made, lang, label, es):
    """Saves it. Returns (one-line answer, what the app flashes)."""
    import item
    made = made if on else [(a, b, []) for a, b in ranges]
    count = save(work, made, on)
    HAND.tag(work, "%s captions on %s" % ("added" if on else "turned off", label))
    view = item.look(work) or {}
    piece = item.find(view, ref) if str(ref).startswith("clip:") else None
    first = next((c for c in view.get("captions") or []), None)
    start_, end = (piece["start"], piece["end"]) if piece else (first["start"], first["end"]) if first else (0.0, 1.5)
    mark = {"ref": piece["ref"] if piece else None, "layer": "captions", "start": start_, "end": min(end, start_ + 4), "removed": False,
            "was": [start_, end]}
    if on:
        return done_words(count, lang, label, es), mark
    return ("Listo: quité los subtítulos de %s." if es else "Done: captions off on %s.") % label, mark


def style_clip(work, ref, look, job):
    """Captions on one clip with their own look (made first when the clip has none). Returns (answer, what to flash)."""
    import item
    ranges, label = target(work, ref, False)
    data = CLIP.read(work)
    a, b = ranges[0]
    have = CLIP.covered(data, a, b, True) >= b - a - 0.05 and any(c["b"] > a and c["a"] < b for c in data["captions"])
    made = [(a, b, [])] if have else run(work, ranges, label, False, job)[0]
    count = []

    def change():
        data = CLIP.read(work)
        for x, y, new in made:
            if new:
                data["captions"] = [c for c in data["captions"] if not x <= (c["a"] + c["b"]) / 2 < y] + new
            CLIP.set_range(data, x, y, True)
        for c in data["captions"]:
            if c["b"] > a and c["a"] < b:
                c["look"] = dict(c.get("look") or {}, **look)
                if "color" in look:
                    c.pop("color", None)
                if "size" in look:
                    c.pop("scale", None)
                count.append(1)
        data["captions"].sort(key=lambda c: c["a"])
        CLIP.write(work, data)

    HAND.record(work, change)
    if not count:
        raise No("I couldn't hear any talking in %s." % label, "No escuché a nadie hablando en %s." % label)
    HAND.tag(work, "changed the look of the captions on %s" % label)
    piece = item.find(item.look(work) or {}, ref)
    mark = {"ref": ref, "layer": "captions", "start": piece["start"], "end": min(piece["end"], piece["start"] + 4), "removed": False, "was": [piece["start"], piece["end"]]}
    return "Done: new caption look on %s (%d captions)." % (label, len(count)), mark
