#!/usr/bin/env python3
"""Moments without words: loud bumps in the sound and bursts of movement in the picture, across the WHOLE recording.

The transcript only knows spoken lines, so a throw, a hit on the chains or a reaction is invisible to it. This finds
them, lists them with a number, and saves a still of each so the AI can look and say which ones are real.

  moments.py "<video>"        scan (once; the result is kept in the work folder) and print the list

Every threshold here is a first guess, not tested on real footage yet.
"""
import array
import json
import os
import re
import subprocess
import sys
import wave

sys.dont_write_bytecode = True
HERE = os.path.dirname(os.path.abspath(__file__))
sys.path[:0] = [HERE, os.path.dirname(HERE)]

STEP = 0.25                 # seconds per sound window
BEFORE, AFTER = 1.2, 2.5    # what a moment keeps around its peak
BIG_BEFORE, BIG_AFTER = 2.0, 3.5   # sound AND movement together: a wind-up before and the flight after
MAX_MOMENTS = 80
MAX_STILLS = 80
VERSION = 2


def sound_bumps(wav):
    """[(time, strength in dB above the surroundings)] for windows much louder than the ~20 s around them."""
    with wave.open(wav, "rb") as w:
        rate, width, chans = w.getframerate(), w.getsampwidth(), w.getnchannels()
        if width != 2:
            return []
        raw = w.readframes(w.getnframes())
    pcm = array.array("h")
    pcm.frombytes(raw[:len(raw) // 2 * 2])
    size = max(1, int(rate * STEP) * chans)
    level = []
    for i in range(0, len(pcm) - size, size):
        chunk = pcm[i:i + size:7]
        total = sum(x * x for x in chunk) / max(1, len(chunk))
        level.append(10 * __import__("math").log10(total + 1.0))
    if len(level) < 8:
        return []
    ranked = sorted(level)
    floor = ranked[int(len(ranked) * 0.6)]               # ignore anything quieter than the 60th percentile
    out, reach = [], int(10 / STEP)
    for i, v in enumerate(level):
        near = sorted(level[max(0, i - reach):i + reach + 1])
        base = near[len(near) // 2]
        if v >= floor and v - base >= 9 and v >= max(level[max(0, i - 2):i + 3]):
            out.append((i * STEP + STEP / 2, round(v - base, 1)))
    return out


def motion_bursts(video, limit=1500):
    """[(time, score)]: how different the picture is from the one before, 3 times a second over the WHOLE recording
    (slow on a phone, accurate). If that runs out of time, the keyframes alone (fast)."""
    base = ["ffmpeg", "-v", "error"]
    tail = ["-an", "-vf", "%sscale=96:-2,select='gte(scene,0)',metadata=print:file=-", "-f", "null", "-"]
    for skip, fps, lim in (([], "fps=3,", limit), (["-skip_frame", "nokey"], "", 300)):
        cmd = base + skip + ["-i", video] + tail[:2] + [tail[2] % fps] + tail[3:]
        try:
            text = subprocess.run(cmd, capture_output=True, text=True, timeout=lim).stdout
        except (OSError, subprocess.TimeoutExpired):
            continue
        if "scene_score" in text:
            break
    else:
        return []
    out, t = [], None
    for line in text.splitlines():
        m = re.search(r"pts_time:([\d.]+)", line)
        if m:
            t = float(m.group(1))
        m = re.search(r"lavfi\.scene_score=([\d.]+)", line)
        if m and t is not None:
            out.append((t, float(m.group(1))))
    return out


def find(sounds, motions, words, duration):
    """Join sound bumps and movement near each other, rank them, give each a window to keep."""
    cand = [[t, s / 9.0 * (0.5 if any(w["start"] - 0.2 <= t <= w["end"] + 0.2 for w in words) else 1.0), 0.0]
            for t, s in sounds]                                      # a loud word is not a throw: sound over speech counts half
    if motions:
        scores = sorted(s for _, s in motions)
        high = scores[int(len(scores) * 0.85)]
        for t, s in motions:
            if s >= max(0.08, high):
                near = [c for c in cand if abs(c[0] - t) <= 1.5]
                if near:
                    near[0][2] = max(near[0][2], s / max(high, 0.01))
                else:
                    cand.append([t, 0.0, s / max(high, 0.01)])
    cand.sort(key=lambda c: -(c[1] + c[2] * 1.2))
    picked = []
    for t, sd, mv in cand:
        if all(abs(t - p["t"]) > 2.5 for p in picked):
            picked.append({"t": round(t, 2), "sound": sd > 0, "motion": mv > 0, "strength": round(sd + mv * 1.2, 2),
                           "talk": any(w["start"] - 0.2 <= t <= w["end"] + 0.2 for w in words)})
        if len(picked) >= MAX_MOMENTS:
            break
    picked.sort(key=lambda p: -p["strength"])                       # numbered strongest first
    for n, p in enumerate(picked, 1):
        p["n"] = n
        both = p["sound"] and p["motion"]
        p["a"] = round(max(0.0, p["t"] - (BIG_BEFORE if both else BEFORE)), 2)
        p["b"] = round(min(duration, p["t"] + (BIG_AFTER if both else AFTER)), 2)
        p["kind"] = "sound+movement" if both else "sound" if p["sound"] else "movement"
    return picked


def stills(video, moments, folder):
    """One picture per moment: three frames side by side (a second before, just after, two seconds after)."""
    os.makedirs(folder, exist_ok=True)
    for p in moments[:MAX_STILLS]:
        out = os.path.join(folder, "m%d.jpg" % p["n"])
        if not os.path.exists(out):
            cmd = ["ffmpeg", "-v", "error", "-y"]
            for dt in (-1.0, 0.5, 2.0):
                cmd += ["-ss", "%.2f" % max(0.0, p["t"] + dt), "-i", video]
            cmd += ["-filter_complex", "[0:v]scale=240:-2[a];[1:v]scale=240:-2[b];[2:v]scale=240:-2[c];[a][b][c]hstack=inputs=3",
                    "-frames:v", "1", "-q:v", "6", out]
            try:
                subprocess.run(cmd, capture_output=True, timeout=90)
            except (OSError, subprocess.TimeoutExpired):
                pass
        p["still"] = out if os.path.exists(out) else ""


def get(work, video, words, duration):
    """The moments of this recording: kept in work/<video>/moments.json after the first scan."""
    cache = os.path.join(work, "moments.json")
    try:
        data = json.load(open(cache))
        if data.get("video") == video and data.get("v") == VERSION and data.get("moments") is not None:
            return data["moments"]
    except (OSError, ValueError):
        pass
    wav = os.path.join(work, "audio.wav")
    sounds = sound_bumps(wav) if os.path.exists(wav) else []
    motions = motion_bursts(video) if video and os.path.isfile(video) else []
    moments = find(sounds, motions, words, duration)
    if video and os.path.isfile(video):
        stills(video, moments, os.path.join(work, "moments"))
    tmp = cache + ".tmp"
    with open(tmp, "w") as f:
        json.dump({"v": VERSION, "video": video, "sounds": len(sounds), "motions": len(motions), "moments": moments}, f)
    os.replace(tmp, cache)
    return moments


def clock(t):
    return "%d:%02d" % (t // 60, t % 60)


def lines(moments):
    out = ["Moments with or without talking (number, time, kind, strength; a picture of each, three moments in time side by side, is at the path):"]
    for p in moments:
        out.append("M%-2d %7s %-15s %4.1f %s%s" % (p["n"], clock(p["t"]), p["kind"], p["strength"],
                                                  "(someone is talking)" if p["talk"] else "(no talking)",
                                                  "  " + p["still"] if p.get("still") else ""))
    return out


def main(argv):
    if not argv:
        print(__doc__)
        return 2
    import editor
    import story
    server, work, words, rows = story.material(argv[0])
    source = editor.source_of(argv[0])
    duration = float(words[-1]["end"]) + 0.5
    print("\n".join(lines(get(work, source, words, duration))))
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
