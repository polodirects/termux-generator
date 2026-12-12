"""usage: outfmt.py <finished video> <res> <fps> <mbps|auto>   the export screen's choices, applied to the finished video.

jobs.py adds this step (before loudness.py) when the person picked something other than 1080p, 30 fps, Auto on the export
screen. res is the short side (480, 720, 1080); the picture is only ever made smaller, never stretched. fps 24, 25 or 30.
mbps: the video bitrate in Mbps, or auto (the engine's own quality setting). The sound is copied as it is."""
import json
import os
import subprocess
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import jobs  # noqa: E402

KIT = os.path.dirname(os.path.abspath(__file__))
CHOICES = {"res": (480, 720, 1080), "fps": (24, 25, 30)}     # the export screen's list; keep the two in step


def size_of(path):
    r = subprocess.run(["ffprobe", "-v", "error", "-select_streams", "v:0", "-show_entries", "stream=width,height",
                        "-of", "json", path], capture_output=True, text=True)
    s = (json.loads(r.stdout or "{}").get("streams") or [{}])[0]
    return int(s.get("width") or 0), int(s.get("height") or 0)


def encode_settings():
    try:
        with open(os.path.join(KIT, "style.json")) as f:
            e = json.load(f).get("encode") or {}
        return str(e.get("preset") or "veryfast"), str(e.get("crf") or 20)
    except (OSError, ValueError):
        return "veryfast", "20"


def main(argv):
    if len(argv) != 4:
        print(__doc__)
        return 2
    path, res, fps, mbps = argv[0], int(argv[1]), int(argv[2]), argv[3]
    if res not in CHOICES["res"] or fps not in CHOICES["fps"]:
        print("outfmt: unknown choice, the video stays as it is")
        return 0
    w, h = size_of(path)
    if not w or not h:
        print("outfmt: could not read the video, it stays as it is")
        return 0
    short = min(w, h)
    filters = []
    if res < short:                                            # only smaller: a bigger number would not make it sharper
        filters.append("scale=%d:-2:flags=lanczos" % res if w <= h else "scale=-2:%d:flags=lanczos" % res)
    if fps != 30:
        filters.append("fps=%d" % fps)
    if not filters and mbps == "auto":
        print("outfmt: nothing to change")
        return 0
    preset, crf = encode_settings()
    rate = ["-crf", crf] if mbps == "auto" else ["-b:v", "%sM" % float(mbps), "-maxrate", "%sM" % (float(mbps) * 1.5), "-bufsize", "%sM" % (float(mbps) * 2)]
    tmp = path + ".outfmt.mp4"
    cmd = ["ffmpeg", "-nostdin", "-v", "error", "-y", "-i", path, "-map", "0:v:0", "-map", "0:a?",
           *(["-vf", ",".join(filters)] if filters else []), "-c:v", "libx264", "-pix_fmt", "yuv420p", "-preset", preset,
           "-threads", "2", *rate, "-c:a", "copy", "-movflags", "+faststart", tmp]
    try:
        jobs.call(cmd)
    except subprocess.CalledProcessError as e:
        try:
            os.remove(tmp)
        except OSError:
            pass
        print("outfmt: the re-save failed (%s); the video stays as it is" % e.returncode)
        return 0                                               # never lose the finished video over a setting
    os.replace(tmp, path)
    print("outfmt: %dp, %d fps, %s" % (min(res, short), fps, "auto quality" if mbps == "auto" else "%s Mbps" % mbps))
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
