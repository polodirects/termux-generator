"""Vertical reframe, no AI: where the person is in a wide recording, so a vertical video can be cut from it.
The preview and the export both read the list this makes, so what you see is what you get.

For the kept parts of the recording it finds (1) the picture inside the black bars, (2) where the shots change (a podcast
that cuts between two people), and (3) where the face is in each shot (the face finder the app already uses, OpenCV).

  crop_for(work, source, ranges)   ->  {"box": [x, y, w, h], "shots": [[from s, to s, cx], ...], "partial": bool}  or None
    box: the picture without the black bars, as fractions (0-1) of the frame, so any size of the same recording works
    cx : the face's middle as a fraction (0-1) of the frame's width
  python3 reframe.py <recording> <from-to> [<from-to> ...]       prints the list (for a test)
"""
import hashlib
import json
import os
import re
import subprocess
import sys
import time

sys.dont_write_bytecode = True

BUDGET = 25.0                    # seconds the face search may take on one call; the rest is finished on the next call
SCENE = 0.3                      # how different two pictures must be to count as a new shot (0-1)
MIN_SHOT = 0.35                  # shorter pieces are joined to the shot before them
WIDE = 1.25                      # the recording must be this much wider (picture shape) than the video to be cropped


def _run(cmd, timeout=60):
    return subprocess.run(cmd, capture_output=True, timeout=timeout)


def size_of(src):
    r = _run(["ffprobe", "-v", "error", "-select_streams", "v:0", "-show_entries", "stream=width,height:stream_side_data=rotation:stream_tags=rotate",
              "-of", "json", src], 30)
    st = ((json.loads(r.stdout or "{}").get("streams") or [{}])[0])
    w, h = int(st.get("width") or 0), int(st.get("height") or 0)
    rot = str((st.get("tags") or {}).get("rotate", "")) + " ".join(str(x.get("rotation", "")) for x in st.get("side_data_list") or [])
    if re.search(r"(^|\s|-)(90|270)(\s|$)", rot.strip()):
        w, h = h, w
    return w, h


