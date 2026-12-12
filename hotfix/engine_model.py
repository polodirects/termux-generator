"""usage: engine_model.py <workdir> [landscape]   the timeline's effects for the one engine (engine.js), worked out by the
export's own code (gags.py), so the phone draws them with the same numbers. Prints JSON:
  {"w", "h", "fps", "items": [...in the export's drawing order...], "other": [effect types the engine does not draw yet]}
Text pictures are saved in <workdir>/pops/."""
import hashlib
import json
import os
import sys
import tempfile

ARGS = sys.argv[1:]
if "landscape" in ARGS:
    os.environ["PD_SIZE"] = "1920x1080"
HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
sys.argv = [os.path.join(HERE, "gags.py")]
import gags  # noqa: E402

# the effects the one engine draws so far: gags.json type -> engine.js effect id (keep in step with engine.js)
SUPPORTED = {"sharpzoom": "zoom", "text": "textpop", "slam": "textpop"}


def zoom_item(g):
    fc = gags.get_face()
    ramp, hold, out = g.get("ramp", gags.RZ_RAMP), g.get("hold", gags.RZ_HOLD), g.get("out", gags.RZ_SMOOTH_OUT)
    A = g["at"]
    return {"fx": "zoom", "a": A, "t0": max(0.0, A - gags.RZ_LEAD), "end": A + ramp + hold + out, "ramp": ramp, "hold": hold, "out": out,
            "z": g.get("zoom", gags.RZ_ZOOM), "smooth": bool(g.get("smooth", False)),
            "ax": g.get("ax", fc["cx"] / gags.W if fc else 0.5), "ay": g.get("ay", fc["cy"] / gags.H if fc else gags.RZ_AY)}


def text_item(g, work):
    word, y = gags.text_pop_word(g)
    d = os.path.join(work, "pops")
    os.makedirs(d, exist_ok=True)
    key = hashlib.sha1(word.tobytes()).hexdigest()[:16] + "_%dx%d" % word.size
    name = "eng_%s.png" % key
    if not os.path.isfile(os.path.join(d, name)):
        word.save(os.path.join(d, name))
    slam = g["type"] == "slam"
    n = max(1, round(g["dur"] * gags.FPS))
    scales = []
    for i in range(n):                                      # the same scale per frame as text_pop_frames
        if slam:
            sc = gags.slam_scale(i / gags.FPS)
        else:
            p = min(1.0, (i / gags.FPS) / gags.POP_IN)
            if g.get("out_anim", gags.POP["out_animation"]):
                p = min(p, max(0.0, (g["dur"] - i / gags.FPS) / gags.POP_IN))
            sc = gags.POP["start_scale"] + (1 - gags.POP["start_scale"]) * (1 - (1 - p) ** 3)
        scales.append(round(sc, 4))
    return {"fx": "textpop", "a": g["at"], "end": g["at"] + g["dur"], "png": name, "w": word.width, "h": word.height, "y": y,
            "scales": scales, "dim": gags.SLAM_DIM if slam else None, "ref": "gags:%d" % g["_i"]}


def main():
    work = ARGS[0]
    gags.FACE_CACHE = os.path.join(work, "face.json")
    path = ARGS[1] if len(ARGS) > 1 and ARGS[1].endswith(".json") else os.path.join(work, "gags.json")
    try:
        raw = json.load(open(path, encoding="utf-8"))
    except (OSError, ValueError):
        raw = []
    keep, other = [], set()
    for i, g in enumerate(raw if isinstance(raw, list) else []):
        t = g.get("type", "text" if "text" in g and "file" not in g else "media")
        if t in SUPPORTED and g.get("at") is not None and not g.get("look"):
            keep.append(dict(g, _i=i))
        else:
            other.add("styled text" if g.get("look") else t)
    items = []
    if keep:
        with tempfile.NamedTemporaryFile("w", suffix=".json", delete=False) as f:
            json.dump(keep, f)
        try:
            loaded = gags.load(f.name)
        finally:
            os.remove(f.name)
        order = sorted([g for g in loaded if not g["sound"]], key=lambda g: (g["type"] != "punch", g["type"] == "namepop"))
        for g in order:
            items.append(zoom_item(g) if g["type"] == "sharpzoom" else text_item(g, work))
    print(json.dumps({"w": gags.W, "h": gags.H, "fps": gags.FPS, "items": items, "other": sorted(other)}))


if __name__ == "__main__":
    main()
