"""Glowing "coming soon" marks on the timeline while the AI works: the user sees WHERE a picture, text, clip or sound
will land before it is ready. The AI adds a mark before slow work; the mark goes when the real item lands there, or when
the AI's request ends.

  python3 review/pending.py add "<video>" photo|text|sound|fx|captions <from> <to> "<what, 2-4 words>"   (seconds as the app shows)
  python3 review/pending.py clear "<video>"
"""
import json
import os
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
    items = [m for m in d.get(video, []) if time.time() - m.get("at", 0) < 1800]
    items.append({"layer": layer, "a": round(a, 2), "b": round(b, 2), "label": " ".join(str(label).split())[:40], "at": time.time()})
    d[video] = items[-30:]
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
