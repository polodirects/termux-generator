"""Overlay pictures, clips, text pops, zooms and cards onto a 1080x1920 video (or 1920x1080 with PD_SIZE=1920x1080).
Every color, font, timing and size comes from style.json; a value written in gags.json overrides it for that one item.

usage: python -I gags.py <in.mp4> <out.mp4> <gags.json> [--crf N] [--preset P]      (use the Python that has Pillow)
  Normally you don't need this as a separate step: `build.py ... --gags gags.json` does the cut and all of
  these overlays in one go. Use gags.py alone only to add overlays to an already-rendered video.
gags.json: a list of items (all times are seconds on the cut timeline)
  {"file": "pic.jpg", "at": 5.1, "dur": 1.5}                                  picture
  {"file": "clip.mp4", "at": 25.1, "src": 3.7, "dur": 1.7}                    clip, muted
  {"file": "clip_sound.mp4", "at": 36.3, "src": 2.0, "dur": 2.5, "sound": true}  video pauses, clip plays full screen with audio
  {"type": "broll", "file": "broll.mp4", "at": 8.0, "dur": 3.0}               full screen, muted, cover-cropped
  {"type": "text", "text": "key words", "at": 12.2, "dur": 1.45}              text pop ("stack": true = big lines split on " / ")
  {"type": "slam", "text": "now", "at": 20.8, "dur": 0.95}                    huge word over a dimmed video
  {"type": "box", "text": "line one / line two", "at": 4.0}                   text in rounded boxes
  {"type": "namecard", "text": "Mark", "at": 2.0, "dur": 3, "cx": 0.3, "cy": 0.25}   a small name card at that spot (centre, 0-1 of the frame);
        "path": [[0, 0.3, 0.25], [1.5, 0.4, 0.22]] makes it follow a person: [seconds from its start, cx, cy]
  {"type": "punch", "at": 9.0}                                                hard punch-in on the face
  {"type": "sharpzoom", "at": 20.1, "until": 23.0}                            zoom on the face, holds until "until"
  {"type": "redzoom", "at": 12.4}                                             the same zoom with a color tint
  {"type": "photopan", "file": "photo.jpg", "at": 40.6, "dur": 5.0, "dir": "left"}   full-screen photo with a slow pan and zoom
  {"type": "namepop", "file": "person.jpg", "at": 10.0}                       photo cut-out that pops from behind the speaker
  {"type": "sourcecard", "file": "headline.png", "at": 23.5}                  a screenshot as a card ("crop", "pixelate" optional)
  {"type": "quote", "text": "the quote", "key": "word", "name": "Speaker", "at": 39.5}
  {"type": "sourcebroll", "file": "broll.jpg", "card": "headline.png", "at": 23.5}   full-screen picture or clip with a card on top
  {"type": "tier", "board": "board.png", "at": 6.0, "events": [{"op": "place", "row": "A", "pic": "x.png"}]}   tier board
Extra keys for pictures and clips: "slide" (slide in and out), "full" (fill the screen), "cx"/"cy" (centre, 0-1),
"maxw"/"maxh" (size caps in px), "caption", "source" (small source line under it).
Black bars baked into clips are cropped automatically.
"""
import json, math, os, re, subprocess, sys, tempfile, wave

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import jobs
import kit

FPS = 30
# Frame size: portrait 1080x1920 (default) or landscape 1920x1080 (env PD_SIZE=1920x1080, set by build.py --size landscape).
W, H = (1920, 1080) if os.environ.get("PD_SIZE", "").lower() in ("1920x1080", "landscape") else (1080, 1920)
LAND = W > H
ST = dict(kit.STYLE["gags"])      # all style values (style.json); its "landscape" block overrides them for 16:9
if LAND:
    for _k, _v in ST["landscape"].items():
        ST[_k] = {**ST.get(_k, {}), **_v}
MED, POP, SLM, ZM, PUN, NPS, CRD, QUO, BRL, TRS, BOX = (ST[k] for k in (
    "media", "pop", "slam", "zoom", "punch", "namepop", "card", "quote", "broll", "tier", "box"))
SHD = ST["shadow"]
GW, GH = MED["max_width"], MED["max_height"]
TEXT = kit.color(ST["text_color"])
POP_IN, POP_Y, POP_MAXW, POP_MAXSIZE = POP["in_seconds"], POP["y"], POP["max_width"], POP["max_size"]
SLAM_Y, SLAM_MAXW, SLAM_MAXSIZE, SLAM_DIM = SLM["y"], SLM["max_width"], SLM["max_size"], SLM["dim"]
SLIDE = MED["slide_seconds"]
RZ_SMOOTH_OUT = ZM["out"]
RZ_ZOOM, RZ_RAMP, RZ_HOLD, RZ_TINT = ZM["amount"], ZM["ramp"], ZM["hold"], ZM["tint_strength"]
RZ_AY, RZ_LEAD, RZ_FADE = ZM["aim_y"], ZM["tint_lead"], ZM["tint_fade"]
NP_IN, NP_OUT, NP_H, NP_RIGHT, NP_TOP, NP_START = (NPS[k] for k in ("in_seconds", "out_seconds", "height", "right", "top", "start_scale"))
CARD_FOLD, CARD_W, CARD_TOP = CRD["fold_seconds"], CRD["width"], CRD["top"]
Q_IN, Q_OUT, Q_Y, Q_MAXW, Q_SIZE = (QUO[k] for k in ("in_seconds", "out_seconds", "y", "max_width", "size"))
Q_LINES, Q_MARK, Q_BOTTOM = QUO["max_lines"], QUO["mark_scale"], QUO["bottom"]
Q_ACCENT = kit.color(ST["accent_color"])
BROLL_ZOOM, BROLL_DRIFT = BRL["zoom"], BRL["drift"]
_safe = kit.STYLE["gags"]["landscape"]["safe_area"]
SAFE_X, SAFE_Y, SAFE_BOTTOM = (_safe["x"] * W, _safe["y"] * H, _safe["bottom"]) if LAND else (0, 0, 0)
PUNCH_ZOOM, PUNCH_DUR = PUN["scale"], PUN["seconds"]
BOX_SIZE = BOX["size"]
EFFECTS = ("redzoom", "sharpzoom", "namepop", "sourcecard", "quote", "sourcebroll", "photopan", "slam", "tier")
FACE_CACHE = None     # path of face.json (written by prep.py in its own process, read here)
MASK_DIR = None       # folder of person masks m_<ms>.png written by prep.py (namepop)
FRAME_DUR = None      # length of the video on the cut timeline (s), set by gags.py main / build.py
FRAME_SOURCE = None   # function(t) -> PIL RGB frame of the main video at cut-timeline time t (name pop needs it)
CUTCACHE = os.path.join(kit.KIT, "work", "cutcache")
CLICK_FILE = os.path.join(kit.KIT, "sounds", "lib", "typewriter-click.wav")   # used by hook.py --typed; put your own file here
SRC_SIZE = ST["source_caption"]["size"]
IMG = (".jpg", ".jpeg", ".png", ".webp", ".bmp", ".gif")
ENC = ["-threads", "2", "-c:v", "libx264", "-pix_fmt", "yuv420p", "-r", str(FPS)]   # + -preset/-crf from the caller
DEFAULT_PRESET, DEFAULT_CRF = str(kit.STYLE["encode"]["preset"]), str(kit.STYLE["encode"]["crf"])
PROGRESS = os.path.join(kit.KIT, "review", "render_progress.py")


def reaction(g):
    """Turns a "reaction" entry into a still-standing picture or muted clip in its corner."""
    look = kit.STYLE["signature"]["reaction"]
    if not os.path.exists(g["file"]):
        sys.exit(f"reaction: missing file {g['file']}")
    bw = int(g.get("maxw") or look["width"] * W) // 2 * 2
    bh = int(bw * (look["height"] * H) / (look["width"] * W)) // 2 * 2
    corner = g.get("corner") or look["corner"]
    left = look["margin"] * W + bw / 2
    g.setdefault("cx", 0.5 if corner == "top-center" else (W - left) / W if corner == "top-right" else left / W)
    g.setdefault("cy", (look["top"] * H + bh / 2) / H)
    g.setdefault("dur", look["seconds"]); g.setdefault("src", 0.0)
    g.update(type="media", react={"w": bw, "h": bh, "blur": g.get("blur", look["blur"]), "dim": look["backdrop_brightness"]},
             maxw=bw, maxh=bh, slide=False, sound=False, img=g["file"].lower().endswith(IMG))


