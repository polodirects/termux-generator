"""usage: engine_model.py <workdir> [landscape] [--src <recording>] [--captions <file> | --no-captions]   the timeline's effects for the one engine (engine.js), worked out by the
export's own code (gags.py), so the phone draws them with the same numbers. Prints JSON:
  {"w", "h", "fps", "items": [...in the export's drawing order...], "other": [effect types the engine does not draw yet]}
Text pictures are saved in <workdir>/pops/."""
import hashlib
import json
import os
import subprocess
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
SUPPORTED = {"sharpzoom": "zoom", "redzoom": "zoom", "punch": "punch", "namecard": "namecard",
             "text": "textpop", "slam": "textpop", "media": "media", "broll": "media", "reaction": "media",
             "box": "still", "quote": "quote", "sourcecard": "card", "photopan": "photopan", "sourcebroll": "sbroll",
             "namepop": "seq", "tier": "seq", "cards": "cards"}


def save_png(im, work):
    """Keeps a picture the export made in <work>/pops, named by what is in it (so it is made once)."""
    d = os.path.join(work, "pops")
    os.makedirs(d, exist_ok=True)
    name = "eng_%s_%dx%d.png" % (hashlib.sha1(im.tobytes()).hexdigest()[:16], im.width, im.height)
    if not os.path.isfile(os.path.join(d, name)):
        im.save(os.path.join(d, name))
    return name


# where the picture cards float: [middle x, middle y, width, tilt in degrees], in the order they pop in (fractions of the frame; the
# middle of the frame is left for the face, so the first ones sit around it and the last ones come closer)
CARD_SLOTS = [(0.24, 0.27, 0.34, -6), (0.78, 0.31, 0.34, 5), (0.5, 0.71, 0.40, -3), (0.17, 0.60, 0.28, 4), (0.84, 0.63, 0.28, -5), (0.5, 0.14, 0.30, 2)]


def cards_item(g):
    """Picture cards: white-bordered pictures that pop in one after another around the speaker and float (engine.js cards).
    gags.json: {"type": "cards", "files": [picture, ...], "at": t, "dur": d}; up to 6 pictures."""
    from PIL import Image
    cards = []
    for n, f in enumerate([f for f in g.get("files", []) if isinstance(f, str) and os.path.isfile(f)][:len(CARD_SLOTS)]):
        try:
            with Image.open(f) as im:
                iw, ih = im.size
        except Exception:
            continue
        cx, cy, w, rot = CARD_SLOTS[n]
        h = w * gags.W * ih / max(1, iw) / gags.H                     # as a fraction of the frame height
        if h > 0.30:                                                    # a tall picture: smaller, so it never covers the whole face
            w, h = w * 0.30 / h, 0.30
        cards.append({"file": f, "cx": cx, "cy": cy, "w": round(w, 4), "h": round(h, 4), "rot": rot, "delay": round(0.22 * n, 3), "ph": round(n * 1.7, 2)})
    return {"fx": "cards", "a": float(g["at"]), "end": float(g["at"]) + float(g.get("dur", 4.0)), "cards": cards, "ref": "gags:%d" % g["_i"]}


def box_item(g, work):
    """Text in boxes: the export's own full-frame picture, a hard cut in and out (gags.box_frame)."""
    from PIL import Image
    tmp = tempfile.mkdtemp()
    try:
        im = Image.open(gags.box_frame(g, 0, tmp)).convert("RGBA")
        im.load()
    finally:
        import shutil
        shutil.rmtree(tmp, ignore_errors=True)
    return {"fx": "still", "a": g["at"], "end": g["at"] + g["dur"], "png": save_png(im, work), "x": 0, "y": 0, "ref": "gags:%d" % g["_i"]}


def quote_item(g, work):
    """The quote card: the export's picture, popping in and sliding off with the export's numbers per frame."""
    base, cw, ch, cy, _, _ = gags.quote_card(g)
    n = max(1, round(g["dur"] * gags.FPS))
    return {"fx": "quote", "a": g["at"], "end": g["at"] + g["dur"], "png": save_png(base, work), "w": cw, "h": ch, "cy": cy,
            "states": [list(gags.quote_state(i / gags.FPS, g["dur"], cw)) for i in range(n)], "ref": "gags:%d" % g["_i"]}


def card_item(g, work):
    """The source card: the export's card picture and its shadow, folding open and shut by the export's numbers per frame."""
    im, cw, ch, x0, top = gags.card_pic(g)
    n = max(1, round(g["dur"] * gags.FPS))
    return {"fx": "card", "a": g["at"], "end": g["at"] + g["dur"], "png": save_png(im, work), "shadow": save_png(gags.card_shadow(im), work),
            "w": cw, "h": ch, "x": x0, "top": top, "folds": [round(gags.card_fold(i / gags.FPS, g["dur"]), 3) for i in range(n)],
            "ref": "gags:%d" % g["_i"]}