def content_box(src, w, h, times):
    """The picture inside any black bars, as fractions [x, y, w, h] of the frame (median of a few looks)."""
    found = []
    for t in times:
        r = _run(["ffmpeg", "-nostdin", "-hide_banner", "-ss", "%.3f" % max(0, t), "-i", src, "-frames:v", "2", "-vf", "cropdetect=limit=32:round=2:reset=0",
                  "-an", "-f", "null", "-"], 30)
        m = re.findall(r"crop=(\d+):(\d+):(\d+):(\d+)", (r.stderr or b"").decode("utf-8", "ignore"))
        if m:
            found.append([int(v) for v in m[-1]])
    if not found:
        return [0.0, 0.0, 1.0, 1.0]
    med = [sorted(f[i] for f in found)[len(found) // 2] for i in range(4)]
    cw, ch, cx, cy = med
    if cw >= w * 0.97 and ch >= h * 0.97:
        return [0.0, 0.0, 1.0, 1.0]
    return [round(cx / w, 4), round(cy / h, 4), round(cw / w, 4), round(ch / h, 4)]


def shots_in(src, a, b):
    """Times (seconds in the recording) where the picture changes between a and b."""
    r = _run(["ffmpeg", "-nostdin", "-hide_banner", "-ss", "%.3f" % a, "-t", "%.3f" % (b - a), "-i", src, "-an",
              "-vf", "fps=6,scale=192:-2,select='gt(scene,%s)',showinfo" % SCENE, "-f", "null", "-"], 300)
    out = []
    for m in re.finditer(r"pts_time:([0-9.]+)", (r.stderr or b"").decode("utf-8", "ignore")):
        t = a + float(m.group(1))
        if a + MIN_SHOT < t < b - MIN_SHOT and (not out or t - out[-1] >= MIN_SHOT):
            out.append(round(t, 3))
    return out


def face_x(src, w, h, times, cascade):
    """The face's middle (fraction of the frame width) from a few looks at one shot, or None."""
    import numpy as np
    sw = 640
    sh = max(2, int(round(sw * h / float(w))) // 2 * 2)
    xs = []
    for t in times:
        r = _run(["ffmpeg", "-nostdin", "-v", "error", "-ss", "%.3f" % max(0, t), "-i", src, "-frames:v", "1",
                  "-vf", "scale=%d:%d,format=gray" % (sw, sh), "-f", "rawvideo", "-"], 30)
        if len(r.stdout) != sw * sh:
            continue
        g = np.frombuffer(r.stdout, dtype=np.uint8).reshape(sh, sw)
        fs = cascade.detectMultiScale(g, 1.1, 5, minSize=(max(20, sw // 20), max(20, sw // 20)))
        if len(fs):
            x, y, fw, fh = max(fs, key=lambda f: f[2] * f[3])
            xs.append((x + fw / 2.0) / sw)
    return round(float(sorted(xs)[len(xs) // 2]), 4) if xs else None


def crop_for(work, src, ranges, budget=BUDGET):
    """The crop list for the kept ranges of this recording, kept in <work>/pops/reframe_<key>.json. None when the recording
    is not wide enough to need one, or cannot be read."""
    if not src or not os.path.isfile(src) or not ranges:
        return None
    ranges = [[float(a), float(b)] for a, b in ranges if float(b) - float(a) > 0.05]
    if not ranges:
        return None
    key = hashlib.sha1(json.dumps([src, os.path.getmtime(src), os.path.getsize(src), ranges]).encode()).hexdigest()[:16]
    path = os.path.join(work, "pops", "reframe_%s.json" % key)
    try:
        with open(path, encoding="utf-8") as f:
            mine = json.load(f)
    except (OSError, ValueError):
        mine = {}
    if mine.get("final"):
        return mine.get("crop")
    try:
        import cv2
        cascade = cv2.CascadeClassifier(os.environ.get("PD_CASCADE") or (cv2.data.haarcascades + "haarcascade_frontalface_default.xml"))
        if cascade.empty():
            return None
        w, h = size_of(src)
        if not w or not h:
            return None
        began = time.time()
        box = mine.get("box")
        if not box:
            look = [r[0] + (r[1] - r[0]) * k for r in ranges[:3] for k in (0.3, 0.7)]
            box = content_box(src, w, h, look[:5])
        if (box[2] * w) / float(box[3] * h) < WIDE * 0.5625:        # not wider than a vertical video needs: nothing to crop
            doc = {"final": True, "box": box, "crop": None}
            _save(path, doc)
            return None
        cuts = mine.get("cuts")
        if cuts is None:
            cuts = [shots_in(src, a, b) for a, b in ranges]
        known = mine.get("faces") or {}
        shots, missing = [], False
        for (a, b), inside in zip(ranges, cuts):
            edges = [a] + list(inside) + [b]
            for s, e in zip(edges[:-1], edges[1:]):
                k = "%.2f" % s
                if k not in known:
                    if time.time() - began > budget:
                        missing = True
                        shots.append([round(s, 3), round(e, 3), None])
                        continue
                    span = e - s
                    known[k] = face_x(src, w, h, [s + span * f for f in ((0.5,) if span < 0.8 else (0.25, 0.5, 0.75))], cascade)
                shots.append([round(s, 3), round(e, 3), known.get(k)])
        last = next((x[2] for x in shots if x[2] is not None), 0.5)
        for x in shots:                                    # a shot with no face keeps the one before it (the same speaker, usually)
            if x[2] is None:
                x[2] = last
            else:
                last = x[2]
        crop = {"box": box, "shots": shots, "partial": missing}
        _save(path, {"final": not missing, "box": box, "cuts": cuts, "faces": known, "crop": crop})
        return crop
    except (OSError, ValueError, subprocess.SubprocessError, ImportError, IndexError, KeyError) as e:
        print("reframe:", type(e).__name__, e, file=sys.stderr)
        return None


def _save(path, doc):
    try:
        os.makedirs(os.path.dirname(path), exist_ok=True)
        tmp = path + ".tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(doc, f)
        os.replace(tmp, path)
    except OSError:
        pass


if __name__ == "__main__":
    import tempfile
    src = sys.argv[1]
    spans = [[float(x) for x in a.split("-")] for a in sys.argv[2:]]
    print(json.dumps(crop_for(tempfile.mkdtemp(), src, spans, 60)))