def load(spec):
    gags = sorted([g for g in json.load(open(spec, encoding="utf-8")) if g.get("type") != "cards"], key=lambda g: g["at"])   # picture cards: engine only
    for g in gags:
        g.setdefault("type", "text" if "text" in g and "file" not in g else "media")
        if g["type"] == "media" and not g.get("full"):
            g.setdefault("slide", MED["slide"])
        if g["type"] == "broll":      # full screen, muted, cover-cropped, starts at second "src" of the clip
            g["type"] = "media"; g["full"] = True; g.setdefault("src", 0.0)
            if not os.path.exists(g["file"]):
                sys.exit(f"broll: missing file {g['file']}")
            if float(g.get("bs", 1.0)) < 0.99 or abs(float(g.get("bx", 0.5)) - 0.5) > 0.01 or abs(float(g.get("by", 0.5)) - 0.5) > 0.01:
                g["box"] = (float(g.get("bx", 0.5)), float(g.get("by", 0.5)), min(1.0, max(0.2, float(g.get("bs", 1.0)))))
            if BRL["pan_images"] and not g.get("box") and os.path.splitext(g["file"])[1].lower() in (".png", ".jpg", ".jpeg", ".webp"):
                g["type"] = "photopan"
        if g["type"] == "reaction":      # a small clip or picture in a corner, a blurred copy of itself behind it
            reaction(g)
            continue
        if g["type"] == "punch":
            g["sound"], g["img"] = False, False
            g.setdefault("dur", PUNCH_DUR); g.setdefault("zoom", PUNCH_ZOOM)
            continue
        if g["type"] == "box":
            g["sound"], g["img"] = False, False
            g.setdefault("dur", BOX["seconds"])
            continue
        if g["type"] == "namecard":
            g["sound"], g["img"] = False, False
            g["text"] = " ".join(str(g.get("text", "")).split())[:40] or "Name"
            g["dur"] = min(max(float(g.get("dur", 3.0)), 0.5), 30.0)
            continue
        if g["type"] in ("redzoom", "sharpzoom"):
            g["sound"], g["img"] = False, False
            g.setdefault("ramp", RZ_RAMP); g.setdefault("hold", RZ_HOLD); g.setdefault("out", RZ_SMOOTH_OUT)
            if g["type"] == "sharpzoom":
                g.setdefault("smooth", ZM["smooth"])
            if "until" in g:      # cut-timeline second where the sentence ends: the zoom holds until then, then eases out
                g["hold"] = max(0.0, g["until"] - g["at"] - g.get("ramp", RZ_RAMP))
            g["dur"] = g["ramp"] + g["hold"] + g["out"]
            continue
        if g["type"] == "tier":      # tier board: see tier_frames()
            g["sound"], g["img"] = False, False
            for key in [g["board"]] + [e_["pic"] for e_ in g.get("events", []) if "pic" in e_]:
                if not os.path.exists(key):
                    sys.exit(f"tier: missing file {key}")
            if not g.get("hold_end"):
                g["dur"] = TIER_IN + sum(TIER_PLACE if e_["op"] == "place" else TIER_MOVE for e_ in g.get("events", [])) + TIER_HOLD + TIER_OUT
            continue
        if g["type"] in ("namepop", "sourcecard", "quote", "sourcebroll", "photopan"):
            g["sound"], g["img"] = False, False
            if g["type"] == "namepop":
                g.setdefault("noclear", not NPS["avoid_face"])
            g.setdefault("dur", {"namepop": NPS["seconds"], "sourcecard": CRD["seconds"], "quote": QUO["seconds"], "sourcebroll": BRL["seconds"], "photopan": BRL["seconds"]}[g["type"]])
            for key in ("file", "card"):
                if key in g and not os.path.exists(g[key]):
                    sys.exit(f"{g['type']}: missing file {g[key]}")
            continue
        if g["type"] in ("text", "slam"):
            g["sound"], g["img"] = False, False
            continue
        g["sound"] = g.get("sound", "_sound" in os.path.basename(g["file"]))
        g["img"] = g["file"].lower().endswith(IMG)
        if not g["img"]:
            g.setdefault("src", 0.0)          # a clip with no "src" starts at its first second (it used to crash the export)
        if g["sound"] and g["img"]:
            sys.exit(f"_sound picture makes no sense: {g['file']}")
    fx = [g for g in gags if g["type"] in EFFECTS]
    for a, b in zip(fx, fx[1:]):              # warn when two effects overlap
        if b["at"] < a["at"] + a["dur"]:
            print(f"WARNING: {a['type']} at {a['at']:.2f}s and {b['type']} at {b['at']:.2f}s overlap")
    return gags


def redzoom_filters(g, k, cur):
    """Filter lines for a zoom (with a tint for "redzoom") on the stream `cur`. Only the short window is processed, then overlaid."""
    A, ramp, hold = g["at"], g.get("ramp", RZ_RAMP), g.get("hold", RZ_HOLD)
    z, tint = g.get("zoom", RZ_ZOOM), g.get("tint", RZ_TINT)
    fc = get_face()   # aim the zoom at the face (the fixed point of the zoom); "ax"/"ay" override
    ax = g.get("ax", fc["cx"] / W if fc else 0.5); ay = g.get("ay", fc["cy"] / H if fc else RZ_AY)
    smooth = g.get("smooth", False)
    out = g.get("out", RZ_SMOOTH_OUT)
    t0 = max(0.0, A - RZ_LEAD); E = A + ramp + hold + out
    if not smooth and out > 0:
        p2 = f"max(0,min((t-{A + ramp + hold:.3f})/{out},1))"
        zexp = (f"(1+{z}*((1-pow(1-max(0,min((t-{A:.3f})/{ramp},1)),2))-{p2}*{p2}*(3-2*{p2})))")
    elif smooth:   # smoothstep in and smoothstep back out
        p1 = f"max(0,min((t-{A:.3f})/{ramp},1))"; p2 = f"max(0,min((t-{A + ramp + hold:.3f})/{out},1))"
        zexp = f"(1+{z}*({p1}*{p1}*(3-2*{p1})-{p2}*{p2}*(3-2*{p2})))"
    else:
        zexp = f"(1+{z}*(1-pow(1-max(0,min((t-{A:.3f})/{ramp},1)),2)))"
    # smooth zooms work at 2x resolution and scale down at the end, so the size/offset steps are sub-pixel (no jitter)
    hq = smooth or out > 0
    SS = 2 if hq else 1
    zoom = (f"{'scale=%d:%d:flags=bicubic,' % (W * 2, H * 2) if hq else ''}"
            f"scale=w='trunc({W * SS}*{zexp}/2)*2':h='trunc({H * SS}*{zexp}/2)*2':eval=frame:flags={'bicubic' if hq else 'bilinear'},"
            f"crop={W * SS}:{H * SS}:x='(iw-{W * SS})*{ax:.4f}':y='(ih-{H * SS})*{ay:.4f}'"
            f"{',scale=%d:%d:flags=lanczos' % (W, H) if hq else ''},setsar=1")
    kexp = f"({tint}*max(0,min((T-{t0:.3f})/{RZ_FADE},1)))"
    if out > 0:   # the tint fades out together with the smooth zoom out
        pt = f"max(0,min((T-{A + ramp + hold:.3f})/{out},1))"
        kexp = f"({kexp}*(1-{pt}*{pt}*(3-2*{pt})))"
    if g["type"] == "sharpzoom":   # no tint (effect 4): just the zoom
        return [
            f"{cur}split=2[rzb{k}][rzs{k}]",
            f"[rzs{k}]trim={t0:.3f}:{E:.3f},setpts=PTS-STARTPTS+{t0:.3f}/TB,{zoom}[rzk{k}]",
            f"[rzb{k}][rzk{k}]overlay=x=0:y=0:eof_action=pass:enable='between(t,{t0:.3f},{E - 0.001:.3f})'[o{k}]",
        ]
    return [
        f"{cur}split=2[rzb{k}][rzs{k}]",
        f"[rzs{k}]trim={t0:.3f}:{E:.3f},setpts=PTS-STARTPTS+{t0:.3f}/TB,format=rgb24,{zoom},split=2[rza{k}][rzc{k}]",
        f"[rzc{k}]colorchannelmixer=rr=1:gg={ZM['tint_green']}:bb={ZM['tint_blue']},lutrgb=r='clip(val+{ZM['tint_red_add']},0,255)'[rzt{k}]",
        f"[rza{k}][rzt{k}]blend=all_expr='A*(1-{kexp})+B*{kexp}'[rzk{k}]",
        f"[rzb{k}][rzk{k}]overlay=x=0:y=0:eof_action=pass:enable='between(t,{t0:.3f},{E - 0.001:.3f})'[o{k}]",
    ]


# ===================== name pop, cards, quote (pre-rendered RGBA frame sequences / filters) =====================
_face = {}