def sbroll_item(g, work):
    """Source B-roll (gags.py fx_filters): a picture or clip full screen, a little bigger, drifting sideways, sliding in
    and out across, with a source card folding open on top (the card waits for the slide)."""
    img = g["file"].lower().endswith(gags.IMG)
    crop = None if img else clip_crop(dict(g, img=False, src=g.get("src", 0.0)), work)
    im, cw, ch, x0, top = gags.card_pic(g, g["card"])
    n = max(1, round(g["dur"] * gags.FPS))
    return {"fx": "sbroll", "a": g["at"], "end": g["at"] + g["dur"], "file": g["file"], "photo": img, "src": float(g.get("src", 0.0)),
            "crop": crop, "zoom": gags.BROLL_ZOOM, "drift": gags.BROLL_DRIFT, "fxpos": g.get("fx", 0.5), "keys": g.get("fx_keys"),
            "slide_s": gags.SLIDE, "card": {"png": save_png(im, work), "shadow": save_png(gags.card_shadow(im), work), "w": cw, "h": ch, "x": x0, "top": top,
            "folds": [round(gags.card_fold(i / gags.FPS, g["dur"], gags.SLIDE, gags.SLIDE), 3) for i in range(n)]}, "ref": "gags:%d" % g["_i"]}


def seq_item(g, work, src):
    """Name pop and tier board: the export's own frame pictures (gags.py namepop_frames / tier_frames), made here once and
    kept; the engine shows frame i of the item at second at + i / 30. Name pop cuts the person out of the video with the
    export's own masks (work/masks, made the first time, a few seconds each)."""
    import shutil
    if g["type"] == "namepop":
        if not src:
            raise ValueError("no recording")
        rec = base_to_recording(work, src)
        gags.FRAME_SOURCE = lambda t: gags.grab_frame(src, rec(t))
        gags.MASK_DIR = os.path.join(work, "masks")
    stamp = [g, gags.W, gags.H] + [os.path.getmtime(p) for p in (g.get("file"), g.get("board")) if p and os.path.isfile(p)]
    for e in g.get("events") or []:
        stamp.append(os.path.getmtime(e["pic"]) if os.path.isfile(str(e.get("pic", ""))) else 0)
    key = hashlib.sha1(json.dumps(stamp, sort_keys=True, default=str).encode()).hexdigest()[:16]
    done = os.path.join(work, "pops", "seq_%s.json" % key)
    if os.path.isfile(done):
        frames = json.load(open(done))
    else:
        tmp = tempfile.mkdtemp()
        try:
            pattern = (gags.namepop_frames if g["type"] == "namepop" else gags.tier_frames)(g, 0, tmp)
            from PIL import Image
            frames, seen = [], {}
            i = 0
            while os.path.isfile(pattern % i):
                ino = os.stat(pattern % i).st_ino
                if ino not in seen:
                    im = Image.open(pattern % i).convert("RGBA")
                    im.load()
                    seen[ino] = save_png(im, work)
                frames.append(seen[ino])
                i += 1
        finally:
            shutil.rmtree(tmp, ignore_errors=True)
        json.dump(frames, open(done, "w"))
    return {"fx": "seq", "a": g["at"], "end": g["at"] + g["dur"], "frames": frames, "name": g["type"], "ref": "gags:%d" % g["_i"]}


def photopan_item(g):
    """A photo full screen, slowly moving and zooming (gags.py photopan)."""
    return {"fx": "photopan", "a": g["at"], "end": g["at"] + g["dur"], "file": g["file"], "photo": True,
            "n": max(2, round(g["dur"] * gags.FPS)), "zoom": g.get("zoom", gags.BRL["pan_zoom"]), "left": g.get("dir", "left") == "left",
            "ref": "gags:%d" % g["_i"]}


def zoom_item(g):
    fc = gags.get_face()
    ramp, hold, out = g.get("ramp", gags.RZ_RAMP), g.get("hold", gags.RZ_HOLD), g.get("out", gags.RZ_SMOOTH_OUT)
    A = g["at"]
    it = {"fx": "zoom", "a": A, "t0": max(0.0, A - gags.RZ_LEAD), "end": A + ramp + hold + out, "ramp": ramp, "hold": hold, "out": out,
          "z": g.get("zoom", gags.RZ_ZOOM), "smooth": bool(g.get("smooth", False)),
          "ax": g.get("ax", fc["cx"] / gags.W if fc else 0.5), "ay": g.get("ay", fc["cy"] / gags.H if fc else gags.RZ_AY)}
    if g["type"] == "redzoom":                              # color zoom: the zoom plus a red tint that fades in (and out)
        it.update(tint=g.get("tint", gags.RZ_TINT), tint_fade=gags.RZ_FADE, tg=gags.ZM["tint_green"], tb=gags.ZM["tint_blue"], tr=gags.ZM["tint_red_add"])
    return it


def punch_item(g):
    """Punch-in: a hard cut to a closer frame on the face, and back (gags.py punch_filters)."""
    fc = gags.get_face()
    W, H, z = gags.W, gags.H, g["zoom"]
    return {"fx": "punch", "a": g["at"], "end": g["at"] + g["dur"] - 0.001, "zw": int(W * z / 2) * 2, "zh": int(H * z / 2) * 2,
            "ax": g.get("ax", fc["cx"] / W if fc else 0.5), "ay": g.get("ay", fc["cy"] / H if fc else gags.PUN["aim_y"])}


