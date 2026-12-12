"""Glowing "coming soon" marks on the timeline while the AI works: the user sees WHERE a picture, text, clip or sound
will land before it is ready. The AI adds a mark before slow work; the mark goes when the real item lands there, or when
the AI's request ends.

  python3 review/pending.py add "<video>" photo|text|sound|fx|captions <from> <to> "<what, 2-4 words>"   (seconds as the app shows)
  python3 review/pending.py clear "<video>"
"""
import json
import os
import re
import sys
import time

HERE = os.path.dirname(os.path.abspath(__file__))
FILE = os.path.join(HERE, "data", "_pending.json")
LAYERS = ("photo", "text", "sound", "fx", "captions")


def read():
    try:
        with open(FILE, encoding="utf-8") as f:
            d = json.load(f)
        return d if isinstance(d, dict) else {}
    except (OSError, ValueError):
        return {}


def write(d):
    os.makedirs(os.path.dirname(FILE), exist_ok=True)
    tmp = FILE + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(d, f, ensure_ascii=False)
    os.replace(tmp, FILE)


def marks(video):
    """The marks for one video, older than 30 minutes dropped (a request that died)."""
    now = time.time()
    return [m for m in read().get(video, []) if now - m.get("at", 0) < 1800]


def add(video, layer, a, b, label):
    if layer not in LAYERS:
        raise ValueError("layer must be photo, text, sound, fx or captions")
    a, b = float(a), float(b)
    if b <= a:
        b = a + 2.0
    d = read()
    items = [m for m in d.get(video, []) if time.time() - m.get("at", 0) < 1800
             and not (m.get("auto") and m.get("layer") == layer)]       # the AI's own mark replaces the app's guess
    items.append({"layer": layer, "a": round(a, 2), "b": round(b, 2), "label": " ".join(str(label).split())[:40], "at": time.time()})
    d[video] = items[-30:]
    write(d)


# words in a request -> the row it will land on, and the mark's label (English, Spanish)
WORDS = [
    ("photo", r"\b(photos?|pictures?|pics?|images?|clips?|b-?roll|overlays?|fotos?|im[aá]gen(es)?|videos? encima)\b", ("Picture", "Imagen")),
    ("text", r"\b(titles?|texts?|words? on|name card|t[ií]tulos?|textos?|letreros?)\b", ("Text", "Texto")),
    ("sound", r"\b(sounds?|sfx|music|songs?|whoosh|sonidos?|m[uú]sica|canci[oó]n|efectos? de sonido)\b", ("Sound", "Sonido")),
    ("fx", r"\b(zooms?|shakes?|effects?|tints?|glitch|flash|blur|transitions?|efectos?|acercamientos?|temblor|transici[oó]n(es)?)\b", ("Effect", "Efecto")),
    ("captions", r"\b(captions?|subtitles?|subt[ií]tulos?)\b", ("Captions", "Subtítulos")),
]


def when(text, here):
    """A time they named ("at 5 seconds", "0:12", "en el segundo 5"), else where the playhead is."""
    m = re.search(r"\b(\d{1,2}):(\d{2})\b", text)
    if m:
        return int(m.group(1)) * 60 + int(m.group(2))
    m = re.search(r"(?:at|en el|al|a los|segundo)\s+(\d+(?:\.\d+)?)\s*(?:s\b|sec|seconds?|segundos?)?", text, re.I)
    if m:
        return float(m.group(1))
    return max(0.0, float(here or 0))


def guess(video, text, here=0.0, es=False):
    """The app's own instant marks, the moment the request is sent: one per row the words point at.
    Sound effects count as a sound, not an effect. Returns the rows marked."""
    low = " " + str(text).lower() + " "
    got = []
    for layer, pat, names in WORDS:
        if layer == "fx" and not re.search(WORDS[3][1], re.sub(r"(sound effects?|efectos? de sonido)", "", low)):
            continue
        if re.search(pat, low, re.I) and layer not in got:
            got.append(layer)
    if not got:
        return []
    t = when(low, here)
    d = read()
    items = [m for m in d.get(video, []) if time.time() - m.get("at", 0) < 1800 and not m.get("auto")]
    for layer in got:
        label = dict((w[0], w[2]) for w in WORDS)[layer][1 if es else 0]
        a, b = (0.0, max(t, 0) + 6.0) if layer == "captions" else (t, t + 3.0)
        items.append({"layer": layer, "a": round(a, 2), "b": round(b, 2), "label": label, "at": time.time(), "auto": True})
    d[video] = items[-30:]
    write(d)
    return got


def drop_auto(video):
    d = read()
    d[video] = [m for m in d.get(video, []) if not m.get("auto")]
    write(d)


def clear(video=None):
    d = read()
    if video is None:
        d = {}
    else:
        d.pop(video, None)
    write(d)


def main(argv):
    try:
        if argv[:1] == ["add"] and len(argv) == 6:
            add(argv[1], argv[2], argv[3], argv[4], argv[5])
            print("ok: the glowing mark is on their timeline. It goes by itself when your item lands or your turn ends.")
            return 0
        if argv[:1] == ["clear"] and len(argv) == 2:
            clear(argv[1])
            print("ok")
            return 0
    except (ValueError, OSError) as e:
        print("NOT DONE: %s" % e)
        return 1
    print(__doc__)
    return 2


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
