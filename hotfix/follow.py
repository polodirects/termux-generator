"""Where a name card should be so it follows the person's head: no AI. A few small pictures of the recording are taken
while the card shows, the same face finder the app already uses (OpenCV) looks for the face in each, and the card goes
beside it. The result is a path [[seconds from the card's start, cx, cy], ...] (cx, cy = 0-1 of the frame) that gags.py
moves the card along.

  python3 follow.py <video> <card start on the cut, seconds> <card length>     prints the path (for a test)
"""
import os
import subprocess
import sys

sys.dont_write_bytecode = True
HERE = os.path.dirname(os.path.abspath(__file__))
sys.path[:0] = [HERE, os.path.dirname(HERE)]

import edit  # noqa: E402
import item  # noqa: E402
from livejob import jobs  # noqa: E402

HAND = edit.HAND
EVERY = 0.5                                  # a picture this often (seconds), never more than MOST in all
MOST = 14
BUDGET = 40.0                                # seconds the whole search may take


def size_of(work):
    land = any("landscape" in map(str, s) for s in (jobs.read(os.path.join(work, "render.json")) or {}).get("steps") or []) \
        or bool((jobs.read(os.path.join(work, "manual.json")) or {}).get("landscape"))
    return (1920, 1080) if land else (1080, 1920)


def small_frame(source, t, w, h):
    """The recording at time t, scaled into a w x h picture the way the video is framed (bars if the shapes differ): gray bytes."""
    r = subprocess.run(["ffmpeg", "-nostdin", "-v", "error", "-ss", "%.3f" % max(t, 0), "-i", source, "-frames:v", "1",
                        "-vf", "scale=%d:%d:force_original_aspect_ratio=decrease,pad=%d:%d:(ow-iw)/2:(oh-ih)/2,format=gray" % (w, h, w, h),
                        "-f", "rawvideo", "-"], capture_output=True, timeout=20)
    return r.stdout if len(r.stdout) == w * h else None


def faces(source, times, w, h):
    """[(cx, cy, top) as fractions of the frame, or None] for each time."""
    import cv2
    import numpy as np
    import time
    cas = cv2.CascadeClassifier(cv2.data.haarcascades + "haarcascade_frontalface_default.xml")
    out, began = [], time.time()
    for t in times:
        hit = None
        raw = small_frame(source, t, w, h) if time.time() - began < BUDGET else None
        if raw:
            g = np.frombuffer(raw, dtype=np.uint8).reshape(h, w)
            fs = cas.detectMultiScale(g, 1.1, 5, minSize=(max(12, w // 14), max(12, w // 14)))
            if len(fs):
                x, y, fw, fh = max(fs, key=lambda b: b[2] * b[3])
                hit = ((x + fw / 2) / w, (y + fh / 2) / h, y / h)
        out.append(hit)
    return out


def place(face, side):
    """The card's centre for a face: beside the head (side = +0.22 right, -0.22 left), a little above the eyes."""
    cx, cy, top = (float(v) for v in face)
    return min(0.88, max(0.12, cx + side)), min(0.9, max(0.1, cy - 0.08))


def smooth(points):
    """Light smoothing so the card glides instead of jittering (a moving average of 3)."""
    out = []
    for i, p in enumerate(points):
        near = points[max(0, i - 1):i + 2]
        out.append([p[0], round(sum(q[1] for q in near) / len(near), 3), round(sum(q[2] for q in near) / len(near), 3)])
    return out


def path(work, x):
    """The path for the name card x (a gags.json entry). item.No(why) when there is no recording or no face."""
    video = os.path.basename(work.rstrip("/"))
    import editor
    source = editor.source_of(video)
    if not source:
        raise item.No("I can't find the recording to look at")
    keep = edit.kept(work, item.duration_of(work))
    at, long = float(x["at"]), float(x.get("dur") or 3.0)
    n = max(2, min(MOST, int(long / EVERY) + 1))
    secs = [round(long * i / (n - 1), 3) for i in range(n)]
    w, h = size_of(work)
    sw, sh = w // 4, h // 4
    found = faces(source, [HAND.to_source(keep, min(at + s, at + long), True) for s in secs], sw, sh)
    good = [(s, f) for s, f in zip(secs, found) if f]
    if len(good) < max(2, n // 3):
        raise item.No("I couldn't find a face there: put the card on a part where he looks at the camera")
    mid = sorted(f[0] for _, f in good)[len(good) // 2]
    side = 0.22 if mid < 0.5 else -0.22              # one side for the whole card, so it never jumps across the head
    points, last = [], None
    for s, f in zip(secs, found):                    # a picture with no face keeps the last place
        last = place(f, side) if f else last or place(good[0][1], side)
        points.append([s, last[0], last[1]])
    return smooth(points)


if __name__ == "__main__":
    import json
    print(json.dumps(path(os.path.join(jobs.WORK, sys.argv[1]), {"at": float(sys.argv[2]), "dur": float(sys.argv[3])})))