def namecard_item(g, work):
    """The name card: the export's own label picture, fading and moving like namecard_frames."""
    card, size = gags.namecard_card(g)
    d = os.path.join(work, "pops")
    os.makedirs(d, exist_ok=True)
    name = "eng_%s_%dx%d.png" % (hashlib.sha1(card.tobytes()).hexdigest()[:16], card.width, card.height)
    if not os.path.isfile(os.path.join(d, name)):
        card.save(os.path.join(d, name))
    path = sorted([float(a), float(x), float(y)] for a, x, y in (g.get("path") or []))
    return {"fx": "namecard", "a": g["at"], "end": g["at"] + g["dur"], "dur": g["dur"], "png": name, "w": card.width, "h": card.height,
            "size": size, "path": path, "cx": float(g.get("cx", 0.3)), "cy": float(g.get("cy", 0.25)), "ref": "gags:%d" % g["_i"]}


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
    return {"fx": "textpop", "a": g["at"], "end": g["at"] + g["dur"], "png": name, "w": word.width, "h": word.height, "y": y, "x": float(g.get("x", 0.5)),
            "scales": scales, "dim": gags.SLAM_DIM if slam else None, "ref": "gags:%d" % g["_i"]}


def clip_crop(g, work):
    """The export cuts black bars off a clip (gags.autocrop); the same crop, kept so it is worked out once."""
    if g.get("img"):
        return None
    key = hashlib.sha1(("%s|%s|%.3f|%.3f" % (g["file"], os.path.getmtime(g["file"]), g.get("src", 0.0), g["dur"])).encode()).hexdigest()[:16]
    f = os.path.join(work, "pops", "crop_%s.json" % key)
    if os.path.isfile(f):
        return json.load(open(f))
    import re
    r = gags.autocrop(dict(g, src=g.get("src", 0.0)))
    m = re.match(r"crop=(\d+):(\d+):(\d+):(\d+),", r or "")
    crop = [int(x) for x in m.groups()] if m else None
    os.makedirs(os.path.dirname(f), exist_ok=True)
    json.dump(crop, open(f, "w"))
    return crop


def media_item(g, work):
    """A picture or clip on top (gags.py add_overlays): how big, where, and how it slides, by the export's rules."""
    it = {"fx": "media", "a": g["at"], "end": g["at"] + g["dur"], "file": g["file"], "photo": bool(g["img"]), "src": float(g.get("src", 0.0)),
          "slide_s": gags.SLIDE, "ref": "gags:%d" % g["_i"]}
    r = g.get("react")
    if r:                                                   # reaction: in its corner box, a blurred copy behind when the look asks
        it.update(kind="react", w=r["w"], h=r["h"], cx=g["cx"], cy=g["cy"], blur=r["blur"], dim=r["dim"])
    elif g.get("box"):
        it.update(kind="box", box=list(g["box"]))
    elif g.get("full"):
        it.update(kind="cover")
    else:
        it.update(kind="fit", maxw=g.get("maxw", gags.GW), maxh=g.get("maxh", gags.GH))
        if "cx" in g:
            it.update(cx=g["cx"], cy=g.get("cy", 0.5), slide="edge")
        elif g.get("slide"):
            it.update(slide="across")
    it["crop"] = clip_crop(g, work)
    if (g["img"] and g.get("caption")) or (g["type"] == "media" and not g.get("full") and g.get("source")):
        it.update(words_layer(g, it, work))
    return it


def media_size(g, crop):
    """The picture's or clip's size as the export sees it (after the black-bar crop; phone clips turned upright)."""
    if crop:
        return crop[0], crop[1]
    if g["img"]:
        from PIL import Image
        with Image.open(g["file"]) as im:
            return im.size
    r = json.loads(subprocess.run(["ffprobe", "-v", "error", "-select_streams", "v:0", "-show_entries", "stream=width,height:stream_side_data=rotation:stream_tags=rotate",
                                   "-of", "json", g["file"]], capture_output=True, text=True).stdout or "{}")
    st = (r.get("streams") or [{}])[0]
    w, h = int(st.get("width", 0)), int(st.get("height", 0))
    rot = str((st.get("tags") or {}).get("rotate", "")) + " ".join(str(x.get("rotation", "")) for x in st.get("side_data_list") or [])
    return (h, w) if "90" in rot else (w, h)