def get_face():
    """The face in this video: OpenCV frontal-face detector on 8 frames spread over the video, median of the hits.
    Returns {cx, cy, h, chin, chest} in frame pixels (cy = centre of the face box, chin = just under the mouth,
    chest = chin + 0.45 face heights), or None if fewer than 3 frames found a face (callers then use fixed defaults).
    """
    if "f" in _face:
        return _face["f"]
    if FACE_CACHE and os.path.exists(FACE_CACHE):
        _face["f"] = json.load(open(FACE_CACHE)) or None
        if _face["f"]:
            print(f"face: from {FACE_CACHE}")
        return _face["f"]
    import cv2, numpy as np
    res = None
    if FRAME_SOURCE is not None and FRAME_DUR:
        cas = cv2.CascadeClassifier(cv2.data.haarcascades + "haarcascade_frontalface_default.xml")
        boxes = []
        for i in range(8):
            fr = FRAME_SOURCE(FRAME_DUR * (i + 0.5) / 8)
            g = cv2.cvtColor(np.asarray(fr.resize((W // 2, H // 2))), cv2.COLOR_RGB2GRAY)
            fs = cas.detectMultiScale(g, 1.1, 5, minSize=(60, 60))
            if len(fs):
                boxes.append(max(fs, key=lambda b: b[2] * b[3]) * 2)
        if len(boxes) >= 3:
            x, y, w, h = [float(v) for v in np.median(np.array(boxes), axis=0)]
            res = dict(cx=x + w / 2, cy=y + h / 2, h=h, chin=y + 0.96 * h, chest=y + 0.96 * h + 0.45 * h)
            print(f"face: centre ({res['cx']:.0f}, {res['cy']:.0f}), chin y {res['chin']:.0f}, chest y {res['chest']:.0f} "
                  f"(found in {len(boxes)}/8 frames)")
        else:
            print(f"WARNING: no face found in this video ({len(boxes)}/8 frames): using fixed positions for zoom aim / quote card")
    _face["f"] = res
    if FACE_CACHE:
        json.dump(res, open(FACE_CACHE, "w"))
    return res


def ease_out_back(p, s=2.5):
    p = min(max(p, 0.0), 1.0) - 1
    return 1 + (s + 1) * p ** 3 + s * p ** 2


def write_seq(d, n, key_fn, draw_fn):
    """Write n full-frame RGBA PNGs to dir d as %04d.png. Frames with the same key share one file (hard link)."""
    import shutil
    os.makedirs(d, exist_ok=True); cache = {}
    for i in range(n):
        k = key_fn(i)
        if k not in cache:
            cache[k] = os.path.join(d, f"k{len(cache)}.png"); draw_fn(i).save(cache[k])
        dst = os.path.join(d, f"{i:04d}.png")
        try: os.link(cache[k], dst)
        except OSError: shutil.copy(cache[k], dst)
    return os.path.join(d, "%04d.png")


def grab_frame(video, t):
    """One RGB frame of `video` at time t, scaled to the output size (PIL)."""
    import io
    from PIL import Image
    raw = subprocess.run(["ffmpeg", "-v", "error", "-ss", f"{max(t, 0):.3f}", "-i", video, "-frames:v", "1",
                          "-vf", f"scale={W}:{H}:force_original_aspect_ratio=decrease,pad={W}:{H}:(ow-iw)/2:(oh-ih)/2",
                          "-f", "image2pipe", "-vcodec", "png", "-"], capture_output=True, check=True).stdout
    return Image.open(io.BytesIO(raw)).convert("RGB")


_session = {}


def low_mem_session(name):
    """rembg session with the lowest memory use: CPU only, no memory arena/pattern pre-allocation, 2 threads."""
    import onnxruntime as ort
    import extras
    extras.need()
    from rembg import new_session
    so = ort.SessionOptions()
    so.enable_cpu_mem_arena = False; so.enable_mem_pattern = False
    so.intra_op_num_threads = 2; so.inter_op_num_threads = 1
    return new_session(name, providers=["CPUExecutionProvider"], sess_opts=so)


def person_mask(frame):
    """The person mask (rembg u2net_human_seg, a few seconds per frame) as an 'L' image the size of the frame."""
    import extras
    extras.need()
    from rembg import remove
    if "s" not in _session:
        _session["s"] = low_mem_session("u2net_human_seg")
    return remove(frame.convert("RGB"), session=_session["s"], only_mask=True)


def get_mask(t):
    """Person mask at cut time t: the file prep.py wrote (MASK_DIR/m_<ms>.png), else computed here as a fallback."""
    from PIL import Image
    if MASK_DIR:
        p = os.path.join(MASK_DIR, f"m_{round(t * 1000)}.png")
        if os.path.exists(p):
            return Image.open(p).convert("L")
    return person_mask(FRAME_SOURCE(t))


def namepop_mask_times(g):
    """The two cut-timeline times a name pop needs the person mask at (pop-in settle, start of exit)."""
    a = g.get("abs_at", g["at"]); return [a + NP_IN, a + g["dur"] - NP_OUT]


def cutout_still(path):
    """Photo with its background removed ONCE (cached in CUTCACHE by name+mtime), cropped to the figure. Same firm-up as hook.py."""
    import numpy as np
    from PIL import Image
    os.makedirs(CUTCACHE, exist_ok=True)
    key = os.path.join(CUTCACHE, f"{os.path.basename(path)}_{int(os.path.getmtime(path))}.png")
    if os.path.exists(key):
        return Image.open(key).convert("RGBA")
    import extras
    extras.need()
    from rembg import remove
    from scipy import ndimage
    out = remove(Image.open(path).convert("RGB"), session=low_mem_session("isnet-general-use")).convert("RGBA")
    al = np.asarray(out.getchannel("A")).astype(np.float32)
    al = np.clip((al - 20) * 255 / 60, 0, 255)
    lab, n = ndimage.label(al > 0)
    if n > 1:
        sizes = ndimage.sum(np.ones_like(al), lab, range(1, n + 1))
        al = np.where(np.isin(lab, 1 + np.nonzero(sizes >= 0.02 * sizes.max())[0]), al, 0)
    al = np.where(ndimage.binary_fill_holes(al > 0) & (al == 0), 255, al)
    out.putalpha(Image.fromarray(al.astype(np.uint8)))
    out = out.crop(out.getchannel("A").getbbox())
    out.save(key + ".part.png")
    os.replace(key + ".part.png", key)
    return out


def scratch():
    """A scratch folder that is removed when this program ends (sweep.py removes the ones a killed program leaves)."""
    import atexit
    import shutil
    d = tempfile.mkdtemp()
    atexit.register(shutil.rmtree, d, True)
    return d


def namepop_frames(g, k, tmp):
    """NAME POP: a photo cut-out comes from behind the speaker to the top right with a bounce, holds, goes back.
    The person mask is used only while the sticker moves (2 masks per name pop). While it holds there is no cut-out:
    if the held sticker would cover the speaker it is moved (up / right) or shrunk until it does not."""
    import numpy as np
    from PIL import Image, ImageFilter
    if FRAME_SOURCE is None:
        sys.exit("namepop needs FRAME_SOURCE (set by gags.py main or build.py)")
    im0 = cutout_still(g["file"])
    A, D, nf = g["at"], g["dur"], max(1, round(g["dur"] * FPS))
    t_in, t_out = NP_IN, D - NP_OUT
    n_in, n_out0 = round(t_in * FPS), round(t_out * FPS)
    start = (round(W * NPS["start_x"]), round(H * NPS["start_y"]))   # behind the head
    Aabs = g.get("abs_at", A)                                    # absolute cut time (chunked renders shift "at")
    m_in = np.asarray(get_mask(Aabs + t_in), np.float32) / 255     # mask for the pop-in + the overlap check
    m_out = np.asarray(get_mask(Aabs + t_out), np.float32) / 255   # mask for the exit

    def build(h):
        w = round(im0.width * h / im0.height)
        mw = g.get("maxw", NPS["max_width"])
        if w > mw:
            w, h = mw, round(im0.height * mw / im0.width)
        im = im0.resize((w, h), Image.LANCZOS)
        sh = Image.new("RGBA", im.size, (0, 0, 0, 0)); sh.putalpha(im.getchannel("A").point(lambda v: v * NPS["shadow_alpha"] // 255))
        sh = sh.filter(ImageFilter.GaussianBlur(7))
        st = Image.new("RGBA", (w + 40, h + 40), (0, 0, 0, 0)); st.alpha_composite(sh, (24, 28)); st.alpha_composite(im, (10, 10))
        return st, w, h

    def place(st, x, y, sc):
        if sc != 1.0:
            st = st.resize((max(1, round(st.width * sc)), max(1, round(st.height * sc))), Image.LANCZOS)
        layer = Image.new("RGBA", (W, H), (0, 0, 0, 0))
        layer.alpha_composite(st, (max(0, x - st.width // 2), max(0, y - st.height // 2)),
                              (max(0, st.width // 2 - x), max(0, st.height // 2 - y)))
        return layer

    # choose the resting spot: default top right; if it covers the speaker, move up/right, then shrink
    base_h, best = g.get("h", NP_H), None
    if g.get("noclear"):   # fixed spot: may cover part of the head, but stays inside the frame
        st, w, h = build(base_h)
        right, top = g.get("right", NP_RIGHT), g.get("top", NP_TOP)
        best = (0.0, st, w, h, W - right - w // 2, top + h // 2, 1.0, top, right)
    for scale in (() if g.get("noclear") else (1.0, 0.9, 0.8, 0.7, 0.6)):
        st, w, h = build(round(base_h * scale))
        for top in (NP_TOP, 80, 50, 30):
            for right in (NP_RIGHT, 18, 4):
                cx, cy = W - right - w // 2, top + h // 2
                al = np.asarray(place(st, cx, cy, 1.0).getchannel("A"), np.float32) / 255
                over = float((al * m_in).sum() / max(1.0, al.sum()))
                if best is None or over < best[0]:
                    best = (over, st, w, h, cx, cy, scale, top, right)
                if over < 0.005:
                    break
            else:
                continue
            break
        else:
            continue
        break
    over, st, w, h, rcx, rcy, scale, top, right = best
    if g.get("noclear"):
        print(f"namepop {os.path.basename(g['file'])}: fixed spot (size {h}px tall, top {top}, right margin {right}), may cover the face")
    elif over >= 0.005:
        print(f"WARNING: namepop {os.path.basename(g['file'])}: could not clear the speaker even at {scale:.0%} size ({over:.0%} still overlaps): "
              f"it shows in front while it holds")
    elif (scale, top, right) != (1.0, NP_TOP, NP_RIGHT):
        print(f"namepop {os.path.basename(g['file'])}: moved to clear the speaker (size {scale:.0%}, top {top}, right margin {right})")
    rest = (rcx, rcy)

    def state(i):
        t = i / FPS
        if t < t_in:
            e = ease_out_back(t / t_in); sc = NP_START + (1 - NP_START) * e
            return (round(start[0] + (rest[0] - start[0]) * e), round(start[1] + (rest[1] - start[1]) * e), round(sc, 3))
        if t >= t_out:
            e = min((t - t_out) / NP_OUT, 1.0) ** 2; sc = 1 - (1 - NP_START) * e
            return (round(rest[0] + (start[0] - rest[0]) * e), round(rest[1] + (start[1] - rest[1]) * e), round(sc, 3))
        return (rest[0], rest[1], 1.0)

    def draw(i):
        x, y, sc = state(i); layer = place(st, x, y, sc)
        if i < n_in or i >= n_out0:     # cut the person out only while it moves
            m = m_in if i < n_in else m_out
            layer.putalpha(Image.fromarray((np.asarray(layer.getchannel("A"), np.float32) * (1 - m)).astype(np.uint8)))
        return layer

    return write_seq(os.path.join(tmp, f"np{k}"), nf, lambda i: i if (i < n_in or i >= n_out0) else "rest", draw)


def pixelate(im, boxes):
    from PIL import Image
    for x, y, w, h in boxes or []:
        reg = im.crop((x, y, x + w, y + h)); n = max(4, h // 3)
        reg = reg.resize((max(1, w // n), max(1, h // n)), Image.BILINEAR).resize((w, h), Image.NEAREST)
        im.paste(reg, (x, y))
    return im


def card_frames(g, k, tmp, lead=0.0, tail=0.0, shot=None, d=None):
    """SOURCE CARD frames: the screenshot as a rounded card near the top, folding open (from the top edge, ease-out)
    and closed. `lead`/`tail` = seconds at the start/end of the item with no card (slide-in/out of the B-roll)."""
    from PIL import Image, ImageDraw, ImageFilter
    im, cw, ch, x0, top = card_pic(g, shot)
    nf = max(1, round(g["dur"] * FPS)); D = g["dur"]

    def s_of(i):
        return card_fold(i / FPS, D, lead, tail)

    def draw(i):
        s = s_of(i); layer = Image.new("RGBA", (W, H), (0, 0, 0, 0))
        if s <= 0.01:
            return layer
        hh = max(2, round(ch * s)); c = im.resize((cw, hh), Image.LANCZOS)
        if s < 1:   # fold shading: darker while still folded
            dark = Image.new("RGBA", c.size, (0, 0, 0, round(110 * (1 - s)))); dark.putalpha(c.getchannel("A").point(lambda v: v * round(110 * (1 - s)) // 255))
            c = Image.alpha_composite(c, dark)
        layer.alpha_composite(card_shadow(c), (x0 - 40, top - 40)); layer.alpha_composite(c, (x0, top))
        return layer
    return write_seq(os.path.join(tmp, f"card{k}"), nf, lambda i: round(s_of(i), 3), draw)


def card_shadow(c):
    """The soft shadow under a source card picture (40 px margin all round)."""
    from PIL import Image, ImageFilter
    blk = Image.new("RGBA", c.size, (0, 0, 0, 90)); blk.putalpha(c.getchannel("A").point(lambda v: v * 90 // 255))
    sh = Image.new("RGBA", (c.width + 80, c.height + 80), (0, 0, 0, 0)); sh.alpha_composite(blk, (40, 46))
    return sh.filter(ImageFilter.GaussianBlur(12))


def card_fold(t, D, lead=0.0, tail=0.0):
    """How open a source card is at second t of the item: 0 (folded away) to 1 (open)."""
    if t < lead or t > D - tail:
        return 0.0
    if t < lead + CARD_FOLD:
        p = (t - lead) / CARD_FOLD; return 1 - (1 - p) ** 3
    if t > D - tail - CARD_FOLD:
        p = (D - tail - t) / CARD_FOLD; return max(0.0, 1 - (1 - p) ** 2) if p > 0 else 0.0
    return 1.0


def card_pic(g, shot=None):
    """The source card picture (rounded, RGBA) and where it sits: (picture, width, height, left, top)."""
    from PIL import Image, ImageDraw
    shot = shot or g["file"]
    im = Image.open(shot).convert("RGBA")
    if g.get("crop"):                      # [left, top, right, bottom] px of the screenshot, e.g. to drop a grey app bar
        im = im.crop(tuple(g["crop"]))
    bg = Image.new("RGBA", im.size, kit.color(CRD["color"])); bg.alpha_composite(im)
    im = pixelate(bg.convert("RGB"), g.get("pixelate")).convert("RGBA")
    cw = round(W * g.get("w", CARD_W)); ch = round(im.height * cw / im.width)
    mh = g.get("maxh", CRD["max_height"])
    if ch > mh:
        ch, cw = mh, round(im.width * mh / im.height)
    im = im.resize((cw, ch), Image.LANCZOS)
    mask = Image.new("L", im.size, 0); ImageDraw.Draw(mask).rounded_rectangle((0, 0, cw - 1, ch - 1), CRD["corner_radius"], fill=255); im.putalpha(mask)
    x0, top = g.get("x", (W - cw) // 2), g.get("top", max(CARD_TOP, (H - ch) // 2) if ch > cw else CARD_TOP)   # "x" = left edge in px (default centred); tall pictures are centred vertically
    return im, cw, ch, x0, top


def quote_frames(g, k, tmp):
    """QUOTE CARD frames (full-frame RGBA): text with big curly quote marks, the key word in the accent color, the name
    under it; bounce in, hold, slide off right. Vertical position = the chest in this video (from the face), unless "y" is given."""
    from PIL import Image
    base, cardw, cardh, cy, nlines, size = quote_card(g)
    D = g["dur"]; nf = max(1, round(D * FPS))

    def state(i):
        return quote_state(i / FPS, D, cardw)

    def draw(i):
        sc, al, dx = state(i); layer = Image.new("RGBA", (W, H), (0, 0, 0, 0))
        c = base.resize((max(1, round(cardw * sc)), max(1, round(cardh * sc))), Image.LANCZOS)
        if al < 1:
            c.putalpha(c.getchannel("A").point(lambda v: round(v * al)))
        x, y = (W - c.width) // 2 + dx, cy - c.height // 2
        if x < W:
            layer.alpha_composite(c, (max(0, x), max(0, y)), (max(0, -x), max(0, -y)))
        return layer
    print(f"quote: {nlines} line(s), size {size}px, centre y {cy}")
    return write_seq(os.path.join(tmp, f"q{k}"), nf, lambda i: state(i), draw)


def quote_state(t, D, cardw):
    """The quote card at second t of the item: (scale, opacity, push to the right in px)."""
    out_t = D - Q_OUT
    if t < Q_IN:
        p = t / Q_IN; return round(0.55 + 0.45 * ease_out_back(p, 2.2), 3), round(min(1.0, p / 0.35), 3), 0
    if t >= out_t:
        p = min((t - out_t) / Q_OUT, 1.0); return 1.0, 1.0, round(p ** 2 * (W * 0.5 + cardw / 2 + 60))
    return 1.0, 1.0, 0


def quote_card(g):
    """The quote card picture (with its shadow) and its centre height: (picture, width, height, centre y, lines, text size)."""
    from PIL import Image, ImageDraw, ImageFilter, ImageFont
    words = g["text"].strip().split(); key = (g.get("key") or "").lower().strip(".,!?\u201c\u201d\"'")
    OPEN, CLOSE = "\u201c", "\u201d"
    size = Q_SIZE
    while True:
        font = ImageFont.truetype(kit.font_path("text"), size); big = ImageFont.truetype(kit.font_path("text"), round(size * Q_MARK))
        ow, cw_ = big.getlength(OPEN) + 0.08 * size, big.getlength(CLOSE) + 0.08 * size
        lines, cur = [], ""
        for w_ in words:
            t = (cur + " " + w_).strip()
            if font.getlength(t) + (ow if not lines else 0) <= Q_MAXW * W - 2 * cw_ or not cur:
                cur = t
            else:
                lines.append(cur); cur = w_
        lines.append(cur)
        widths = [font.getlength(l) + (ow if i == 0 else 0) + (cw_ if i == len(lines) - 1 else 0) for i, l in enumerate(lines)]
        if (len(lines) <= Q_LINES and max(widths) <= Q_MAXW * W) or size <= QUO["min_size"]:
            break
        size -= 4
    asc = font.getmetrics()[0]; pitch = round(size * QUO["line_height"])
    cap_top = font.getbbox("H", anchor="ls")[1]
    mark_dy = cap_top - big.getbbox(OPEN, anchor="ls")[1]       # shift so the top of the big mark lines up with the top of the capitals
    lift = 0
    nm = ImageFont.truetype(kit.font_path("text"), round(size * QUO["name_scale"])); nmh = round(size * QUO["name_scale"] * 1.6) if g.get("name") else 0
    padx, pady = 40, 40
    cardw = round(max(widths)) + 2 * padx; cardh = round(lift) + pitch * len(lines) + nmh + 2 * pady
    card = Image.new("RGBA", (cardw, cardh), (0, 0, 0, 0)); d = ImageDraw.Draw(card)
    for i, l in enumerate(lines):
        base_y = pady + round(lift) + i * pitch + asc               # baseline of this line
        x = (cardw - widths[i]) / 2
        if i == 0:
            d.text((x, base_y + mark_dy), OPEN, font=big, fill=TEXT, anchor="ls"); x += ow
        for w_ in l.split(" "):
            col = Q_ACCENT if w_.lower().strip(".,!?\u201c\u201d\"'") == key and key else TEXT
            d.text((x, base_y), w_, font=font, fill=col, anchor="ls"); x += font.getlength(w_ + " ")
        if i == len(lines) - 1:
            d.text((x - font.getlength(" ") + 0.08 * size, base_y + mark_dy), CLOSE, font=big, fill=TEXT, anchor="ls")
    if g.get("name"):
        n = "-" + g["name"]; d.text(((cardw - nm.getlength(n)) / 2, pady + round(lift) + pitch * len(lines) + 4), n, font=nm, fill=TEXT)
    sh = Image.new("RGBA", card.size, (0, 0, 0, 0)); sh.putalpha(card.getchannel("A").point(lambda v: v * SHD["alpha"] // 255))
    sh = sh.filter(ImageFilter.GaussianBlur(SHD["blur"])); base = Image.new("RGBA", card.size, (0, 0, 0, 0)); base.alpha_composite(sh, tuple(SHD["offset"])); base.alpha_composite(card)
    if "y" in g:
        cy = round(g["y"] * H)
    else:
        fc = get_face(); cy = round(fc["chest"]) if fc else round(Q_Y * H)
    cy = max(cardh // 2 + 40, min(cy, Q_BOTTOM - cardh // 2))     # keep it on screen, above the app buttons at the bottom
    return base, cardw, cardh, cy, len(lines), size


# ---------------- TIER BOARD ----------------
TIER_IN, TIER_OUT, TIER_HOLD, TIER_POP, TIER_FLY, TIER_MOVE = (TRS[k] for k in (
    "in_seconds", "out_seconds", "hold_seconds", "pop_seconds", "fly_seconds", "move_seconds"))
TIER_PAUSE = TRS["pause_seconds"]
TIER_PLACE = TIER_POP + TIER_PAUSE + TIER_FLY          # picture pops at the centre, then flies into its row
TIER_ROWS = "SABCD"
TIER_STATE = {"rows": {r: [] for r in TIER_ROWS}}    # the board keeps every picture once placed, all video long (rows -> picture files)
_TIER_PICS = {}


def tier_frames(g, k, tmp):
    """The board (a square image, label column on the left about a quarter wide, five equal rows S A B C D) slides up over
    the lower part of the frame, each new picture pops at the screen centre and flies into its row, then the board slides down.
    Events: [{"op": "place", "row": "D", "pic": file}, {"op": "move", "pic": file, "to": "B"}]. "hold_end": true = stays to the end."""
    from PIL import Image, ImageFilter
    board = Image.open(g["board"]).convert("RGBA")
    fc = get_face(); chin = fc["chin"] if fc else 880
    s_ = min(1.08, (H - (chin + 10)) / board.height)
    bimg = board.resize((round(board.width * s_), round(board.height * s_)), Image.LANCZOS)
    bl, top = (W - bimg.width) // 2, H - bimg.height
    row_h = bimg.height / 5; ps = round(row_h * 0.88); gap = 8 * s_; big = TRS["pop_size"]
    ox = bl + 251 * s_ + 10 * s_

    def sprite(path, size):
        key = (path, size)
        if key not in _TIER_PICS:
            im = Image.open(path).convert("RGBA"); sq = min(im.size)
            im = im.crop(((im.width - sq) // 2, 0 if im.height > im.width else (im.height - sq) // 2, (im.width - sq) // 2 + sq, (0 if im.height > im.width else (im.height - sq) // 2) + sq)) if im.width != im.height else im
            im = im.resize((size, size), Image.LANCZOS)
            sh = Image.new("RGBA", (size + 40, size + 40), (0, 0, 0, 0)); blk = Image.new("RGBA", im.size, (0, 0, 0, 120)); sh.alpha_composite(blk, (22, 25))
            sh = sh.filter(ImageFilter.GaussianBlur(6)); sh.alpha_composite(im, (20, 20)); _TIER_PICS[key] = sh
        return _TIER_PICS[key]

    def slots(rows):
        out = {}
        for r, lst in rows.items():
            for n, p in enumerate(lst):
                out[p] = (ox + n * (ps + gap), top + (TIER_ROWS.index(r) + 0.5) * row_h - ps / 2)
        return out

    rows = {r: list(v) for r, v in TIER_STATE["rows"].items()}
    segs = []; t0 = TIER_IN                                   # (start, end, kind, data, slots_before, slots_after)
    for e_ in g.get("events", []):
        before = slots(rows)
        if e_["op"] == "place":
            rows[e_["row"]].append(e_["pic"]); segs.append((t0, t0 + TIER_PLACE, "place", e_["pic"], before, slots(rows))); t0 += TIER_PLACE
        else:
            for r in rows:
                if e_["pic"] in rows[r]: rows[r].remove(e_["pic"])
            rows[e_["to"]].append(e_["pic"]); segs.append((t0, t0 + TIER_MOVE, "move", e_["pic"], before, slots(rows))); t0 += TIER_MOVE
    final = slots(rows); TIER_STATE["rows"] = rows
    D = g["dur"]; n = max(1, round(D * FPS))
    out_start = D if g.get("hold_end") else D - TIER_OUT
    ease = lambda x: 1 - (1 - min(1, max(0, x))) ** 3

    def state(i):
        t = i / FPS
        if t < TIER_IN: by = H - (H - top) * ease(t / TIER_IN)
        elif t > out_start: by = top + (H - top) * (min(1, (t - out_start) / TIER_OUT)) ** 2
        else: by = top
        by = round(by, 1)
        pos = dict(segs[0][4]) if segs else dict(final)
        for st, en, kind, p, b, a in segs:                    # positions at time t
            if t >= en: pos = dict(a)
            elif t >= st:
                if kind == "move":
                    u = ease((t - st) / TIER_MOVE); pos = {q: (b.get(q, a[q])[0] + (a[q][0] - b.get(q, a[q])[0]) * u, b.get(q, a[q])[1] + (a[q][1] - b.get(q, a[q])[1]) * u) for q in a}
                else:
                    pos = dict(b)
        pop = None
        for st, en, kind, p, b, a in segs:
            if kind == "place" and st <= t < en:
                tl = t - st
                if tl < TIER_POP:
                    u = ease(tl / TIER_POP); sc = 0.35 + 0.65 * u; pop = (p, round(W / 2, 1), round(H / 2, 1), round(big * sc))
                elif tl < TIER_POP + TIER_PAUSE:
                    pop = (p, round(W / 2, 1), round(H / 2, 1), big)
                else:
                    u = ease((tl - TIER_POP - TIER_PAUSE) / TIER_FLY); sz = big + (ps - big) * u
                    cx = W / 2 + (a[p][0] + ps / 2 - W / 2) * u; cy = H / 2 + (a[p][1] + ps / 2 - H / 2) * u
                    pop = (p, round(cx, 1), round(cy, 1), round(sz))
                pos.pop(p, None)
            elif kind == "place" and t < st:
                pos.pop(p, None)
        return (by, tuple(sorted((p, round(x, 1), round(y, 1)) for p, (x, y) in pos.items())), pop)

    def draw(i):
        by, pos, pop = state(i)
        im = Image.new("RGBA", (W, H), (0, 0, 0, 0)); im.alpha_composite(bimg, (bl, round(by)))
        for p, x, y in pos:
            sp = sprite(p, ps); im.alpha_composite(sp, (round(x - 20), round(y - 20 + (by - top))))
        if pop:
            p, cx, cy, sz = pop; sp = sprite(p, max(8, sz)); im.alpha_composite(sp, (round(cx - sp.width / 2), round(cy - sp.height / 2)))
        return im

    return write_seq(os.path.join(tmp, f"tier{k}"), n, state, draw)


def fx_filters(g, k, cur, inputs, f, tmp):
    """Add effects 3, 5, 6, 7 to the graph; returns the new current video label."""
    A, E = g["at"], g["at"] + g["dur"]
    if g["type"] == "sourcebroll":
        idx = n_inputs(inputs); D = g["dur"]
        is_img = g["file"].lower().endswith(IMG)
        if is_img:
            inputs += ["-loop", "1", "-framerate", str(FPS), "-t", f"{D:.3f}", "-i", g["file"]]
            pre = f"[{idx}:v]"
        else:      # a clip: use the seconds starting at "src" (muted, black bars cropped)
            g.setdefault("src", 0.0)
            inputs += ["-threads", "1", "-ss", f"{g['src']:.3f}", "-t", f"{D:.3f}", "-i", g["file"]]
            pre = f"[{idx}:v]fps={FPS},{autocrop(g)}"
        fx = g.get("fx", 0.5)                      # which part of a wide picture/clip the drift is centred on (0..1)
        dr = f"min(iw-{W}\\,{BROLL_DRIFT})"        # total drift in px (the whole spare width for a 9:16 picture, capped for wide ones)
        xexp = f"min(max({fx}*(iw-{W})-{dr}/2\\,0)\\,iw-{W}-{dr})+{dr}*(1-cos(PI*t/{D:.3f}))/2"
        if g.get("fx_keys"):   # follow the action: [[seconds into the clip, fx 0..1], ...], linear between the keys, no extra drift
            ks = g["fx_keys"]; ex = f"{ks[-1][1]}"
            for (t0, a0), (t1, a1) in reversed(list(zip(ks, ks[1:]))):
                ex = f"if(lt(t,{t1}),{a0}+({a1}-{a0})*(t-{t0})/({t1}-{t0}),{ex})"
            xexp = f"({ex})*(iw-{W})"
        f.append(f"{pre}scale={math.ceil(W * BROLL_ZOOM)}:{math.ceil(H * BROLL_ZOOM)}:force_original_aspect_ratio=increase,"
                 f"crop={W}:{H}:x='{xexp}':y='(ih-{H})/2',"
                 f"setsar=1,format=rgba,setpts=PTS-STARTPTS+{A:.3f}/TB[br{k}]")
        xe = (f"if(lt(t,{A + SLIDE:.3f}),-w+((W-w)/2+w)*(1-pow(1-(t-{A:.3f})/{SLIDE},2)),"
              f"if(gt(t,{E - SLIDE:.3f}),(W-w)/2+(W-(W-w)/2)*pow((t-{E - SLIDE:.3f})/{SLIDE},2),(W-w)/2))")
        f.append(f"{cur}[br{k}]overlay=x='{xe}':y=0:eval=frame:eof_action=pass:enable='between(t,{A:.3f},{E:.3f})'[ob{k}]")
        cur = f"[ob{k}]"
        frames = card_frames(g, k, tmp, lead=SLIDE, tail=SLIDE, shot=g["card"])
    elif g["type"] == "photopan":
        # PHOTO PAN: a photo full screen (cover), hard cut in, slow ease-in-out pan and zoom until it ends.
        # "dir": "left" (default) pans one way, anything else the other.
        idx = n_inputs(inputs); D = g["dur"]; N = max(2, round(D * FPS))
        inputs += ["-i", g["file"]]
        zm = g.get("zoom", BRL["pan_zoom"])
        e = f"(1-cos(PI*on/{N - 1}))/2"
        xe = f"(iw-iw/zoom)*{e}" if g.get("dir", "left") == "left" else f"(iw-iw/zoom)*(1-{e})"
        f.append(f"[{idx}:v]scale={W * 2}:{H * 2}:force_original_aspect_ratio=increase:flags=lanczos,crop={W * 2}:{H * 2},"
                 f"zoompan=z='1+{zm}*{e}':x='{xe}':y='(ih-ih/zoom)/2':d={N}:s={W}x{H}:fps={FPS},"
                 f"setsar=1,format=rgba,setpts=PTS-STARTPTS+{A:.3f}/TB[pp{k}]")
        f.append(f"{cur}[pp{k}]overlay=x=0:y=0:eof_action=pass:enable='between(t,{A:.3f},{E:.3f})'[o{k}]")
        return f"[o{k}]"
    elif g["type"] == "sourcecard":
        frames = card_frames(g, k, tmp)
    elif g["type"] == "quote":
        frames = quote_frames(g, k, tmp)
    elif g["type"] == "tier":
        frames = tier_frames(g, k, tmp)
    else:
        frames = namepop_frames(g, k, tmp)
    idx = n_inputs(inputs)
    inputs += ["-framerate", str(FPS), "-i", frames]
    f.append(f"[{idx}:v]format=rgba,setpts=PTS-STARTPTS+{A:.3f}/TB[fx{k}]")
    f.append(f"{cur}[fx{k}]overlay=x=0:y=0:eof_action=pass:enable='between(t,{A:.3f},{E:.3f})'[o{k}]")
    return f"[o{k}]"


def autocrop(g):
    """Crop black bars baked into a clip (most common cropdetect result over the used seconds)."""
    log = subprocess.run(["ffmpeg", "-hide_banner", "-ss", f"{g['src']:.3f}", "-t", f"{g['dur']:.3f}", "-i", g["file"],
                          "-vf", "cropdetect=24:2:0", "-f", "null", "-"], capture_output=True, text=True).stderr
    found = re.findall(r"crop=(\d+):(\d+):(\d+):(\d+)", log)
    if not found:
        return ""
    w, h, x, y = max(set(found), key=found.count)
    vw, vh = map(int, subprocess.check_output(["ffprobe", "-v", "error", "-select_streams", "v:0", "-show_entries",
                                               "stream=width,height", "-of", "csv=p=0", g["file"]]).decode().split(",")[:2])
    if int(w) * int(h) < 0.97 * vw * vh:
        print(f"autocrop {os.path.basename(g['file'])}: {vw}x{vh} -> {w}x{h}")
        return f"crop={w}:{h}:{x}:{y},"
    return ""


def slam_scale(t):
    """Grow from the start scale to the peak (ease out), settle to 100%, then hold."""
    grow, settle = SLM["grow_seconds"], SLM["settle_seconds"]
    if t < grow:
        p = t / grow; return SLM["start_scale"] + (SLM["peak_scale"] - SLM["start_scale"]) * (1 - (1 - p) ** 2)
    if t < grow + settle:
        p = (t - grow) / settle; return SLM["peak_scale"] - (SLM["peak_scale"] - 1) * p
    return 1.0


def text_pop_word(g):
    """The finished word picture of a text pop or slam (shadow included), and its centre height (0-1 of the frame).
    The app's preview shows this same picture, so it looks the way the export draws it."""
    from PIL import Image, ImageDraw, ImageFilter, ImageFont
    slam = g["type"] == "slam"
    stacked = (not slam) and g.get("stack", POP["stacked"])
    pad = 40
    if stacked:
        # stacked: big centred lines. " · " or " / " in the text = forced line break; long parts wrap.
        import re as _re
        parts = [p.strip() for p in _re.split(r"\s*[·/]\s*", g["text"]) if p.strip()]
        size = g.get("size", POP["stacked_size"])
        maxw = POP["stacked_max_width"] * W
        while True:
            font = ImageFont.truetype(kit.font_path("text"), size)
            lines = []
            for part in parts:
                cur = ""
                for wd in part.split():
                    t_ = (cur + " " + wd).strip()
                    if cur and font.getbbox(t_)[2] - font.getbbox(t_)[0] > maxw:
                        lines.append(cur); cur = wd
                    else:
                        cur = t_
                if cur: lines.append(cur)
            ws = [font.getbbox(x)[2] - font.getbbox(x)[0] for x in lines]
            lh = int(size * POP["stacked_line_height"])
            if (max(ws) <= maxw and len(lines) * lh <= POP["stacked_max_height"] * H) or size <= POP["stacked_min_size"]:
                break
            size -= 6
        base = Image.new("RGBA", (max(ws) + 2 * pad, len(lines) * lh + 2 * pad), (0, 0, 0, 0))
        dr = ImageDraw.Draw(base)
        for i, (x_, w_) in enumerate(zip(lines, ws)):
            bb = font.getbbox(x_)
            dr.text((pad + (max(ws) - w_) / 2 - bb[0], pad + i * lh), x_, font=font, fill=kit.color(g["color"]) if g.get("color") else TEXT)
    else:
        size = g.get("size", SLAM_MAXSIZE if slam else POP_MAXSIZE)
        while True:
            font = ImageFont.truetype(kit.font_path("text"), size)
            l, t, r, b = font.getbbox(g["text"])
            if r - l <= (SLAM_MAXW if slam else POP_MAXW) * W or size <= POP["min_size"]:
                break
            size -= 4
        base = Image.new("RGBA", (r - l + 2 * pad, b - t + 2 * pad), (0, 0, 0, 0))
        ImageDraw.Draw(base).text((pad - l, pad - t), g["text"], font=font, fill=kit.color(g["color"]) if g.get("color") else TEXT)
    sh = Image.new("RGBA", base.size, (0, 0, 0, 0)); sh.putalpha(base.getchannel("A").point(lambda v: v * SHD["alpha"] // 255))
    sh = sh.filter(ImageFilter.GaussianBlur(SHD["blur"]))
    word = Image.new("RGBA", base.size, (0, 0, 0, 0)); word.alpha_composite(sh, tuple(SHD["offset"])); word.alpha_composite(base)
    return word, (SLAM_Y if slam else (g.get("y", POP["stacked_y"]) if stacked else g.get("y", POP_Y)))


def text_pop_frames(g, k, tmp):
    """Pre-render a text pop or slam as full-frame RGBA PNGs."""
    from PIL import Image
    slam = g["type"] == "slam"
    word, y = text_pop_word(g)
    d = os.path.join(tmp, f"pop{k}"); os.makedirs(d)
    n = max(1, round(g["dur"] * FPS))
    for i in range(n):
        if slam:
            sc = slam_scale(i / FPS)
        else:
            p = min(1.0, (i / FPS) / POP_IN)
            if g.get("out_anim", POP["out_animation"]):      # the same animation reversed on the way out
                p = min(p, max(0.0, (g["dur"] - i / FPS) / POP_IN))
            e = 1 - (1 - p) ** 3
            sc = POP["start_scale"] + (1 - POP["start_scale"]) * e
        im = word.resize((max(1, round(word.width * sc)), max(1, round(word.height * sc))), Image.LANCZOS)
        frame = Image.new("RGBA", (W, H), (0, 0, 0, 0))
        frame.alpha_composite(im, ((W - im.width) // 2 if g.get("x", 0.5) == 0.5 else round(g["x"] * W - im.width / 2), round(y * H - im.height / 2)))   # "x": moved in the preview (0.5 = centre)
        frame.save(os.path.join(d, f"{i:04d}.png"))
    return os.path.join(d, "%04d.png")


def namecard_card(g):
    """The name card's label picture (dark rounded label, green bar, the name) and its text size. The app's one engine
    draws this same picture."""
    from PIL import Image, ImageDraw, ImageFont
    size = round(float(g.get("size", 1.0)) * 0.034 * H)
    font = ImageFont.truetype(kit.font_path("text"), size)
    l, t, r, b = font.getbbox(g["text"])
    padx, pady, bar = round(size * 0.55), round(size * 0.38), round(size * 0.14)
    w, h = r - l + 2 * padx + bar, b - t + 2 * pady
    while w > 0.8 * W and size > 14:                         # a long name is made smaller, never cut off
        size -= 4
        font = ImageFont.truetype(kit.font_path("text"), size)
        l, t, r, b = font.getbbox(g["text"])
        padx, pady, bar = round(size * 0.55), round(size * 0.38), round(size * 0.14)
        w, h = r - l + 2 * padx + bar, b - t + 2 * pady
    card = Image.new("RGBA", (w, h), (0, 0, 0, 0))
    d = ImageDraw.Draw(card)
    rad = h // 3
    d.rounded_rectangle((0, 0, w - 1, h - 1), radius=rad, fill=(8, 9, 10, 215))
    d.rounded_rectangle((0, 0, bar + rad, h - 1), radius=rad, fill=(47, 181, 138, 255))
    d.rectangle((bar, 0, bar + rad + 2, h - 1), fill=(8, 9, 10, 215))
    d.text((bar + padx - l, pady - t), g["text"], font=font, fill=kit.color(g["color"]) if g.get("color") else TEXT)
    return card, size


def namecard_frames(g, k, tmp):
    """A name card as full-frame RGBA PNGs: a dark rounded label with a green bar and the name, fading in and out.
    g["cx"], g["cy"] = its centre (0-1 of the frame; default left of centre, upper third); g["path"] = [[sec, cx, cy], ...] moves it."""
    from PIL import Image
    card, size = namecard_card(g)
    w, h = card.size
    path = sorted([float(a), float(x), float(y)] for a, x, y in (g.get("path") or []))

    def spot(sec):
        if not path:
            return float(g.get("cx", 0.3)), float(g.get("cy", 0.25))
        if sec <= path[0][0]:
            return path[0][1], path[0][2]
        for p, q in zip(path, path[1:]):
            if sec <= q[0]:
                u = (sec - p[0]) / max(q[0] - p[0], 1e-6)
                return p[1] + (q[1] - p[1]) * u, p[2] + (q[2] - p[2]) * u
        return path[-1][1], path[-1][2]

    dd = os.path.join(tmp, f"nc{k}"); os.makedirs(dd)
    n = max(1, round(g["dur"] * FPS))
    fade = 0.25
    for i in range(n):
        sec = i / FPS
        a = min(1.0, sec / fade, max(0.0, (g["dur"] - sec) / fade))
        e = 1 - (1 - a) ** 3
        cx, cy = spot(sec)
        im = card.copy()
        im.putalpha(card.getchannel("A").point(lambda v: round(v * e)))
        x = min(max(round(cx * W - w / 2), 8), W - w - 8)
        y = min(max(round(cy * H - h / 2 + (1 - e) * size * 0.4), 8), H - h - 8)
        frame = Image.new("RGBA", (W, H), (0, 0, 0, 0))
        frame.alpha_composite(im, (x, y))
        frame.save(os.path.join(dd, f"{i:04d}.png"))
    return os.path.join(dd, "%04d.png")


def make_default_click(path):
    """Synthesize the default typewriter click (short noise burst + 2 kHz tick, ~15 ms, mono 44.1 kHz WAV)."""
    import numpy as np
    sr = 44100; n = int(0.015 * sr); t = np.arange(n) / sr
    c = (np.random.default_rng(7).standard_normal(n) * 0.6 + np.sin(2 * np.pi * 1800 * t)) * np.exp(-t / 0.003)
    pcm = (np.clip(c / np.abs(c).max() * 0.9, -1, 1) * 32767).astype("<i2")
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with wave.open(path, "wb") as w:
        w.setnchannels(1); w.setsampwidth(2); w.setframerate(sr); w.writeframes(pcm.tobytes())


def click_track(times, at, path, vol=None):
    """One click per letter, using the file CLICK_FILE (swap it for any wav/mp3/m4a; a simple click is made if missing).
    Each click is the file as-is with a small random gain (fixed seed). Output: 44.1 kHz stereo WAV from 0
    (the caller delays it by `at`)."""
    import numpy as np
    vol = ST["click_volume"] if vol is None else vol
    if not os.path.exists(CLICK_FILE):
        make_default_click(CLICK_FILE)
    sr, rng = 44100, np.random.default_rng(7)
    raw = subprocess.run(["ffmpeg", "-v", "error", "-i", CLICK_FILE, "-ac", "1", "-ar", str(sr), "-f", "f32le", "-"],
                         capture_output=True, check=True).stdout
    click = np.frombuffer(raw, np.float32).astype(float)
    click = click / max(1e-9, np.abs(click).max())
    out = np.zeros(int(times[-1] * sr) + len(click) + 1)
    for ti in times:
        i = int(ti * sr); out[i:i + len(click)] += click * rng.uniform(0.8, 1.0)
    out = np.clip(out / max(1e-9, np.abs(out).max()) * vol, -1, 1)
    pcm = (np.stack([out, out], 1) * 32767).astype("<i2")
    with wave.open(path, "wb") as w:
        w.setnchannels(2); w.setsampwidth(2); w.setframerate(sr); w.writeframes(pcm.tobytes())
    return path


def punch_filters(g, k, cur):
    """Punch-in: hard cut to g["zoom"] on the face for g["dur"] s, hard cut back. No animation."""
    A, E, z = g["at"], g["at"] + g["dur"], g["zoom"]
    fc = get_face()
    ax = g.get("ax", fc["cx"] / W if fc else 0.5); ay = g.get("ay", fc["cy"] / H if fc else PUN["aim_y"])
    zw, zh = int(W * z / 2) * 2, int(H * z / 2) * 2
    return [
        f"{cur}split=2[pib{k}][pis{k}]",
        f"[pis{k}]trim={A:.3f}:{E:.3f},setpts=PTS-STARTPTS+{A:.3f}/TB,scale={zw}:{zh}:flags=lanczos,"
        f"crop={W}:{H}:x='(iw-{W})*{ax:.4f}':y='(ih-{H})*{ay:.4f}',setsar=1[pik{k}]",
        f"[pib{k}][pik{k}]overlay=x=0:y=0:eof_action=pass:enable='between(t,{A:.3f},{E - 0.001:.3f})'[o{k}]",
    ]


def box_frame(g, k, tmp):
    """Statement in rounded boxes that hug each line. One full-frame RGBA PNG (hard cut in/out).
    g["text"] lines split on " / " or newline; g["y"] = centre of the block (0-1)."""
    from PIL import Image, ImageDraw, ImageFont
    lines = [x.strip() for x in re.split(r"\s*/\s*|\n", g["text"]) if x.strip()]
    size = g.get("size", BOX_SIZE)
    maxw = (0.80 if LAND else 0.90) * W
    while True:
        font = ImageFont.truetype(kit.font_path("box"), size)
        ws = [font.getbbox(x)[2] - font.getbbox(x)[0] for x in lines]
        if max(ws) + 2 * 22 <= maxw or size <= 24:
            break
        size -= 2
    asc, desc = font.getmetrics(); lh = asc + desc; padx, pady, gap = 22, 10, 8
    bh = lh + 2 * pady; total = len(lines) * bh + (len(lines) - 1) * gap
    cy = g.get("y", BOX["y"]) * H
    top = min(max(cy - total / 2, SAFE_Y), H - SAFE_BOTTOM - total)    # keep inside the safe area (landscape)
    im = Image.new("RGBA", (W, H), (0, 0, 0, 0)); d = ImageDraw.Draw(im)
    for i, (x, w) in enumerate(zip(lines, ws)):
        y0 = top + i * (bh + gap); x0 = (W - w) / 2 - padx
        d.rounded_rectangle((x0, y0, x0 + w + 2 * padx, y0 + bh), radius=bh // 3, fill=kit.color(BOX["box_color"], BOX["box_alpha"]))
        d.text((W / 2, y0 + pady), x, font=font, fill=kit.color(BOX["text_color"]), anchor="ma")
    p = os.path.join(tmp, f"box{k}.png"); im.save(p); return p


def n_inputs(inputs):
    return sum(1 for x in inputs if x == "-i")


def add_overlays(gags, inputs, f, vlabel, alabel, tmp):
    """Append overlay inputs/filters to an ffmpeg graph whose video is `vlabel` and audio `alabel`.
    Mutates `inputs` (ffmpeg input args) and `f` (filter lines, joined with ';'). Returns (vlabel, alabel, added_s),
    where added_s is how much the sound inserts lengthen the video."""
    cur = vlabel
    # name pops are drawn LAST (above B-roll and cards), everything else in time order
    for k, g in enumerate(sorted([g for g in gags if not g["sound"]], key=lambda g: (g["type"] != "punch", g["type"] == "namepop")), start=1):
        if g["type"] == "punch":
            f.extend(punch_filters(g, k, cur)); cur = f"[o{k}]"
            continue
        if g["type"] == "box":
            idx = n_inputs(inputs)
            inputs += ["-loop", "1", "-framerate", str(FPS), "-t", f"{g['dur']:.3f}", "-i", box_frame(g, k, tmp)]
            f.append(f"[{idx}:v]format=rgba,setpts=PTS-STARTPTS+{g['at']:.3f}/TB[g{k}]")
            f.append(f"{cur}[g{k}]overlay=x=0:y=0:eof_action=pass:enable='between(t,{g['at']:.3f},{g['at'] + g['dur']:.3f})'[o{k}]")
            cur = f"[o{k}]"
            continue
        if g["type"] in ("redzoom", "sharpzoom"):
            f.extend(redzoom_filters(g, k, cur)); cur = f"[o{k}]"
            continue
        if g["type"] in ("namepop", "sourcecard", "quote", "sourcebroll", "photopan", "tier"):
            cur = fx_filters(g, k, cur, inputs, f, tmp)
            continue
        idx = n_inputs(inputs)
        if g["type"] in ("text", "slam", "namecard"):
            inputs += ["-framerate", str(FPS), "-i", (namecard_frames if g["type"] == "namecard" else text_pop_frames)(g, k, tmp)]
            graph = f"[{idx}:v]format=rgba"
        elif g["img"]:
            inputs += ["-loop", "1", "-framerate", str(FPS), "-t", f"{g['dur']:.3f}", "-i", g["file"]]
            graph = f"[{idx}:v]"
        else:
            inputs += ["-ss", f"{g['src']:.3f}", "-t", f"{g['dur']:.3f}", "-i", g["file"]]
            graph = f"[{idx}:v]fps={FPS},{autocrop(g)}"
        r = g.get("react")
        if g["type"] in ("text", "slam", "namecard"):
            pass
        elif r and r["blur"]:
            graph += (f"split[ra{k}][rb{k}];[ra{k}]scale={r['w']}:{r['h']}:force_original_aspect_ratio=increase,crop={r['w']}:{r['h']},"
                      f"gblur=sigma={r['blur']},eq=brightness={r['dim']},setsar=1[rg{k}];[rb{k}]scale={r['w']}:{r['h']}:force_original_aspect_ratio=decrease,"
                      f"setsar=1[rf{k}];[rg{k}][rf{k}]overlay=(W-w)/2:(H-h)/2:shortest=1,format=rgba")
        elif g.get("box"):                                       # an overlay: its own shape, never cut, "bs" of the frame's width
            bw = max(2, round(W * g["box"][2] / 2) * 2)
            graph += f"scale=w={bw}:h={H}:force_original_aspect_ratio=decrease,scale=trunc(iw/2)*2:trunc(ih/2)*2,setsar=1,format=rgba"
        elif g.get("full"):
            graph += f"scale={W}:{H}:force_original_aspect_ratio=increase,crop={W}:{H},setsar=1,format=rgba"
        else:
            graph += f"scale={g.get('maxw', GW)}:{g.get('maxh', GH)}:force_original_aspect_ratio=decrease,setsar=1,format=rgba"
        if g["img"] and g.get("caption"):
            p = os.path.join(tmp, f"cap{k}.txt"); open(p, "w", encoding="utf-8").write(g["caption"])
            cs, cb = ST["caption"]["size"], ST["caption"]["border"]
            graph += (f",pad=iw:ih+{int(cs * 2.4)}:0:0:color=black@0,drawtext=fontfile='{kit.font_path()}':textfile='{p}':fontsize={cs}:"
                      f"fontcolor={ST['text_color']}:borderw={cb}:bordercolor=black:x=(w-text_w)/2:y=h-{int(cs * 1.9)}")
        if g["type"] == "media" and not g.get("full") and g.get("source"):
            # small source line under the picture or clip, soft shadow
            p = os.path.join(tmp, f"src{k}.txt"); open(p, "w", encoding="utf-8").write(g["source"])
            graph += (f",pad=max(iw\\,{GW}):ih+{SRC_SIZE * 2}:(ow-iw)/2:0:color=black@0,drawtext=fontfile='{kit.font_path()}':textfile='{p}':"
                      f"fontsize={SRC_SIZE}:fontcolor={ST['text_color']}:shadowcolor=black@0.45:shadowx=3:shadowy=4:x=(w-text_w)/2:y=h-{int(SRC_SIZE * 1.5)}")
        graph += f",setpts=PTS-STARTPTS+{g['at']:.3f}/TB[g{k}]"
        f.append(graph)
        A, E = g["at"], g["at"] + g["dur"]
        if g["type"] == "slam":
            m = SLAM_DIM
            f.append(f"{cur}colorchannelmixer=rr={m}:gg={m}:bb={m}:enable='between(t,{A:.3f},{E:.3f})'[d{k}]")
            cur = f"[d{k}]"
        if r:
            f.append(f"{cur}[g{k}]overlay=x='{g['cx']}*W-w/2':y='{g['cy']}*H-h/2':eof_action=pass:enable='between(t,{A:.3f},{E:.3f})'[o{k}]")
        elif g.get("box"):
            f.append(f"{cur}[g{k}]overlay=x='{g['box'][0]}*W-w/2':y='{g['box'][1]}*H-h/2':eof_action=pass:enable='between(t,{A:.3f},{E:.3f})'[o{k}]")
        elif g["type"] == "media" and not g.get("full") and "cx" in g:
            # positioned picture: centre at (cx, cy) fractions, slides in from the nearer edge
            cx, cy = g["cx"], g.get("cy", 0.5)
            xt = f"({cx}*W-w/2)"; yt = f"({cy}*H-h/2)"; st = "(-w)" if cx <= 0.5 else "W"
            xe = (f"if(lt(t,{A + SLIDE:.3f}),{st}+({xt}-{st})*(1-pow(1-(t-{A:.3f})/{SLIDE},2)),"
                  f"if(gt(t,{E - SLIDE:.3f}),{xt}+({st}-{xt})*pow((t-{E - SLIDE:.3f})/{SLIDE},2),{xt}))")
            f.append(f"{cur}[g{k}]overlay=x='{xe}':y='{yt}':eval=frame:eof_action=pass:enable='between(t,{A:.3f},{E:.3f})'[o{k}]")
        elif g.get("slide") and g["type"] == "media" and not g.get("full"):
            xe = (f"if(lt(t,{A + SLIDE:.3f}),-w+((W-w)/2+w)*(1-pow(1-(t-{A:.3f})/{SLIDE},2)),"
                  f"if(gt(t,{E - SLIDE:.3f}),(W-w)/2+(W-(W-w)/2)*pow((t-{E - SLIDE:.3f})/{SLIDE},2),(W-w)/2))")
            f.append(f"{cur}[g{k}]overlay=x='{xe}':y=(H-h)/2:eval=frame:eof_action=pass:"
                     f"enable='between(t,{A:.3f},{E:.3f})'[o{k}]")
        else:
            f.append(f"{cur}[g{k}]overlay=x=(W-w)/2:y=(H-h)/2:eof_action=pass:"
                     f"enable='between(t,{A:.3f},{E:.3f})'[o{k}]")
        cur = f"[o{k}]"

    # sound inserts: split the main video/audio at each insertion point and splice the clip in (the main video pauses)
    snd = [g for g in gags if g["sound"]]
    if not snd:
        f.append(f"{cur}format=yuv420p[vout]")
        return "[vout]", alabel, 0.0
    pieces, t0, nseg = [], 0.0, len(snd) + 1
    f.append(f"{cur}split={nseg}" + "".join(f"[vs{i}]" for i in range(nseg)))
    f.append(f"{alabel}asplit={nseg}" + "".join(f"[as{i}]" for i in range(nseg)))
    for i, g in enumerate(snd):
        k = n_inputs(inputs)
        inputs += ["-ss", f"{g['src']:.3f}", "-t", f"{g['dur']:.3f}", "-i", g["file"]]
        f.append(f"[vs{i}]trim={t0:.3f}:{g['at']:.3f},setpts=PTS-STARTPTS[mv{i}]")
        f.append(f"[as{i}]atrim={t0:.3f}:{g['at']:.3f},asetpts=PTS-STARTPTS[ma{i}]")
        f.append(f"[{k}:v]fps={FPS},scale={W}:{H}:force_original_aspect_ratio=increase,crop={W}:{H},setsar=1,"
                 f"format=yuv420p,setpts=PTS-STARTPTS[sv{i}]")
        f.append(f"[{k}:a]aresample=44100,aformat=channel_layouts=stereo,asetpts=PTS-STARTPTS[sa{i}]")
        pieces += [f"[mv{i}][ma{i}]", f"[sv{i}][sa{i}]"]
        t0 = g["at"]
    f.append(f"[vs{nseg - 1}]trim=start={t0:.3f},setpts=PTS-STARTPTS[mv{nseg - 1}]")
    f.append(f"[as{nseg - 1}]atrim=start={t0:.3f},asetpts=PTS-STARTPTS[ma{nseg - 1}]")
    pieces.append(f"[mv{nseg - 1}][ma{nseg - 1}]")
    f.append("".join(pieces) + f"concat=n={len(pieces)}:v=1:a=1[vout][aout]")
    return "[vout]", "[aout]", sum(g["dur"] for g in snd)


def main():
    IN, OUT, SPEC = sys.argv[1:4]
    crf = sys.argv[sys.argv.index("--crf") + 1] if "--crf" in sys.argv else DEFAULT_CRF
    preset = sys.argv[sys.argv.index("--preset") + 1] if "--preset" in sys.argv else DEFAULT_PRESET
    global FRAME_SOURCE, FRAME_DUR
    FRAME_SOURCE = lambda t: grab_frame(IN, t)
    FRAME_DUR = float(subprocess.check_output(["ffprobe", "-v", "error", "-show_entries", "format=duration", "-of", "csv=p=0", IN]))
    gags, tmp = load(SPEC), scratch()
    inputs, f = ["-i", IN], []
    vlabel, alabel, added = add_overlays(gags, inputs, f, "[0:v]", "[0:a]", tmp)
    script = os.path.join(tmp, "gags_filter.txt")
    open(script, "w").write(";\n".join(f))
    dur = float(subprocess.check_output(["ffprobe", "-v", "error", "-show_entries", "format=duration",
                                         "-of", "csv=p=0", IN]))
    cmd = ["ffmpeg", "-v", "error", "-y", *inputs, "-filter_complex_script", script, "-map", vlabel,
           "-map", "0:a" if alabel == "[0:a]" else alabel, *ENC, "-preset", preset, "-crf", crf]
    cmd += ["-c:a", "copy"] if alabel == "[0:a]" else ["-c:a", "aac", "-b:a", "192k", "-ar", "44100"]
    progress = [] if os.environ.get("PD_PART") else ["python3", PROGRESS, f"{dur + added:.2f}"]     # a preview part is not "the render"
    jobs.call(progress + cmd + ["-movflags", "+faststart", OUT])
    print("wrote", OUT, f"({sum(not g['sound'] for g in gags)} overlays, {sum(g['sound'] for g in gags)} sound inserts)")


if __name__ == "__main__":
    jobs.track()
    main()