def words_layer(g, it, work):
    """Words under a picture (a caption under a photo, a small source line): the export pads the picture and writes the
    words with ffmpeg drawtext. Here the same filters run on a see-through stand-in of the picture's size, so the
    words come out exactly where the export puts them. Returns the layer and how the picture sits in it."""
    W, H = gags.W, gags.H
    sw, sh = media_size(g, it.get("crop"))
    if not sw or not sh:
        return {}
    if it["kind"] == "cover":
        w, h = W, H
    elif it["kind"] == "box":
        bw = max(2, round(W * it["box"][2] / 2) * 2)
        s = min(bw / sw, H / sh)
        w, h = int(sw * s / 2) * 2, int(sh * s / 2) * 2
    else:
        s = min(it["maxw"] / sw, it["maxh"] / sh)
        w, h = round(sw * s), round(sh * s)
    tmp = tempfile.mkdtemp()
    try:
        chain, ST = "", gags.ST
        if g["img"] and g.get("caption"):
            p = os.path.join(tmp, "cap.txt")
            open(p, "w", encoding="utf-8").write(g["caption"])
            cs, cb = ST["caption"]["size"], ST["caption"]["border"]
            chain += (f",pad=iw:ih+{int(cs * 2.4)}:0:0:color=black@0,drawtext=fontfile='{gags.kit.font_path()}':textfile='{p}':fontsize={cs}:"
                      f"fontcolor={ST['text_color']}:borderw={cb}:bordercolor=black:x=(w-text_w)/2:y=h-{int(cs * 1.9)}")
        ox = 0
        if g["type"] == "media" and not g.get("full") and g.get("source"):
            p = os.path.join(tmp, "src.txt")
            open(p, "w", encoding="utf-8").write(g["source"])
            S = gags.SRC_SIZE
            chain += (f",pad=max(iw\\,{gags.GW}):ih+{S * 2}:(ow-iw)/2:0:color=black@0,drawtext=fontfile='{gags.kit.font_path()}':textfile='{p}':"
                      f"fontsize={S}:fontcolor={ST['text_color']}:shadowcolor=black@0.45:shadowx=3:shadowy=4:x=(w-text_w)/2:y=h-{int(S * 1.5)}")
            ox = max(0, (max(w, gags.GW) - w) // 2)
        out = os.path.join(tmp, "words.png")
        r = subprocess.run(["ffmpeg", "-v", "error", "-f", "lavfi", "-i", f"color=c=black@0.0:s={w}x{h},format=rgba", "-frames:v", "1",
                            "-vf", "format=rgba" + chain, "-y", out], capture_output=True, text=True)
        if r.returncode or not os.path.isfile(out):
            return {}
        from PIL import Image
        im = Image.open(out).convert("RGBA")
        im.load()
        return {"words": save_png(im, work), "uw": im.width, "uh": im.height, "ox": ox, "pw": w, "ph": h}
    finally:
        import shutil
        shutil.rmtree(tmp, ignore_errors=True)


def opt(k, d=None):
    return ARGS[ARGS.index(k) + 1] if k in ARGS and ARGS.index(k) + 1 < len(ARGS) else d


def caption_list(work, src):
    """The captions the export burns in, chosen the way build.py chooses them (the Captions switch, a captions file,
    clip captions, styled text). Times on the cut timeline."""
    import subprocess
    import captions as CAP
    import choices as CHOICES
    import clipcaps as CLIPCAPS
    import handcuts as HAND
    import kit
    keepf = os.path.join(work, "keep.json")
    if not src or not os.path.isfile(keepf):
        return [], None
    dur = float(subprocess.check_output(["ffprobe", "-v", "error", "-show_entries", "format=duration", "-of", "csv=p=0", src]))
    keep = [tuple(r) for r in json.load(open(keepf))]
    keep = CHOICES.apply(work, keep, dur, quiet=True)
    capfile = opt("--captions")
    eff = HAND.files(work)
    eff.update(keep=keepf, captions=capfile if capfile not in (None, "auto") else eff["captions"])
    keep = [tuple(r) for r in HAND.enforce(work, keep, eff)]
    nocap = "--no-captions" in ARGS
    if capfile is None and kit.STYLE.get("add_captions") and not nocap and os.path.exists(os.path.join(work, "words.json")):
        capfile = "auto"
    if not kit.STYLE.get("add_captions"):
        capfile = None
    caps = []
    if capfile == "auto":
        caps = CAP.from_words(json.load(open(os.path.join(work, "words.json"), encoding="utf-8")), keep)
    elif capfile:
        caps = CAP.load(capfile)
    caps = CLIPCAPS.apply(work, keep, caps, bool(kit.STYLE.get("add_captions")) and not nocap) if not nocap else []
    g = os.path.join(work, "gags.json")
    styled = CAP.styled_text(json.load(open(g, encoding="utf-8")) if os.path.exists(g) else [])
    return sorted(caps + styled, key=lambda c: c["start"]), CAP


def caption_layer(work, src):
    """The caption layer drawn by the export's own renderer (libass), only at the moments it changes: a still picture for
    each stretch where nothing moves, one per frame while a caption animates. Returns [{a, b, png, x, y, w, h}]."""
    import subprocess
    import numpy as np
    from PIL import Image
    caps, CAP = caption_list(work, src)
    if not caps:
        return []
    W, H, FPS = gags.W, gags.H, gags.FPS
    length = max(float(c["end"]) for c in caps) + 0.1
    n_all = int(length * FPS) + 1
    moving = set()                                          # frames where a caption animates: drawn one by one
    edges = set()
    for c in caps:
        a, b = float(c["start"]), float(c["end"])
        edges.update((round(a * FPS), round(b * FPS)))
        look = c.get("look") or {}
        if CAP.stacked(c):
            for p in CAP.parts(c, W, H):
                edges.update((round(p["at"] * FPS), round(p["to"] * FPS)))
                if look.get("anim") in ("pop", "fade"):
                    moving.update(range(round(p["at"] * FPS), round((p["at"] + 0.2) * FPS) + 1))
        elif look.get("anim") in ("fade", "pop", "slide"):
            moving.update(range(round(a * FPS), round((a + 0.25) * FPS) + 1))
            if look.get("anim") == "fade":
                moving.update(range(round((b - 0.2) * FPS), round(b * FPS) + 1))
    edges.update(moving)
    cuts = sorted(e for e in edges if 0 <= e <= n_all)
    runs = []                                               # (first frame, frame after the last, frame to draw)
    for i, s0 in enumerate(cuts):
        s1 = cuts[i + 1] if i + 1 < len(cuts) else n_all
        if s1 > s0:
            runs.append((s0, s1, s0))
    ass = os.path.join(work, "pops", "captions_engine.ass")
    os.makedirs(os.path.dirname(ass), exist_ok=True)
    if not CAP.write_ass(ass, caps, 0.0, length, W, H):
        return []
    key = hashlib.sha1((open(ass, encoding="utf-8").read() + "|%dx%d|%s" % (W, H, [r[2] for r in runs])).encode()).hexdigest()[:16]
    d = os.path.join(work, "pops", "cap_" + key)
    done = os.path.join(d, "layer.json")
    if os.path.isfile(done):
        return json.load(open(done))
    os.makedirs(d, exist_ok=True)
    pick = "+".join("eq(n\\,%d)" % r[2] for r in runs)
    shots = {}
    for bg in ("black", "white"):                           # drawn on black and on white: the difference gives the see-through
        out = os.path.join(d, bg + "_%04d.png")
        subprocess.run(["ffmpeg", "-v", "error", "-y", "-f", "lavfi", "-i", "color=c=%s:s=%dx%d:r=%d:d=%.3f" % (bg, W, H, FPS, length),
                        "-vf", "format=rgb24,%s,select='%s'" % (CAP.ass_filter(ass), pick), "-fps_mode", "passthrough", out],
                       check=True, capture_output=True)
        shots[bg] = [os.path.join(d, bg + "_%04d.png" % (i + 1)) for i in range(len(runs))]
    layer = []
    for i, (s0, s1, _) in enumerate(runs):
        try:
            k = np.asarray(Image.open(shots["black"][i]).convert("RGB")).astype(np.float32)
            w = np.asarray(Image.open(shots["white"][i]).convert("RGB")).astype(np.float32)
        except OSError:
            continue
        alpha = np.clip(1.0 - (w - k).mean(axis=2) / 255.0, 0.0, 1.0)
        ys, xs = np.nonzero(alpha > 0.004)
        for f in (shots["black"][i], shots["white"][i]):
            os.remove(f)
        if not len(xs):
            continue
        x0, x1, y0, y1 = xs.min(), xs.max() + 1, ys.min(), ys.max() + 1
        a = alpha[y0:y1, x0:x1]
        rgb = np.clip(k[y0:y1, x0:x1] / np.maximum(a, 1e-3)[:, :, None], 0, 255)
        img = np.dstack([rgb, a * 255.0]).round().astype(np.uint8)
        name = "c%04d.png" % i
        Image.fromarray(img, "RGBA").save(os.path.join(d, name))
        layer.append({"a": round(s0 / FPS, 4), "b": round(s1 / FPS, 4), "png": "cap_%s/%s" % (key, name),
                      "x": int(x0), "y": int(y0), "w": int(x1 - x0), "h": int(y1 - y0)})
    json.dump(layer, open(done, "w"))
    return layer


def word_pictures(cfg, work, W, H, FX):
    """One-word captions (fx.json wordcaps): the export's own word pictures (tt_pass.py oneword / wordcap) and where they sit.
    style "one": still, in the middle. Otherwise the word pops in (scale bounce) and may spin; the engine turns the picture."""
    out = []
    if not cfg.get("wordcaps"):
        return out
    from PIL import Image, ImageDraw
    import kit
    WCAP, ONE = FX["word_captions"], kit.STYLE["signature"]["one_word"]
    WFONT, OFONT = kit.font("word", int(H * WCAP["size"])), kit.font("one_word", int(H * ONE["size"]))
    TEXT, EDGE = kit.color(FX["text_color"]), kit.color(FX["stroke_color"])
    for wc in cfg["wordcaps"]:
        text = wc["text"]
        if wc.get("style") == "one":
            pad = ONE["stroke"] + 8
            tw, th = min(W, int(OFONT.getlength(text)) + 2 * pad), int(OFONT.size * 1.6)
            im = Image.new("RGBA", (tw, th), (0, 0, 0, 0))
            ImageDraw.Draw(im).text((tw // 2, th // 2), text, font=OFONT, fill=kit.color(ONE["text_color"]), anchor="mm", stroke_width=ONE["stroke"], stroke_fill=EDGE)
            x0, y0 = (W - tw) // 2, max(0, min(H - th, int(H * ONE["y"] - th / 2)))
            out.append({"a": wc["t"], "b": wc["t"] + wc["dur"], "one": True, "png": save_png(im, work), "x": x0, "y": y0, "w": tw, "h": th})
        else:
            pad = int(WFONT.size * 0.5)
            tw, th = int(WFONT.getlength(text)) + 2 * pad, int(WFONT.size * 1.6)
            im = Image.new("RGBA", (tw, th), (0, 0, 0, 0))
            ImageDraw.Draw(im).text((tw // 2, th // 2), text, font=WFONT, fill=TEXT, anchor="mm", stroke_width=max(4, WFONT.size // 14), stroke_fill=EDGE)
            out.append({"a": wc["t"], "b": wc["t"] + wc["dur"], "one": False, "png": save_png(im, work), "x": (W - tw) // 2,
                        "y": int(H * WCAP["y"] - th / 2), "w": tw, "h": th, "spin": wc.get("spin", 0) or 0})
    return out


def base_to_recording(work, src):
    """base second (the cut timeline) -> the recording's second, from the kept ranges"""
    if os.path.join(HERE, "review") not in sys.path:
        sys.path.append(os.path.join(HERE, "review"))       # edit.py lives with the panel
    import edit
    r = subprocess.run(["ffprobe", "-v", "error", "-show_entries", "format=duration", "-of", "csv=p=0", src], capture_output=True, text=True).stdout.strip()
    keep = edit.kept(work, float(r) if r else 0.0)

    def rec(tb):
        done = 0.0
        for a, b in keep:
            if tb < done + (b - a):
                return a + (tb - done)
            done += b - a
        return keep[-1][1] if keep else tb
    rec.keep = [[round(float(a), 4), round(float(b), 4)] for a, b in keep]
    return rec


def face_track(work, src, bl, W, H, FPS):
    """Auto bulge: the export finds the face on each frame from 0.6 s before the bulge (OpenCV Haar at half size) and smooths
    it (tt_pass.py track / auto_centre). Same here, on the recording's frames. Returns [[cx, cy, R, M0] per frame from the
    bulge's first frame], or None (no face finder, no recording: the export then uses the bulge's own spot too)."""
    import cv2
    import numpy as np
    try:
        cas = cv2.CascadeClassifier(cv2.data.haarcascades + "haarcascade_frontalface_default.xml")
    except AttributeError:
        return None
    if cas.empty() or not src or not os.path.isfile(src):
        return None
    a, b = float(bl[0]), float(bl[1])
    key = hashlib.sha1(json.dumps([bl, src, os.path.getmtime(src), W, H]).encode()).hexdigest()[:16]
    cache = os.path.join(work, "pops", "track_%s.json" % key)
    try:
        return json.load(open(cache))
    except (OSError, ValueError):
        pass
    rec = base_to_recording(work, src)
    first, end = max(0, int(np.ceil((a - 0.6) * FPS - 1e-9))), int(np.ceil(b * FPS - 1e-9))
    w2, h2 = W // 2, H // 2
    idx = [i for i in range(first, end) if a - 0.6 <= i / FPS < b]
    runs = []                                               # frames that follow each other in the recording: read in one go
    for i in idx:
        r = rec(i / FPS)
        if runs and abs(r - (runs[-1][1] + (len(runs[-1][2])) / FPS)) < 0.6 / FPS:
            runs[-1][2].append(i)
        else:
            runs.append([i, r, [i]])
    grays = {}
    for _, r0, frames in runs:
        raw = subprocess.run(["ffmpeg", "-v", "error", "-ss", "%.4f" % r0, "-i", src, "-frames:v", str(len(frames)),
                              "-vf", "fps=%d,scale=%d:%d:force_original_aspect_ratio=increase,crop=%d:%d,scale=%d:%d" % (FPS, W, H, W, H, w2, h2),
                              "-f", "rawvideo", "-pix_fmt", "gray", "-"], capture_output=True).stdout
        for k, i in enumerate(frames):
            if len(raw) >= (k + 1) * w2 * h2:
                grays[i] = np.frombuffer(raw[k * w2 * h2:(k + 1) * w2 * h2], np.uint8).reshape(h2, w2)
    trk, out = None, []
    for i in idx:
        t = i / FPS
        g = grays.get(i)
        if g is not None:
            fs = cas.detectMultiScale(g, 1.08, 3, minSize=(130, 130))
            if len(fs):
                x, y, w, h = max(fs, key=lambda r: r[2])
                c = np.array([(x + w / 2) * 2, (y + h / 2) * 2 + h * 0.08, w * 2], np.float32)
                trk = c if trk is None else 0.5 * trk + 0.5 * c
        if a <= t < b:
            if trk is None:
                out.append([bl[3], bl[4], (bl[6] + bl[7]) / 2, bl[5]])
            else:
                out.append([int(trk[0]), int(trk[1]), int(min(bl[7], max(bl[6], 0.8 * trk[2]))), bl[5]])
    try:
        json.dump(out, open(cache, "w"))
    except OSError:
        pass
    return out


def bulge_list(cfg, work, src, W, H, FX, FPS):
    """Bulges (fx.json): a round magnifying bump. [a, b] uses the video's face spot; [a, b, cx, cy, R, M0] its own;
    [a, b, "auto", fx, fy, M0, Rmin, Rmax] follows the face frame by frame (tt_pass.py)."""
    out = []
    BUL = FX["bulge"]
    fcx, fcy = cfg.get("face", [W / 2, H * 0.4])
    M0, R = cfg.get("M0", BUL["strength"]), cfg.get("R", BUL["radius"] * W)
    for bl in cfg.get("bulges", []):
        a, b = float(bl[0]), float(bl[1])
        if len(bl) > 2 and bl[2] == "auto":
            per = face_track(work, src, bl, W, H, FPS)
            out.append({"a": a, "b": b, "frames": per, "at": [bl[3], bl[4], (bl[6] + bl[7]) / 2, bl[5]]})
        elif len(bl) >= 6:
            out.append({"a": a, "b": b, "at": [float(x) for x in bl[2:6]]})
        else:
            out.append({"a": a, "b": b, "at": [float(fcx), float(fcy), float(R), float(M0)]})
    return out


def finish_layer(work, src=None):
    """The export's last picture step (tt_pass.py, fx.json) for the effects the engine draws so far: freezes (a frame
    held), shakes (the same random moves per frame, numpy RandomState(frame)) and the fade out. Times are on the cut
    timeline. Returns (finish, other kinds in fx.json the engine does not draw yet)."""
    import numpy as np
    import kit
    try:
        cfg = json.load(open(os.path.join(work, "fx.json"), encoding="utf-8"))
    except (OSError, ValueError):
        cfg = {}
    if not isinstance(cfg, dict):
        cfg = {}
    FPS, FX = gags.FPS, kit.STYLE["effects"]
    shakes = []
    for a, b, amp in cfg.get("shakes", []):
        moves = []
        for i in range(int(np.ceil(a * FPS - 1e-9)), int(np.ceil(b * FPS - 1e-9))):
            t = i / FPS
            if not (a <= t < b):
                continue
            k = 1 - (t - a) / (b - a)
            rng = np.random.RandomState(i)
            dx, dy = rng.uniform(-1, 1, 2) * amp * k
            ang = rng.uniform(-1, 1) * amp * 0.06 * k
            moves.append([i, round(float(dx), 3), round(float(dy), 3), round(float(ang), 4)])
        shakes.append(moves)
    W, H = gags.W, gags.H
    media = []                                              # pictures and clips the last step uses (flashes, stickers)
    flashes = []
    for a, n, p in cfg.get("flashes", []):
        clip = str(p).lower().endswith((".mp4", ".mov", ".webm", ".gif"))
        if os.path.isfile(p):
            flashes.append([float(a), int(n), p, clip])
            media.append({"file": p, "photo": not clip})
    stickers = []
    for st in cfg.get("stickers", []):
        if os.path.isfile(st.get("file", "")):
            clip = st["file"].lower().endswith((".mp4", ".mov", ".webm", ".gif"))
            stickers.append({"a": st["a"], "b": st["b"], "file": st["file"], "cx": st["cx"], "cy": st["cy"],
                             "w": st.get("w", FX["sticker"]["width"]), "wobble": st.get("wobble", FX["sticker"]["wobble"])})
            media.append({"file": st["file"], "photo": not clip})
    runs = []                                               # running words: the export's own word pictures (tt_pass.py)
    if cfg.get("runwords"):
        from PIL import Image, ImageDraw
        RUNW = FX["running_words"]
        font = kit.font("captions", int(H * RUNW["size"]))
        TEXT, EDGE = kit.color(FX["text_color"]), kit.color(FX["stroke_color"])
        d = os.path.join(work, "pops")
        os.makedirs(d, exist_ok=True)
        for t0, dur, text in cfg["runwords"]:
            pad = 12
            tw, th = int(font.getlength(text)) + 2 * pad, int(font.size * 1.5)
            im = Image.new("RGBA", (tw, th), (0, 0, 0, 0))
            ImageDraw.Draw(im).text((tw // 2, th // 2), text, font=font, fill=TEXT, anchor="mm", stroke_width=max(3, font.size // 14), stroke_fill=EDGE)
            name = "eng_%s_%dx%d.png" % (hashlib.sha1(im.tobytes()).hexdigest()[:16], tw, th)
            if not os.path.isfile(os.path.join(d, name)):
                im.save(os.path.join(d, name))
            runs.append({"a": t0, "b": t0 + dur, "png": name, "x": (W - tw) // 2, "y": int(H * cfg.get("run_y", RUNW["y"])) - th // 2, "w": tw, "h": th})
    words = word_pictures(cfg, work, W, H, FX)
    customs, cutouts = [], False
    for n, x in enumerate(cfg.get("custom") or []):         # effects the editor made: their preview.glsl draws them (preview and export)
        try:
            import customfx
            folder = customfx.folder_of(work, x[2])
            if customfx.wants_cutout(folder):               # needs the person cut-out: the export sends these frames to cutfx.py
                customs.append({"a": float(x[0]), "b": float(x[1]), "id": x[2], "cutout": True, "i": n})
                continue
            meta, _, glsl = customfx.read(folder, load=False)
            pp = customfx.settings(meta, x[3] if len(x) > 3 else None)
            pp = {k: [int(v[i:i + 2], 16) / 255 for i in (1, 3, 5)] if isinstance(v, str) else v for k, v in pp.items()}
            customs.append({"a": float(x[0]), "b": float(x[1]), "id": x[2], "glsl": glsl, "p": pp})
        except Exception as e:                              # a broken effect: the export leaves it out too
            print("engine custom effect left out:", type(e).__name__, e)
    bulges = bulge_list(cfg, work, src, W, H, FX, FPS)
    finish = {"freezes": [[round(float(t), 4), int(n)] for t, n in cfg.get("freezes", [])],
              "shakes": shakes, "shake_zoom": FX["shake_zoom"],
              "fadeout": list(cfg["fadeout"]) if cfg.get("fadeout") else None,
              "flashes": flashes, "gray": cfg.get("gray", []),
              "tint": [[a, b, FX["tints"][k]] for a, b, k in cfg.get("tint", []) if k in FX["tints"]],
              "minis": cfg.get("minis", []), "mini": FX["mini"],
              "endshrink": cfg.get("endshrink"), "ends": FX["end_shrink"], "steps": kit.STYLE["signature"]["step_shrink"]["scales"],
              "stickers": stickers, "sticker": FX["sticker"], "runwords": runs, "media": media,
              "speeds": [[float(x[0]), float(x[1]), float(x[2]), x[3] if len(x) > 3 else "shift"] for x in cfg.get("speeds", []) if float(x[2]) > 0],
              "hardcuts": [[float(a), float(b)] for a, b in cfg.get("hardcuts", [])],
              "wordcaps": words, "word": {"pop": FX["word_captions"]["pop"], "pop_seconds": FX["word_captions"]["pop_seconds"]},
              "bulges": bulges, "custom": customs}
    skip = {"freezes", "shakes", "fadeout", "face", "R", "M0", "preset", "crf", "run_y", "flashes", "gray", "tint", "minis",
            "endshrink", "stickers", "runwords", "speeds", "hardcuts", "wordcaps", "bulges", "custom"}
    other = {k for k, v in cfg.items() if v and k not in skip}
    if cutouts:
        other.add("custom effect with a cut-out")
    return finish, other


def main():
    work = ARGS[0]
    gags.FACE_CACHE = os.path.join(work, "face.json")
    try:
        captions = caption_layer(work, opt("--src"))
    except Exception as e:                                  # the video still draws without its captions; the reason is logged
        print("engine captions:", type(e).__name__, e)
        captions = None
    path = ARGS[1] if len(ARGS) > 1 and ARGS[1].endswith(".json") else os.path.join(work, "gags.json")
    try:
        raw = json.load(open(path, encoding="utf-8"))
    except (OSError, ValueError):
        raw = []
    keep, other, card_gags = [], set(), []
    for i, g in enumerate(raw if isinstance(raw, list) else []):
        t = g.get("type", "text" if "text" in g and "file" not in g else "media")
        drop = (t in ("media", "broll") and (((g.get("caption") or g.get("source")) and g.get("react")) or not os.path.isfile(str(g.get("file", ""))))) or any(k in g and not os.path.isfile(str(g[k])) for k in ("file", "card"))
        if t == "cards":                                    # made here, never by the old export
            if g.get("at") is not None and isinstance(g.get("files"), list):
                card_gags.append(dict(g, _i=i))
        elif t in SUPPORTED and g.get("at") is not None and not g.get("look") and not drop:
            keep.append(dict(g, _i=i))
        else:
            if not g.get("look"):                           # styled text is drawn with the captions
                other.add("picture with words or sound" if t in ("media", "broll") else t)
    items, inserts = [], []
    if keep:
        with tempfile.NamedTemporaryFile("w", suffix=".json", delete=False) as f:
            json.dump(keep, f)
        try:
            loaded = gags.load(f.name)
        finally:
            os.remove(f.name)
        for g in loaded:                                    # clips with their own sound: the video stops, the clip plays, the video goes on
            if g["sound"]:
                inserts.append({"at": float(g["at"]), "dur": float(g["dur"]), "file": g["file"], "src": float(g.get("src", 0.0))})
        order = sorted([g for g in loaded if not g["sound"]], key=lambda g: (g["type"] != "punch", g["type"] == "namepop"))
        for g in order:
            if g["type"] == "photopan":
                items.append(photopan_item(g))
            elif g["type"] == "box":
                items.append(box_item(g, work))
            elif g["type"] == "quote":
                items.append(quote_item(g, work))
            elif g["type"] == "sourcecard":
                items.append(card_item(g, work))
            elif g["type"] == "sourcebroll":
                items.append(sbroll_item(g, work))
            elif g["type"] in ("namepop", "tier"):
                try:
                    items.append(seq_item(g, work, opt("--src")))
                except (Exception, SystemExit) as e:          # can't be made here: the old export makes this video
                    print("engine %s left out:" % g["type"], type(e).__name__, e)
                    other.add(g["type"])
            elif g["type"] == "media":
                items.append(media_item(g, work))
            elif g["type"] in ("sharpzoom", "redzoom"):
                items.append(zoom_item(g))
            elif g["type"] == "punch":
                items.append(punch_item(g))
            elif g["type"] == "namecard":
                items.append(namecard_item(g, work))
            else:
                items.append(text_item(g, work))
    for g in card_gags:
        c = cards_item(g)
        if c["cards"]:
            items.append(c)
    if captions is None:
        other.add("captions")
    finish, more = finish_layer(work, opt("--src"))
    finish["media"] = finish.get("media", []) + [{"file": c["file"], "photo": True} for it in items if it["fx"] == "cards" for c in it["cards"]]
    other |= more
    finish["inserts"] = inserts                             # in the order the export splices them (gags.json order)
    finish["media"] = finish.get("media", []) + [{"file": x["file"], "photo": False} for x in inserts]
    cut = None
    if opt("--src") and os.path.isfile(opt("--src")):       # the cut timeline -> the recording, for reading the right frames
        try:
            rec = base_to_recording(work, opt("--src"))
            cut = rec.keep
        except Exception as e:
            print("engine keep:", type(e).__name__, e)
    finish["keep"] = cut
    if cut and opt("--src") and gags.H > gags.W and os.path.isfile(opt("--src")):   # a vertical video from a wide recording: where to crop
        try:
            import reframe
            finish["crop"] = reframe.crop_for(work, opt("--src"), cut)
        except Exception as e:
            print("engine crop:", type(e).__name__, e)
    return json.dumps({"w": gags.W, "h": gags.H, "fps": gags.FPS, "captions": captions or [], "items": items, "finish": finish,
                       "other": sorted(other)})


if __name__ == "__main__":
    import contextlib
    real = sys.stdout
    with contextlib.redirect_stdout(sys.stderr):           # the export code's own notes go to the log, not into the JSON
        out = main()
    real.write(out + "\n")
